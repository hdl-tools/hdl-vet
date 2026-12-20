"""The equivalence check at sign-off: what a logic operation changed, proved with `hdl_vet.equiv`.

A logic operation (`Module.override_net`, `Module.insert_cell_on_net`) leaves a record that names the module, the net,
the enable and the waiver. A raw splice (`Vet.splice`) inside a module is one too, of the kind "splice": it has no net
and no enable, and its label is `splice <module>`. A logic call is one of the kind "logic", with the label
`add_assign`, `connect`, `set_param` or `replace_module` and the name of the module. `prove` makes one comparison for
each module that such an operation edited and for each set of parameter values the module is elaborated with. The gold
side is the module of the input design, the gate side is the edited design. The engine reads files, so both sides are
written to a temporary folder that keeps the layout of the real tree (an `include` resolves as in the real tree), and
the folder is removed after.

The tie: every enable of an override in the module, and every enable that it carries up from a child, is tied
to 0. The `same` list holds the children of the module whose own text, and the text of every module below them,
is byte-identical in the two designs and that are not the subject of a logic operation. The `inert` map holds
the modules that this run has proved on their own, with their enables: the comparisons go from the leaves
upward, and a module whose records are all "proved" is a black box in the comparisons of the modules above it.
The engine checks that each of its enable pins is the constant 0. See `tests/ops/test_override.py` and
`tests/ops/test_override_levels.py` for the rules. `hdl_vet.enables` follows each enable up to the top.

Answers are reused (rules R1 to R4 of `tests/equiv/test_proof_reuse.py`): the Vet keeps the "proved" and "refuted"
answers of the engine, keyed on the digest of both written trees and the arguments of the call. A second `check()` or
`finish()` on the same text does not run the engine again. Nothing is kept on disk. A "proved" that rests on an
undefined value is not kept (R5). The key is taken from the text the session holds, not from the written files (R7),
and it leaves out the one-line header that `finish` splices into each changed file, but keeps its place (R6); see
`tests/equiv/test_proof_reuse_review.py`.

This module does not import pyslang; it talks to `hdl_vet.slang_adapter`, `hdl_vet.equiv` and the session.
"""

from __future__ import annotations

import hashlib
import json
import re
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

from hdl_vet import equiv, equiv_pin
from hdl_vet.enables import Enable, follow
from hdl_vet.slang_adapter import AdapterError, Design, ModuleInfo
from hdl_vet.slang_adapter.typeparams import (
    cannot_compare,
    define_types,
    is_default,
    other_type,
    read_as_yosys,
    retype,
    type_defaults,
    unequal_types,
)

if TYPE_CHECKING:
    from hdl_vet.session import Session

__all__ = ["LogicOp", "Outside", "Proof", "Record", "prove"]

_STATUSES = ("proved", "refuted", "error")
Answer = Any  # an engine answer: `equiv.Result`, or a kept copy of it with the same four fields
_ENABLED = ("override_net", "insert_cell_on_net")


@dataclass(frozen=True)
class LogicOp:
    """One logic operation as the sign-off needs it."""

    module: str
    net: str
    enable: str
    waiver: str | None = None
    kind: str = "override_net"  # "override_net" | "insert_cell_on_net" | "splice" | "logic"
    name: str = ""  # the label of a "logic" call, for example `set_param core.u_sync.STAGES`

    @property
    def label(self) -> str:
        if self.kind == "logic":
            return self.name
        if self.kind == "splice":
            return f"splice {self.module}"
        return f"{self.kind} {self.module}.{self.net}"


@dataclass(frozen=True)
class Outside:
    """A raw splice that changes text outside every module: it has a waiver and no comparison is run for it."""

    file: str  # the path in the design, with slashes
    waiver: str

    @property
    def label(self) -> str:
        return f"splice {self.file}"

    def line(self) -> str:
        return f"  waived: {self.label}: {json.dumps(self.waiver)} (outside the modules: not compared)"

    def manifest(self) -> dict[str, Any]:
        return {"operation": self.label, "waiver": self.waiver, "check": None}


