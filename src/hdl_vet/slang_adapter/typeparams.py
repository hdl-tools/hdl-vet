"""The default of a type parameter, rewritten in a copy of a module, and the check that the copy means the same type.

The engine gives parameters to Yosys as values only, so a module that an instance sets to another type is read from
a copy whose default of that type parameter is the type (`tests/ops/test_type_params.py`, rules P2, P4, P6).
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pyslang

from hdl_vet.filelist import Filelist
from hdl_vet.slang_adapter.api import load
from hdl_vet.slang_adapter.records import AdapterError, ModuleInfo
from hdl_vet.slang_adapter.snapshots import _UNKNOWN_N, _deep, _literal


def retype(info: ModuleInfo, data: bytes, types: Mapping[str, str]) -> bytes:
    """`data`, the text of the file of `info`, with the default of each type parameter of `types` replaced.

    Raises AdapterError, with the name of the parameter, where the default is not a plain text of the parameter
    port list: a name that is not there, no default, a macro or a directive.
    """
    if info.params_directive is not None:
        raise AdapterError(f"the default of the type parameter {', '.join(types)} of {info.name} is in a directive")
    where = {p.name: p for p in info.params}
    for name in types:
        found = where.get(name)
        if found is None:
            raise AdapterError(f"the type parameter {name} of {info.name} is not in its parameter port list")
        if found.default is None:
            raise AdapterError(f"the type parameter {name} of {info.name} has no default to replace")
        span = data[found.start : found.end]
        if b"`" in span or "`" in found.default or not re.match(rb"%s\s*=" % re.escape(name.encode()), span):
            raise AdapterError(f"the default of the type parameter {name} of {info.name} is in a macro")
    for name in sorted(types, key=lambda n: -where[n].start):  # from the end, so that the offsets hold
        data = data[: where[name].start] + f"{name} = {types[name]}".encode() + data[where[name].end :]
    return data


def type_defaults(
    files: Sequence[Path | str],
    incdirs: Sequence[Path | str],
    defines: Mapping[str, str | None],
    module: str,
    values: Mapping[str, str],
    synthesis: bool = False,
) -> dict[str, tuple[str, str]]:
    """For each type parameter of `module` when it is the top, at `values`: (the type behind the aliases, the type
    as slang prints it), as the compiler elaborates it (the defaults, resolved from where the header is). `values`
    are as for the option `-G`. A type that cannot be read is left out."""
    paths = [Path(f).resolve() for f in files]
    listing = Filelist(
        paths, [Path(d).resolve() for d in incdirs], dict(defines), paths[0].parent if paths else Path.cwd()
    )
    got = (
        load(listing, module, param_overrides=dict(values), synthesis=synthesis).type_parameters(module).get(module, {})
    )
    return {name: (key, printed) for name, (printed, key, _) in got.items() if "<unknown" not in key}


def type_keys(
    files: Sequence[Path | str],
    incdirs: Sequence[Path | str],
    defines: Mapping[str, str | None],
    module: str,
    values: Mapping[str, str],
    synthesis: bool = False,
) -> dict[str, str]:
    """The type behind the aliases of each type parameter of `module` when it is the top (see `type_defaults`)."""
    got = type_defaults(files, incdirs, defines, module, values, synthesis)
    return {name: key for name, (key, _) in got.items()}


def unequal_types(
    files: Sequence[Path | str],
    incdirs: Sequence[Path | str],
    defines: Mapping[str, str | None],
    module: str,
    values: Mapping[str, str],
    wanted: Mapping[str, str],
    synthesis: bool = False,
) -> str | None:
    """The first type parameter of `module` that does not have the type of `wanted` when it is the top, as text.

    `wanted` is name -> the type behind the aliases. None means that every one has it. A type that slang cannot
    read is not equal to anything.
    """
    got = type_keys(files, incdirs, defines, module, values, synthesis)
    return next((name for name, key in wanted.items() if got.get(name) != key), None)


# --- the definition of a type that the module cannot name (#225, rules Q1 to Q10) ---------------------------

_SK = pyslang.ast.SymbolKind
_WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_$]*\Z")
_TYPEDEF = "t_hdl_vet"  # inside a package of its own, so that no enum label of another type is near it


class _Writer:
    """Writes the types of an instance as typedefs, each in a package of its own, dependencies first.

    One type (as `isMatching` and the key of `_deep` say) is one typedef, so two parameters with one type have one
    type in the copy (Q8). A packed array level gets a typedef of its own where its sign or its element is another
    thing than the text of one declaration can say (Q9). What cannot be written with the same meaning raises
    AdapterError (Q7).
    """

    def __init__(self, prefix: str) -> None:
        self.prefix = prefix
        self.packages: list[str] = []
        self._done: list[tuple[Any, str]] = []

    def ref(self, t: Any) -> str:
        """A text that names `t` from any scope."""
        c = t.canonicalType
        k = c.kind
        if k in (_SK.ScalarType, _SK.PredefinedIntegerType):
            return str(c)
        if k == _SK.PackedArrayType:
            return self._array(c)
        if k in (_SK.PackedStructType, _SK.PackedUnionType, _SK.EnumType):
            return self._named(c, lambda: self._body(c))
        raise AdapterError(f"a type of the kind {k.name} is not written")

    def _named(self, c: Any, text: Any) -> str:
        for known, ref in self._done:
            if known.isMatching(c) and _deep(known) == _deep(c):
                return ref
        body = text()  # the typedefs that it needs are written first
        name = f"{self.prefix}_{len(self.packages)}"
        self.packages.append(f"package {name};\n  typedef {body} {_TYPEDEF};\nendpackage\n")
        self._done.append((c, f"{name}::{_TYPEDEF}"))
        return f"{name}::{_TYPEDEF}"

    def _array(self, c: Any) -> str:
        """One declaration: the levels with one sign, then the base. A level with another sign is a typedef."""
        sign, dims = c.isSigned, []
        while c.kind == _SK.PackedArrayType and c.isSigned == sign:
            dims.append(f"[{c.fixedRange.left}:{c.fixedRange.right}]")
            c = c.elementType.canonicalType
        if c.kind == _SK.ScalarType and c.isSigned == sign:
            base = str(c).replace(" signed", "") + (" signed" if sign else "")
        elif sign:
            raise AdapterError("a signed packed array of a type that is not written in the declaration")
        elif c.kind in (_SK.ScalarType, _SK.PackedArrayType):
            base = self._named(c, lambda c=c: self._array(c) if c.kind == _SK.PackedArrayType else str(c))
        else:
            base = self.ref(c)
        return f"{base} {''.join(dims)}"

    @staticmethod
    def _name(name: str) -> str:
        if not _WORD.match(name):
            raise AdapterError(f"the name {name!r} cannot be written")
        return name

    def _body(self, c: Any) -> str:
        if c.kind == _SK.EnumType:
            labels = ", ".join(f"{self._name(v.name)} = {_literal(v)}" for v in c)
            return f"enum {self.ref(c.baseType)} {{{labels}}}"
        if c.kind == _SK.PackedUnionType and c.isTagged:
            raise AdapterError("a tagged union is not written")
        members = []
        for m in c:
            if m.kind == _SK.TransparentMember:  # a label of an enum declared in place: the enum is a member
                continue
            if m.kind != _SK.Field:
                raise AdapterError(f"a member of the kind {m.kind.name} is not written")
            members.append(f"{self.ref(m.type)} {self._name(m.name)};")
        head = "struct" if c.kind == _SK.PackedStructType else "union"
        return f"{head} packed{' signed' if c.isSigned else ''} {{{' '.join(members)}}}"


def _instance_types(design: Any, module: str, wanted: Mapping[str, str]) -> dict[str, Any]:
    """The types of the first instance of `module` whose type parameters all have the keys of `wanted`."""
    for sym in design._instances():
        if sym.body.definition.name != module:
            continue
        got = {str(p.name): p.targetType.type for p in sym.body.parameters if p.kind == _SK.TypeParameter}
        if all(n in got and _deep(got[n]) == key for n, key in wanted.items()):
            return got
    raise AdapterError(f"no instance of {module} has these types")


def define_types(
    designs: Sequence[Any], module: str, wanted: Mapping[str, str], prefix: str, names: Sequence[str] | None = None
) -> tuple[dict[str, str], str]:
    """For each type parameter of `names` (default: of `wanted`; name -> its key from `_deep`): the text that names
    its type in a copy of `module`, and the text of the packages that define it ("" when none is needed).
    The instance must have the types of all of `wanted`.

    `designs` are the edited design first, then the input design: each must have an instance of `module` with these
    types, and none may tell types apart by identity (Q5). Raises AdapterError otherwise.
    """
    for design in designs:
        if (why := identity_use(design, module)) is not None:
            raise AdapterError(why)
    got = _instance_types(designs[0], module, wanted)
    for design in designs[1:]:
        _instance_types(design, module, wanted)
    writer = _Writer(prefix)
    return {name: writer.ref(got[name]) for name in names or wanted}, "".join(writer.packages)


# What can tell a typedef of a package from the type behind it: `$typename`, `type(...)` that is not the type of a
# declaration, and an assignment pattern with a type as a key. Read from the syntax tree after the preprocessor, so a
# macro counts.
_SYNTAX = pyslang.syntax.SyntaxKind
_UNITS = frozenset({_SYNTAX.ModuleDeclaration, _SYNTAX.InterfaceDeclaration, _SYNTAX.ProgramDeclaration})
_DECLARED = frozenset({_SYNTAX.DataDeclaration, _SYNTAX.StructUnionMember})
_HARMLESS_KEYS = frozenset({_SYNTAX.DefaultPatternKeyExpression, _SYNTAX.IntegerLiteralExpression})


def _where(node: Any) -> tuple[int, int]:
    start = node.sourceRange.start
    return (start.buffer.id, start.offset)


class _Hits:
    def __init__(self) -> None:
        self.reasons: list[str] = []
        self.patterns: list[tuple[int, int]] = []  # patterns with a key that may be a type
        self.names: list[str] = []  # the units declared inside (any depth)

    def add(self, other: _Hits) -> None:
        self.reasons += other.reasons
        self.patterns += other.patterns


def _scan(node: Any) -> _Hits:
    hits = _Hits()

    def visit(n: Any) -> None:
        if isinstance(n, pyslang.parsing.Token):
            if n.rawText == "$typename":
                hits.reasons.append("$typename")
            return
        kind = n.kind
        if kind == _SYNTAX.TypeReference:
            parent = n.parent
            if not (parent is not None and parent.kind in _DECLARED and parent.type is n):
                hits.reasons.append("type(...)")
        elif kind == _SYNTAX.AssignmentPatternExpression:
            items = getattr(n.pattern, "items", ())
            keys = [getattr(i, "key", None) for i in items]
            if any(k is not None and k.kind not in _HARMLESS_KEYS for k in keys):
                hits.patterns.append(_where(n))
        elif kind in _UNITS:
            hits.names.append(str(n.header.name.valueText))

    node.visit(visit)
    return hits


def _index(design: Any) -> tuple[dict[str, Any], _Hits]:
    """Per design, once: the units by name (each with the hits of the declaration that holds it) and the hits of
    everything that is not a unit: packages, classes and items of the compilation unit."""
    cached = design.__dict__.get("_identity_index")
    if cached is None:
        units: dict[str, list[_Hits]] = {}
        rest = _Hits()
        for tree in design._trees.values():
            # the root of a file with one declaration is the declaration itself
            top = tree.root
            for member in top.members if top.kind == _SYNTAX.CompilationUnit else [top]:
                hits = _scan(member)
                if member.kind in _UNITS:
                    for name in [str(member.header.name.valueText), *hits.names]:
                        units.setdefault(name, []).append(hits)
                else:
                    rest.add(hits)
        cached = design.__dict__["_identity_index"] = (units, rest)
    return cached  # type: ignore[no-any-return]


def _typed_keys(design: Any) -> tuple[set[tuple[int, int]], set[tuple[int, int]]]:
    """The patterns that elaboration reached, and those among them with a type as a key."""
    cached = design.__dict__.get("_pattern_keys")
    if cached is None:
        reached: set[tuple[int, int]] = set()
        typed: set[tuple[int, int]] = set()

        def visit(o: Any) -> None:
            if isinstance(o, pyslang.ast.StructuredAssignmentPatternExpression) and o.syntax is not None:
                reached.add(_where(o.syntax))
                if len(list(o.typeSetters)):
                    typed.add(_where(o.syntax))

        design._comp.getRoot().visit(visit)
        cached = design.__dict__["_pattern_keys"] = (reached, typed)
    return cached  # type: ignore[no-any-return]


def identity_use(design: Any, module: str) -> str | None:
    """Why a copy with a package typedef instead of the type could behave otherwise, as text; None when nothing
    that `module`, a module below it, or a package, class or item of the compilation unit does can tell (Q5).

    A pattern with a key that may be a type is judged from the elaborated tree; where elaboration did not reach it,
    it counts.
    """
    units, rest = _index(design)
    todo, below = [module], {module}
    while todo:
        try:
            children = {inst.module for inst in design.module(todo.pop()).instances}
        except Exception:
            children = set()  # a primitive or a cell: no text of the design
        todo += sorted(children - below)
        below |= children
    scope = _Hits()
    scope.add(rest)
    for name in below:
        for hits in units.get(name, []):
            scope.add(hits)
    if scope.reasons:
        return f"the design uses {scope.reasons[0]}, which tells a typedef of a package from the type behind it"
    if scope.patterns:
        reached, typed = _typed_keys(design)
        if any(p in typed or p not in reached for p in scope.patterns):
            return "the design uses an assignment pattern with a type as a key, or one that is not known to be without"
    return None


_SETTABLE = ("value", "type")  # what an instance can set, as `_moved_params` has it
_STRUCTURED = re.compile(r"Struct|Union|enum<")  # a level of the key that a typedef of a package would change


_PACKAGED = re.compile(r"(\w+)::\w+(\s*\[[^\]]*\])*\Z")  # `pkg::name`, an array of it too (S10)


def _by_package(design: Any, printed: str) -> bool:
    """True when `printed` names a type of a package of the design: both readings see one declaration (S10)."""
    found = _PACKAGED.match(printed.strip())
    return found is not None and design._comp.getPackage(found.group(1)) is not None


def is_default(design: Any, default: tuple[str, str] | None, instance: tuple[str, str, bool]) -> bool:
    """True when the type of an instance is what the default of the module is when it stands alone. A type that the
    instance names as `pkg::name` must have the same name in the default as well as the same key (S10): another name
    of the same shape is another type."""
    if default is None or default[0] != instance[1]:
        return False
    return not _by_package(design, instance[0]) or "".join(default[1].split()) == "".join(instance[0].split())


def set_identity(design: Any, module: str) -> str | None:
    """Why `module` is not compared where an instance sets a type parameter to a type with a struct, a union or an
    enum in it and the module can tell a typedef from its type (Q5, S3); None when nothing is found. Applies also
    where no definition is written: the type may count as the default and be another type than it."""
    for params in design.type_parameters(module).values():
        for name, (printed, key, given) in params.items():
            if given and _STRUCTURED.search(key) and not _by_package(design, printed):
                why = identity_use(design, module)
                return None if why is None else f"the type parameter {name} of {module}: {why}"
    return None


def other_type(was: tuple[str, str, bool], now: tuple[str, str, bool]) -> bool:
    """True when the type of an instance (as `type_parameters` gives it) is not the same in two designs. The counter
    of an unreadable level is no difference, and an unreadable type counts only where an instance sets it (S5)."""
    if _UNKNOWN_N.sub("", was[1]) != _UNKNOWN_N.sub("", now[1]):
        return True
    return "<unknown" in was[1] and (was[2] or now[2])


def read_as_yosys(sources: Sequence[Any], top: str | None) -> tuple[Any, ...]:
    """Each source (files, incdirs, defines) loaded as Yosys reads it (S2)."""
    out = []
    for side in sources:
        files = [Path(f).resolve() for f in side.files]
        listing = Filelist(files, [Path(d).resolve() for d in side.incdirs], dict(side.defines), files[0].parent)
        out.append(load(listing, top, synthesis=True))
    return tuple(out)


def read_apart(known: Any, synth: Any, module: str) -> str | None:
    """Where `module` is not the same in `known` and in `synth`, its reading as Yosys reads it: an instance that only
    one has, or a parameter (value, text of its type or full type) that differs. As text; None when all agree."""
    one, two = known.snapshot(), synth.snapshot()
    here = {p for p, snap in one.items() if snap.module == module}
    there = {p for p, snap in two.items() if snap.module == module}
    for path in sorted(there - here):  # an instance that only hdl-vet reads (a simulation) is no difference
        return f"{module} has the instance {path} in the reading of Yosys only"
    here &= there
    kinds = known.module(module).param_kinds
    types = (known.type_parameters(module), synth.type_parameters(module))
    for path in sorted(here):
        for name in sorted(n for n in one[path].params.keys() | two[path].params.keys() if kinds.get(n) in _SETTABLE):
            if one[path].params.get(name) != two[path].params.get(name):
                return f"the parameter {name} of {module} at {path} is not the same in the two readings"
            a, b = (t.get(path, {}).get(name) for t in types)
            if a is not None and b is not None and other_type(a, b):
                return f"the type of the parameter {name} of {module} at {path} is not the same in the two readings"
    return None


def cannot_compare(
    baseline: Any, design: Any, extra: Sequence[Any], failed: str, modules: Sequence[str]
) -> dict[str, str]:
    """For each module that is not compared: why, from `extra` (the two designs read as Yosys reads them, input
    design first; `failed` says why they could not be read) and from what the module can tell of a type (S2, S3).
    A module without parameters is not affected by either."""
    found: dict[str, str] = {}
    yosys = "Yosys reads the design with SYNTHESIS defined and the text between translate_off and translate_on skipped"
    for module in modules:
        try:
            if not any(_settable(known, module) for known in (design, baseline)):
                continue
            why = failed
            for known, synth in zip((baseline, design), extra, strict=False):
                apart = None if why else read_apart(known, synth, module)
                why = why or (apart and f"{apart}: {yosys}") or ""
            for known in (design, baseline, *extra):
                hit = None if why else set_identity(known, module)
                if hit:
                    why = hit + (" (in the reading of Yosys, with SYNTHESIS defined)" if known in extra else "")
            if why:
                found[module] = why
        except Exception as exc:
            found[module] = f"the readings of {module} could not be compared (SYNTHESIS): {exc}"
    return found


def _settable(known: Any, module: str) -> bool:
    return any(kind in _SETTABLE for kind in known.module(module).param_kinds.values())