@dataclass(frozen=True)
class Record:
    """The sign-off record of one comparison.

    `status` is "proved", "refuted", "error" or "waived". `check` is what the engine answered, or None
    when it did not run. `waivers` are the (operation, text) pairs of the operations that carry a waiver.
    """

    module: str
    params: dict[str, str]
    operations: list[str]
    status: str
    detail: str
    waiver: str | None = None
    check: str | None = None
    enables: list[str] = field(default_factory=list)
    waivers: list[tuple[str, str]] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return self.status in ("proved", "waived")

    @property
    def label(self) -> str:
        if not self.params:
            return self.module
        return f"{self.module} [{', '.join(f'{k}={v}' for k, v in self.params.items())}]"

    def _says(self) -> str:
        if self.check is None:
            return "the check did not run: Yosys is missing"
        if self.check == "proved":
            return "the check says: proved"
        return f"the check says: {self.check}, {self.detail}"

    def lines(self) -> list[str]:
        """The lines of the report for this record."""
        ops = ", ".join(self.operations)
        out: list[str] = []
        if self.status == "proved":
            if not self.enables:  # a raw splice with no enable: the module is equal as it is
                out.append(f"  equivalence proved: {self.label} ({ops})")
            else:
                zero = f"{self.enables[0]} is 0" if len(self.enables) == 1 else f"{' and '.join(self.enables)} are 0"
                out.append(f"  equivalence proved: {self.label} ({ops}; equal when {zero})")
        elif self.status == "refuted":
            out.append(f"  not equivalent: {self.label}: {self.detail} ({ops})")
        elif self.status == "error":
            out.append(f"  equivalence not checked: {self.label}: {self.detail} ({ops})")
        out.extend(f"  waived: {op}: {json.dumps(text)} ({self._says()})" for op, text in self.waivers)
        return out

    def manifest(self) -> dict[str, Any]:
        return {
            "module": self.module,
            "params": dict(self.params),
            "operations": list(self.operations),
            "status": self.status,
            "detail": self.detail,
        }


@dataclass(frozen=True)
class Proof:
    """What the sign-off found: the records of the comparisons, and the way of each enable to the top."""

    records: list[Record] = field(default_factory=list)
    enables: list[Enable] = field(default_factory=list)
    outside: list[Outside] = field(default_factory=list)


def prove(
    session: Session,
    design: Design,
    ops: Sequence[LogicOp],
    outside: Sequence[Outside] = (),
    answers: dict[str, Answer] | None = None,
) -> Proof:
    """One record for each module of `ops` and each set of parameter values of it, and the way of the enables.

    The modules are compared from the leaves upward. The records are in the order of the first operation of each
    module. An exception of the engine is an answer ("error") of the record, not an escape. `outside` are the raw
    splices outside the modules: no comparison is run for them.
    """
    spared = list(dict.fromkeys(outside))
    if not ops:
        return Proof(outside=spared)
    by_module: dict[str, list[LogicOp]] = {}
    for op in ops:
        by_module.setdefault(op.module, []).append(op)
    logic = set(by_module) | _moved_modules(session, design)
    below = {module: _below(design, module) for module in by_module}
    reads = _read_from_outside(session, design, list(by_module))
    # stable: ties keep the order of `ops` (logic checks, then marks)
    order = sorted(by_module, key=lambda module: len(below[module] & set(by_module)))
    done: dict[str, list[Record]] = {}
    inert: dict[str, list[str]] = {}
    with tempfile.TemporaryDirectory(prefix="hdl_vet_proof_", ignore_cleanup_errors=True) as folder:
        trees = _Trees(session, Path(folder))
        kept = answers if answers is not None else {}
        for module, why in trees.cannot(design, list(by_module)).items():
            reads.setdefault(module, why)
        ways = follow(session, design, [op for op in ops if op.kind in _ENABLED], _pin_proof(session, design, trees))
        memo: dict[str, bool] = {}
        for module in order:
            own = list(dict.fromkeys(op.enable for op in by_module[module] if op.kind in _ENABLED))
            ties = list(dict.fromkeys([*own, *ways.carried.get(module, [])]))
            # E5: a child whose pin needed the proof of a parent that is compared with it inside is not inert there
            use = {
                name: pins
                for name, pins in inert.items()
                if name in below[module]
                and not any(
                    child == name and (parent == module or parent in below[module]) for parent, child in ways.proved
                )
            }
            moved = _moved_params(session, design, module, trees)
            sets = _param_sets(design, module, trees)
            if sets is None:  # the sets cannot be read and the module has a type parameter: never the defaults only
                sets, moved = [({}, {})], {"*": f"the parameter sets of {module} could not be read"}
            done[module] = [
                _judge(
                    session,
                    design,
                    module,
                    params,
                    by_module[module],
                    trees,
                    logic,
                    memo,
                    ties,
                    use,
                    reads,
                    moved,
                    kept,
                    wanted,
                )
                for params, wanted in sets
            ]
            if ties and all(record.status == "proved" for record in done[module]):
                inert[module] = ties  # a module with no enable is not inert: its parent is compared with it inside
    return Proof([record for module in by_module for record in done[module]], ways.records, spared)


def _pin_proof(
    session: Session, design: Design, trees: _Trees
) -> Callable[[str, str, str, list[str]], list[str] | None]:
    """The proof of an enable pin through logic (`hdl_vet.equiv_pin`) for each set of parameter values of the parent.

    None (not proved) when Yosys is missing, when the parent has a type parameter set to another type than its
    default, or a name from outside or a bind reaches into it (the proof reads the parent alone), and for any error.
    """

    def proof(parent: str, instance: str, pin: str, new: list[str]) -> list[str] | None:
        try:
            if not equiv.available() or _read_from_outside(session, design, [parent]):
                return None
            if trees.cannot(design, [parent]):  # S2, S3: the proof reads the parent at its default types, as hdl-vet
                return None
            # E16, E17: Yosys reads other text than a simulator does; a define value with a macro use may be `__FILE__`
            if design.synthesis_dependent() or any("`" in (v or "") for v in session.filelist.defines.values()):
                return None
            sets = _param_sets(design, parent, trees)
            if sets is None or any(types for _, types in sets):  # the proof reads the parent at its default types
                return None
            if (
                design.multiple_drivers(parent) != []
            ):  # E9: Yosys joins the drivers, so the proof would read a wrong net
                return None
            ports: set[str] = set()
            for params, _ in sets:
                got = equiv_pin.check(trees.sources()[1], parent, instance, pin, new, params=params)
                if got is None:
                    return None
                ports.update(got)
            return sorted(ports)
        except Exception:
            return None

    return proof


def _children(design: Design, module: str) -> set[str]:
    try:
        return {inst.module for inst in design.module(module).instances}
    except Exception:
        return set()  # a module that the reader does not know holds nothing that is looked at


def _below(design: Design, module: str) -> set[str]:
    """The modules that an instance of `module` holds, at any depth (not `module` itself, unless it holds itself)."""
    found: set[str] = set()
    todo = [module]
    while todo:
        children = _children(design, todo.pop())
        todo += sorted(children - found)
        found |= children
    return found


# --- one comparison --------------------------------------------------------------------------------


def _judge(
    session: Session,
    design: Design,
    module: str,
    params: dict[str, str],
    ops: Sequence[LogicOp],
    trees: _Trees,
    logic: set[str],
    memo: dict[str, bool],
    enables: list[str],
    inert: dict[str, list[str]],
    reads: dict[str, str],
    moved: dict[str, str],
    kept: dict[str, Answer],
    wanted: dict[str, str],
) -> Record:
    labels = list(dict.fromkeys(op.label for op in ops))  # a module with several raw splices has one label
    waivers = list(dict.fromkeys((op.label, op.waiver) for op in ops if op.waiver is not None))
    waiver = "; ".join(dict.fromkeys(text for _, text in waivers)) or None
    everything_waived = all(op.waiver is not None for op in ops)
    if everything_waived and not equiv.available():
        return Record(module, params, labels, "waived", "", waiver, None, enables, waivers)
    wrong = reads.get(module) or moved.get(_key(params)) or moved.get("*")
    types = {name: _LABEL.sub("", text) for name, text in params.items() if name in wanted}  # a label is no type
    values = {name: text for name, text in params.items() if name not in wanted}
    sides: tuple[equiv.Source, equiv.Source] | None = None
    if wrong is None and types:
        try:
            sides = trees.typed(design, module, types, values, wanted)
        except AdapterError as exc:  # a type that the copy cannot be shown to read right: never proved
            wrong = str(exc)
        except Exception as exc:
            wrong = f"the type parameter {', '.join(types)} of {module} could not be set in a copy: {exc}"
    if wrong is not None:  # the proof is at the values of the value parameters only: never proved, never inert
        status = "waived" if everything_waived else "error"
        return Record(module, params, labels, status, wrong, waiver, "error", enables, waivers)
    status, detail, seen = "error", "", False
    try:
        gold, gate = sides or trees.sources()
        same = _same_children(session, design, module, logic, memo)
        used = inert
        tie = dict.fromkeys(enables, 0)

        def ask(**more: Any) -> Answer:
            key = json.dumps(
                [
                    trees.digest(),
                    module,
                    sorted(params.items()),
                    sorted(wanted.items()),  # the full types: one printed name can stand for several (Q3)
                    sorted(tie),
                    sorted(same),
                    {k: sorted(v) for k, v in sorted(more.get("inert", {}).items())},
                ]
            )
            if key not in kept:
                got = equiv.check(gold, gate, module, params=values, tie=tie, same=same, **more)
                if got.status == "refuted" or (got.status == "proved" and not got.undefined_seen):  # R3, R5
                    kept[key] = SimpleNamespace(
                        status=got.status,
                        detail=trees.clean(got.detail),
                        undefined_seen=got.undefined_seen,
                        inert_refused=got.inert_refused,
                    )
                return got
            return kept[key]

        answer = ask(inert=used)
        if answer.inert_refused:  # only the interface of a child was refused: compare with the children inside
            used = {}
            answer = ask()
        status, detail, seen = answer.status, trees.clean(answer.detail), answer.undefined_seen
    except Exception as exc:
        status, detail = "error", f"the check could not be run: {type(exc).__name__}: {exc}"
        used = {}
    # ADR-0005 D1
    if status == "proved" and seen:
        status, detail = "error", f"not proved, because the input design is undefined at a port: {detail}"
    if status not in _STATUSES:  # only the engine's three answers count
        status, detail = "error", f"the engine gave an answer that is not known: {status!r}"
    return Record(
        module,
        params,
        labels,
        "waived" if everything_waived else status,
        detail,
        waiver,
        status,
        enables,
        waivers,
    )


def _read_from_outside(session: Session, design: Design, modules: Sequence[str]) -> dict[str, str]:
    """For each module that is compared: the first hierarchical name written outside it that leads into one of its
    instances, as text, in the edited design or in the input design.

    The comparison is of one module with its own inputs and outputs. A name from outside reads what is inside
    (a net, a variable, a function), which the comparison does not see: such a module is never proved.
    A name written inside the module is not this case, nor is a name from inside it into its own children.
    """
    found: dict[str, str] = {}
    try:
        for known in dict.fromkeys([design, session.baseline]):
            owner: dict[str, list[str]] = {}
            for path, snap in known.snapshot().items():
                if snap.module in modules:
                    owner.setdefault(path, []).append(snap.module)
            if not owner:
                continue
            _bound_from_outside(known, owner, modules, found)
            for ref in known.hierarchical_refs():
                parts = ref.target.split(".")
                for end in range(1, len(parts) + 1):
                    path = ".".join(parts[:end])
                    if path in owner and not (ref.host == path or ref.host.startswith(path + ".")):
                        for module in owner[path]:
                            found.setdefault(module, f"{ref.host} reads {ref.target}, inside an instance of {module}")
    except Exception:
        return dict.fromkeys(modules, "the hierarchical names of the design could not be listed")
    return found


def _bound_from_outside(
    known: Design, owner: dict[str, list[str]], modules: Sequence[str], found: dict[str, str]
) -> None:
    """Add to `found` each module that holds an instance which a `bind` written outside its text put there.

    The comparison reads one module alone (`read_slang --top M`), and a bind of another module is not in it.
    `Design.binds` gives what the compiler resolved: the instances that a bind built, with the path of the
    instance that holds each. A bind at file level counts too. Where the compiler cannot say, the caller makes
    every compared module "error".
    """
    for bind in known.binds():
        where = f"module {bind.host}" if bind.host else "a file"
        note = f"a bind written in {where} puts an instance into {bind.target}: {bind.text[:60]}"
        parts = bind.target.split(".")
        for end in range(1, len(parts) + 1):
            for module in owner.get(".".join(parts[:end]), []):
                if bind.host != module:
                    found.setdefault(module, note)


_LABEL = re.compile(r" #\d+\Z")  # `name #2`: the label of one of several types that print alike (Q3)


def _key(params: dict[str, str]) -> str:
    return ",".join(f"{name}={value}" for name, value in sorted(params.items()))


def _moved_params(session: Session, design: Design, module: str, trees: _Trees) -> dict[str, str]:
    """For each set of parameters of `module` in the edited design: the first parameter whose value (or type) at an
    instance differs from the one that the input design gives the same instance, as text; "*" when it cannot be told.

    The engine compares the two sides at one value of each parameter. A value that the edit changed (a default that
    a raw splice changed, or an override that `set_param` changed) is a change of the design that the comparison of the
    module does not cover, so the record of that set is "error", never "proved". A type parameter is the same (P5).
    """
    found: dict[str, str] = {}
    try:
        info = design.module(module)
        names = [name for name, kind in info.param_kinds.items() if kind in ("value", "type")]
        before = session.baseline_snapshot()
        sets = _instance_sets(design, module, trees)
        new_types = design.type_parameters(module)
        old_types = session.baseline.type_parameters(module)
        for path, snap in sorted(design.snapshot().items()):
            old = before.get(path)
            if snap.module != module or old is None or old.module != module:
                continue
            key = _key(sets[path][0])
            for name in names:
                if name in old.params and name in snap.params:
                    # a type is the same only at every level, and an unreadable one is not the same as any (Q4)
                    was, now = old_types.get(path, {}).get(name), new_types.get(path, {}).get(name)
                    other = was is not None and now is not None and other_type(was, now)
                    if old.params[name] != snap.params[name] or other:
                        what = "type parameter" if info.param_kinds[name] == "type" else "parameter"
                        same = (
                            " (the type behind the name is not the same)"
                            if old.params[name] == snap.params[name]
                            else ""
                        )
                        found.setdefault(
                            key,
                            f"the {what} {name} of {module} is {old.params[name]} in the input design and "
                            f"{snap.params[name]} in the edited design at {path}{same}: "
                            "one value is used for both sides",
                        )
    except Exception:
        return {"*": "the parameter values of the two designs could not be compared"}
    return found


def _set_of(
    design: Design,
    info: ModuleInfo,
    params: dict[str, str],
    types: dict[str, tuple[str, str, bool]],
    trees: _Trees,
    module: str,
) -> dict[str, str]:
    """The parameters of one instance that name its set: each value, and each type that an instance sets and that
    is not shown to be the default. The default is what the compiler elaborates for the module alone at the values
    of the instance, and the type is it only when the two resolve to the same type (P8), and with the same name where
    the instance names it `pkg::name` (S10); in doubt it is named."""
    values = {name: params[name] for name, kind in info.param_kinds.items() if kind == "value" and name in params}
    defaults = trees.defaults(module, values) if any(t[2] for t in types.values()) else {}
    found = dict(values)
    given = [n for n, kind in info.param_kinds.items() if kind == "type" and n in params and n in types and types[n][2]]
    if not all(
        is_default(design, defaults.get(n), types[n]) for n in given
    ):  # one type named: all that the instance sets (S1)
        found.update({n: params[n] for n in given})
    return found


def _may_have_types(design: Design, module: str) -> bool:
    """True unless the module is known to have no type parameter."""
    try:
        return "type" in design.module(module).param_kinds.values()
    except Exception:
        return True


def _instance_sets(design: Design, module: str, trees: _Trees) -> dict[str, tuple[dict[str, str], dict[str, str]]]:
    """For each instance of `module`, by path: its set of parameters as text and the full type of each type in it.

    Where one printed name stands for several full types in the module, the text of each is `name #1`, `name #2`, in
    the order of the paths (Q3). The label names a set in the records; it is not a type.
    """
    info, snapshot, types = design.module(module), design.snapshot(), design.type_parameters(module)
    sets: dict[str, tuple[dict[str, str], dict[str, str]]] = {}
    seen: dict[tuple[str, str], list[str]] = {}
    for path in sorted(snapshot):
        if snapshot[path].module != module:
            continue
        values = _set_of(design, info, snapshot[path].params, types.get(path, {}), trees, module)
        found = types.get(path, {})
        named = any(name in found for name in values)  # then every type of the instance is read back (S1)
        wanted = {n: key for n, (_, key, _) in found.items() if named and (n in values or "<unknown" not in key)}
        for name, full in wanted.items():
            if name not in values:
                continue
            known = seen.setdefault((name, values[name]), [])
            if full not in known:
                known.append(full)
        sets[path] = (values, wanted)
    for values, wanted in sets.values():
        for name, full in wanted.items():
            if name not in values:
                continue
            known = seen[(name, values[name])]
            if len(known) > 1:
                values[name] += f" #{known.index(full) + 1}"
    return sets


def _param_sets(design: Design, module: str, trees: _Trees) -> list[tuple[dict[str, str], dict[str, str]]] | None:
    """The sets of parameters the module is elaborated with, as text, each with the type behind the aliases of its
    types (name -> the key of `_deep`).

    Every value is given: the snapshot lists the parameters with their default as well. A value parameter that an
    instance can override is named, as the engine needs. A type parameter is named only where an instance sets it to
    another type than the default, and one printed name for several full types is several sets (Q3). None: the sets
    cannot be read and the module may have a type parameter.
    """
    try:
        sets = _instance_sets(design, module, trees)
    except Exception:
        return None if _may_have_types(design, module) else [({}, {})]
    found = {
        (tuple(sorted(values.items())), tuple(sorted(wanted.items()))): (values, wanted)
        for values, wanted in sets.values()
    }  # two sets with the full types of another are never one
    return [found[key] for key in sorted(found)] or [({}, {})]


# --- `same`: the children that did not change -----------------------------------------------------


def _moved_modules(session: Session, design: Design) -> set[str]:
    """The modules of an instance whose parameter values or module changed, and of every instance above it.

    A child of such a module is not the same child, whatever its text says.
    """
    try:
        old, new = session.baseline_snapshot(), design.snapshot()
        found: set[str] = set()
        for path in set(old) | set(new):
            before, after = old.get(path), new.get(path)
            if (
                before is not None
                and after is not None
                and before.params == after.params
                and before.module == after.module
            ):
                continue
            parts = path.split(".")
            for end in range(1, len(parts) + 1):
                for snap in (old, new):
                    here = snap.get(".".join(parts[:end]))
                    if here is not None:
                        found.add(here.module)
        return found
    except Exception:
        return set(design.modules())  # ADR-0003 D3


def _same_children(session: Session, design: Design, module: str, logic: set[str], memo: dict[str, bool]) -> list[str]:
    """The modules of the instances of `module` that are the same in the two designs, with all below them."""
    try:
        sources = set(session.filelist.files)
        if any(session.text(p) != session.original(p) for p in session.files if p not in sources):
            return []  # a header changed: any module may read it
        if any(_outside_changed(session, design, p) for p in session.files if p in sources):
            return []  # a package or an item of the compilation unit changed: a child may read it
        children = {inst.module for inst in design.module(module).instances}
        return sorted(c for c in children if _identical(session, design, c, logic, memo, ()))
    except Exception:
        return []  # ADR-0003 D4


def _outside_changed(session: Session, design: Design, path: Path) -> bool:
    """True when the text of the file outside its modules is not the same in the two designs.

    The header line that the sign-off adds does not count. When it cannot be told, the answer is True.
    """
    before, after = session.original(path), session.text(path)
    if before == after:
        return False
    try:
        rest = _without_modules(design, path, after)  # the offsets of the design count the header line
        rest = re.sub(rb"^// Modified by hdl-vet[^\r\n]*(\r\n|\n)", b"", rest, count=1, flags=re.MULTILINE)
        return _without_modules(session.baseline, path, before) != rest
    except Exception:
        return True


def _without_modules(design: Design, path: Path, data: bytes) -> bytes:
    """`data` with the text of every module, interface and program defined in `path` taken out."""
    spans = sorted((info.start, info.end) for info in (design.module(n) for n in design.defined_in(path)))
    out, at = [], 0
    for start, end in spans:
        out.append(data[at:start])
        at = end
    out.append(data[at:])
    return b"".join(out)


def _identical(
    session: Session, design: Design, name: str, logic: set[str], memo: dict[str, bool], above: tuple[str, ...]
) -> bool:
    if name in memo:
        return memo[name]
    if name in above:
        return True
    memo[name] = False
    if name in logic:
        return False
    try:
        new, old = design.module(name), session.baseline.module(name)
    except Exception:
        return False
    before = session.original(old.path)[old.start : old.end]
    after = session.text(new.path)[new.start : new.end]
    if before != after:
        return False
    ok = all(_identical(session, design, inst.module, logic, memo, (*above, name)) for inst in new.instances)
    memo[name] = ok
    return ok


# --- the two trees ---------------------------------------------------------------------------------


def _one_line_header(text: bytes) -> bool:
    """True when `text` is the header line of the sign-off: its mark, and no line break but the last one."""
    from hdl_vet.session import HEADER_MARK

    body = text[2:] if text.startswith(b"\r\n") else text[1:] if text.startswith(b"\n") else text
    body = body.removesuffix(b"\n").removesuffix(b"\r")
    return body.startswith(HEADER_MARK) and all(0x20 <= byte <= 0x7E for byte in body)


class _Trees:
    """The input design and the edited design as files, in the layout of the real tree."""

    def __init__(self, session: Session, folder: Path) -> None:
        self._session = session
        self._folder = folder
        self._pair: tuple[equiv.Source, equiv.Source] | None = None
        self._digest: str | None = None
        self._typed: dict[str, tuple[equiv.Source, equiv.Source]] = {}
        self._copies = 0
        self._named: str | None = None
        self._synth: tuple[Design, ...] | None = None
        self._defaults: dict[str, dict[str, tuple[str, str]]] = {}

    def digest(self) -> str:
        """A hash of both sides from the text the session holds (R6, R7), not from the written files."""
        if self._digest is None:
            session = self._session
            root, listing = session.layout_root, session.filelist

            def rel(path: Path) -> str:
                return path.relative_to(root).as_posix()

            def side(text: Any, extra: dict[str, bytes]) -> list[Any]:
                files = [[rel(p), *text(p)] for p in session.files]
                files += [[name, hashlib.sha256(data).hexdigest(), 0] for name, data in sorted(extra.items())]
                return [
                    files,
                    [rel(p) for p in listing.files],
                    [rel(p) for p in listing.incdirs],
                    sorted((k, v) for k, v in listing.defines.items()),
                ]

            def gold(p: Path) -> tuple[str, int]:
                return hashlib.sha256(session.original(p)).hexdigest(), 0

            def gate(p: Path) -> tuple[str, int]:
                data, at = session.text(p), 0
                head = session.header_splice(p)
                if head is not None and _one_line_header(head.text):
                    n = len(head.text)
                    if data[head.start : head.start + n] == head.text:  # leave the header out, keep its place
                        data, at = data[: head.start] + data[head.start + n :], head.start
                return hashlib.sha256(data).hexdigest(), at

            parts = [side(gold, {}), side(gate, dict(session.added))]
            self._digest = hashlib.sha256(json.dumps(parts).encode()).hexdigest()
        return self._digest

    def clean(self, text: str) -> str:
        """`text` with the path of the temporary folder taken out: a file is named by its path in the design."""
        found = text
        for name in ("gold", "gate", *(f"t{n}/{side}" for n in range(self._copies) for side in ("gold", "gate"))):
            for form in self._forms(self._folder / name):
                found = re.sub(re.escape(form) + r"[/\\]?", "", found, flags=re.IGNORECASE)
        for form in self._forms(self._folder):
            found = re.sub(re.escape(form) + r"[/\\]?", "", found, flags=re.IGNORECASE)
        # Any other spelling of the folder, such as the mount point of the Yosys runtime on POSIX.
        other = r"[^\s'\"()]*" + re.escape(self._folder.name) + r"(?:[/\\]t\d+)?(?:[/\\](?:gold|gate))?[/\\]?"
        return re.sub(other, "", found, flags=re.IGNORECASE)

    @staticmethod
    def _forms(path: Path) -> list[str]:
        forms = {path.as_posix(), str(path), path.resolve().as_posix(), str(path.resolve())}
        return sorted(forms, key=len, reverse=True)

    def sources(self) -> tuple[equiv.Source, equiv.Source]:
        if self._pair is None:
            self._pair = (self._write("gold", False), self._write("gate", True))
        return self._pair

    def synthesis(self, design: Design) -> tuple[Design, ...]:
        """Both sides read a second time as Yosys reads them, as (input design, edited design); () when neither of
        the two designs depends on it (S2). Raises when a reading fails."""
        if self._synth is None:
            session = self._session
            dependent = design.synthesis_dependent() or session.baseline.synthesis_dependent()
            self._synth = read_as_yosys(self.sources(), session.top) if dependent else ()
        return self._synth

    def cannot(self, design: Design, modules: Sequence[str]) -> dict[str, str]:
        """The modules of `modules` that are not compared, with why (S2, S3, S10)."""
        try:
            extra, failed = self.synthesis(design), ""
        except Exception as exc:
            extra, failed = (), f"the designs could not be read as Yosys reads them (SYNTHESIS defined): {exc}"
        return cannot_compare(self._session.baseline, design, extra, failed, modules)

    def defaults(self, module: str, values: dict[str, str]) -> dict[str, tuple[str, str]]:
        """The resolved type of each type parameter of `module` at its default and at `values`, as the compiler
        elaborates the module alone: (the key, the printed type), where both sides and, if the designs are read as
        Yosys reads them (S2), both readings agree on both (S7, S10); {} when it cannot be told."""
        key = json.dumps([module, sorted(values.items())])
        if key not in self._defaults:
            try:
                reads = (False, True)[: 2 if self._synth else 1]
                got = [
                    type_defaults(x.files, x.incdirs, x.defines, module, values, r)
                    for r in reads
                    for x in self.sources()
                ]
                self._defaults[key] = {n: k for n, k in got[0].items() if all(g.get(n) == k for g in got)}
            except Exception:
                self._defaults[key] = {}
        return self._defaults[key]

    def typed(
        self, design: Design, module: str, types: dict[str, str], values: dict[str, str], wanted: dict[str, str]
    ) -> tuple[equiv.Source, equiv.Source]:
        """Both sides with the default of each type parameter in `types` replaced in `module` (P2).

        The name of the type is tried first. Where the module does not read it as the type of the instance, the
        definition of the type is written in a package of a file of its own, the same on both sides (Q2). Each copy
        is then read as the top module at `values`: the type parameter must have the type of `wanted`, else the copy
        is not the instance and AdapterError says which one (P4, P7).
        """
        key = json.dumps([module, sorted(types.items()), sorted(values.items()), sorted(wanted.items())])
        if key not in self._typed:
            sides = self._retyped(design, module, types)
            bad = self._unread(sides, module, values, wanted)
            if bad is not None:
                try:
                    texts, text = define_types(
                        [design, self._session.baseline, *self.synthesis(design)],
                        module,
                        wanted,
                        self._prefix(),
                        [*types],
                    )
                    sides = self._retyped(design, module, texts, text)
                except AdapterError as exc:
                    raise AdapterError(
                        f"the type parameter {', '.join(types)} of {module} cannot be defined in a copy: {exc}"
                    ) from exc
                bad = self._unread(sides, module, values, wanted)
            if bad is not None:
                raise AdapterError(
                    f"the type parameter {bad} of {module} is set to the type {types[bad]}, which the module "
                    "does not read as that type: the check does not cover it"
                )
            self._typed[key] = sides
        return self._typed[key]

    def _retyped(
        self, design: Design, module: str, texts: dict[str, str], definition: str = ""
    ) -> tuple[equiv.Source, equiv.Source]:
        session = self._session
        sub = f"t{self._copies}"
        self._copies += 1
        sides = []
        for name, edited, known in (("gold", False, session.baseline), ("gate", True, design)):
            info = known.module(module)
            data = session.text(info.path) if edited else session.original(info.path)
            side = self._write(name, edited, sub, {info.path: retype(info, data, texts)})
            if definition:  # first in the list, with the text of the one package file on both sides
                dest = self._folder / sub / name / f"{self._prefix()}.sv"
                dest.write_text(definition, encoding="utf-8")
                side = equiv.Source([dest, *side.files], side.incdirs, side.defines)
            sides.append(side)
        return sides[0], sides[1]

    def _unread(
        self, sides: tuple[equiv.Source, equiv.Source], module: str, values: dict[str, str], wanted: dict[str, str]
    ) -> str | None:
        """The first type parameter that a copy does not read as its wanted type."""
        reads = (False, True)[: 2 if self._synth else 1]  # and in the reading of Yosys (S7)
        found = (unequal_types(x.files, x.incdirs, x.defines, module, values, wanted, r) for r in reads for x in sides)
        return next((bad for bad in found if bad is not None), None)

    def _prefix(self) -> str:
        """The name of the file and the start of the names of the packages that the copies add: one that the design
        does not use, in any text, path or define (Q10)."""
        if self._named is None:
            session, root = self._session, self._session.layout_root
            listing = session.filelist
            paths = [p.relative_to(root).as_posix() for p in (*session.files, *listing.files, *listing.incdirs)]
            words = [*paths, *map(str, session.added), *listing.defines, *(v or "" for v in listing.defines.values())]
            texts = [session.original(p) + b"\0" + session.text(p) for p in session.files]
            words += [t.decode("utf-8", "replace") for t in (*texts, *session.added.values())]  # S6
            blob = "\0".join(words).lower()
            name, n = "hdl_vet_types", 0
            while name in blob:
                n += 1
                name = f"hdl_vet_types{n}"
            self._named = name
        return self._named

    def _write(self, name: str, edited: bool, sub: str = "", patch: dict[Path, bytes] | None = None) -> equiv.Source:
        session = self._session
        base = self._folder / sub / name
        root = session.layout_root
        listing = session.filelist
        for path in session.files:
            dest = base / path.relative_to(root)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes((patch or {}).get(path) or (session.text(path) if edited else session.original(path)))
        files = [base / path.relative_to(root) for path in listing.files]
        if edited:
            for out, data in session.added.items():
                dest = base / out
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(data)
                files.append(dest)
        incdirs = [base / path.relative_to(root) for path in listing.incdirs]
        for folder in incdirs:
            folder.mkdir(parents=True, exist_ok=True)
        return equiv.Source(files, incdirs, dict(listing.defines))
