"""Test helper: random sequences of structural operations and the invariants that hold for them.

Not part of the package. See the docstring of tests/ops/test_fuzz.py for the rules N1 to N9.

A call is a tuple that is both applied and written as a line of Python source, so the script that
`check` returns is what ran. Every choice is made from sorted lists with `random.Random(seed)`.
"""

from __future__ import annotations

import json
import os
import random
import re
import shutil
from collections.abc import Callable
from pathlib import Path

from hdl_vet.ops import Vet, VetError
from hdl_vet.output import write_tree
from hdl_vet.session import Session

_HEADER = re.compile(rb"^// Modified by hdl-vet[^\r\n]*(\r\n|\n)", re.MULTILINE)

# One call: ("module", module, op, args), ("instance", module, instance, op, args)
# or ("vet", op, args, kwargs).
Call = tuple

# What the generator tries, with weights. Nothing here writes logic (N3).
OPS = (
    ["add_wire"] * 4
    + ["add_port", "add_param"]
    + ["remove_wire"] * 2
    + ["remove_port", "remove_param"]
    + ["add_assign"] * 3
    + ["remove_assign"] * 2
    + ["connect"] * 2
    + ["punch_port"] * 3
    + ["propagate_param"]
)


class Failure(AssertionError):
    """An invariant did not hold. The message has the seed, the invariant and the script."""


def _lit(value: object) -> str:
    return json.dumps(value) if isinstance(value, str) else repr(value)


def render(call: Call) -> str:
    """The call as a line of Python source on a `vet`."""
    if call[0] == "module":
        _, mod, op, args = call
        head = f"vet.module({_lit(mod)}).{op}"
    elif call[0] == "instance":
        _, mod, inst, op, args = call
        head = f"vet.module({_lit(mod)}).instance({_lit(inst)}).{op}"
    else:
        _, op, args, kwargs = call
        parts = [*map(_lit, args), *(f"{k}={_lit(v)}" for k, v in kwargs.items())]
        return f"vet.{op}({', '.join(parts)})"
    return f"{head}({', '.join(map(_lit, args))})"


def run(vet: Vet, call: Call) -> None:
    if call[0] == "module":
        getattr(vet.module(call[1]), call[2])(*call[3])
    elif call[0] == "instance":
        getattr(vet.module(call[1]).instance(call[2]), call[3])(*call[4])
    else:
        getattr(vet, call[1])(*call[2], **call[3])


def _paths(vet: Vet, top: str) -> list[tuple[str, str]]:
    """(instance path, module) for every instance below the top, down to depth 4."""
    found: list[tuple[str, str]] = []

    def walk(path: str, mod: str, depth: int) -> None:
        if depth == 4:
            return
        for inst in sorted(vet.module(mod).info.instances, key=lambda i: i.name):
            found.append((f"{path}.{inst.name}", inst.module))
            walk(f"{path}.{inst.name}", inst.module, depth + 1)

    walk(top, top, 0)
    return found


class Generator:
    def __init__(self, vet: Vet, top: str, seed: int) -> None:
        self.vet, self.top = vet, top
        self.rng = random.Random(seed)  # noqa: S311 - a seed, not a secret
        self.paths = _paths(vet, top)
        self.mods = sorted({top, *(m for _, m in self.paths)})
        self.count = 0
        self.added: dict[tuple[str, str], list[str]] = {}  # (module, kind) -> names that this run added
        self.assigned: dict[str, list[str]] = {}

    def name(self, kind: str) -> str:
        self.count += 1
        return f"fz_{kind}{self.count}"

    def mine(self, mod: str, kind: str) -> list[str]:
        return self.added.setdefault((mod, kind), [])

    def pick(self, items: list) -> object:
        return self.rng.choice(sorted(items, key=lambda x: getattr(x, "name", x)))

    def make(self) -> Call | None:
        op, rng = self.rng.choice(OPS), self.rng
        mod = str(self.pick(self.mods))
        info = self.vet.module(mod).info
        if op == "add_wire":
            # Issue #170 (seed 12, N6): two add_wire calls in one module are written in another order when
            # the session is saved and restored between them. One wire at a time here; this exclusion goes
            # when the issue is fixed.
            if self.mine(mod, "w"):
                return None
            width = rng.choice([None, 1, 4, 8])
            return ("module", mod, op, (self.name("w"),) if width is None else (self.name("w"), width))
        if op == "add_port":
            return ("module", mod, op, (self.name("p"), rng.choice(["input", "output"])))
        if op == "add_param":
            return ("module", mod, op, (self.name("P"), rng.choice([1, 2, 4])))
        if op in ("remove_wire", "remove_port", "remove_param"):
            kind = "w" if op == "remove_wire" else ("p" if op == "remove_port" else "P")
            own = self.mine(mod, kind)
            if own and rng.random() < 0.8:
                return ("module", mod, op, (self.pick(own),))
            existing = {
                "remove_wire": [d.name for d in info.decls],
                "remove_port": [p.name for p in info.ports],
                "remove_param": [p.name for p in info.params],
            }[op]
            return ("module", mod, op, (self.pick(existing),)) if existing else None
        if op == "add_assign":
            own = [w for w in self.mine(mod, "w") if w not in self.assigned.get(mod, [])]
            if not own:
                return None
            ports = [p.name for p in info.ports if p.direction == "input"]
            sources = ["1'b0", "1'b1", *ports, *self.mine(mod, "w")]
            expr = str(self.pick(sources))
            if expr[0].isalpha() and rng.random() < 0.3:
                expr += "[0]"
            return ("module", mod, op, (self.pick(own), expr))
        if op == "remove_assign":
            own = self.assigned.get(mod, [])
            return ("module", mod, op, (self.pick(own),)) if own else None
        if op == "connect":
            if not info.instances:
                return None
            inst = self.pick([i.name for i in info.instances])
            row = next(i for i in info.instances if i.name == inst)
            child = self.vet.module(row.module).info
            used = {c.port for c in row.connections if c.expr.strip()}
            ports = [p for p in child.ports if p.name not in used] or list(child.ports)
            if not ports:
                return None
            port = self.pick(ports)
            if port.direction == "input":  # type: ignore[attr-defined]
                sources = ["1'b0", "1'b1", *(p.name for p in info.ports if p.direction == "input")]
            else:
                sources = self.mine(mod, "w")
            if not sources:
                return None
            return ("instance", mod, str(inst), op, (port.name, str(self.pick(sources))))  # type: ignore[attr-defined]
        if not self.paths:
            return None
        path, target = rng.choice(self.paths)
        if op == "punch_port":
            return ("vet", op, (self.name("p"), rng.choice(["input", "output"])), {"to": path})
        params = [p.name for p in self.vet.module(target).info.params]
        if not params:
            return None
        return ("vet", op, (self.pick(params),), {"to": path})

    def done(self, call: Call) -> None:
        """Keep track of what the applied call added or removed, so that later calls can use it."""
        if call[0] == "module":
            _, mod, op, args = call
            kind = {"wire": "w", "port": "p", "param": "P"}.get(op.split("_", 1)[1])
            if op.startswith("add_") and kind:
                self.mine(mod, kind).append(args[0])
            elif op.startswith("remove_") and kind and args[0] in self.mine(mod, kind):
                self.mine(mod, kind).remove(args[0])
            elif op == "add_assign":
                self.assigned.setdefault(mod, []).append(args[0])
            elif op == "remove_assign" and args[0] in self.assigned.get(mod, []):
                self.assigned[mod].remove(args[0])
        elif call[1] == "punch_port":
            # A port that was punched is not a name of a module here: left out on purpose.
            pass


def _tree(root: Path) -> dict[str, bytes]:
    """Every file of a written tree but the manifest, which holds hashes of the run and not the design."""
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in sorted(root.rglob("*"))
        if p.is_file() and p.name != "hdl-vet.json"
    }


def _copy(session: Session, filelist: Path, dest: Path) -> Path:
    """A copy of the folder of the layout root; the path of the file list in it."""
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(session.layout_root, dest)
    return dest / filelist.resolve().relative_to(session.layout_root)


def _unmark(src: Path, dest: Path) -> Path:
    """A copy of the written tree without the header line of hdl-vet in its files."""
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(src, dest)
    for path in dest.rglob("*"):
        if path.is_file() and path.name != "hdl-vet.json":
            path.write_bytes(_HEADER.sub(b"", path.read_bytes(), count=1))
    return dest


def _fail(seed: int, invariant: str, what: str, script: list[str]) -> Failure:
    body = "\n".join(script)
    out = os.environ.get("HDL_VET_FUZZ_OUT")
    if out:
        lines = "".join(f"    {line}\n" for line in script) or "    pass\n"
        (Path(out) / f"fuzz-{seed}.py").write_text(f"def apply(vet):\n{lines}", encoding="utf-8")
    return Failure(f"seed={seed} {invariant}: {what}\n{body}")


def check(
    filelist: Path,
    top: str,
    seed: int,
    work: Path,
    steps: int = 12,
    tamper: Callable[[Path], None] | None = None,
) -> list[str]:
    work = Path(work)
    work.mkdir(parents=True, exist_ok=True)
    original = Session(Path(filelist), top=top)
    calls: list[Call] = []
    script: list[str] = []
    stage = "N1"
    try:
        # The run.
        stage = "run"
        fl = _copy(original, Path(filelist), work / "in1")
        vet = Vet(Session(fl, top=top))
        gen = Generator(vet, top, seed)
        for _ in range(steps):
            call = gen.make()
            if call is None:
                continue
            try:
                run(vet, call)
            except VetError:
                continue
            gen.done(call)
            calls.append(call)
            script.append(render(call))
        result = vet.finish()
        sign_off = result.ok
        tree = None
        if sign_off:
            write_tree(vet.session, result, work / "out1")
            if tamper is not None:
                tamper(work / "out1")
            tree = _tree(work / "out1")

            # The tool refuses a tree that carries its header, so the next two stages read the written
            # tree without the header line. Everything else in it is as written.
            rel = fl.relative_to(vet.session.layout_root)
            plain = _unmark(work / "out1", work / "in2")

            # N4: the tree loads as a fresh design.
            stage = "N4"
            fresh = Session(plain / rel, top=top)
            fresh.refresh()
            fresh.design  # noqa: B018 - a load that fails raises here

            # N5: a second run changes nothing.
            stage = "N5"
            vet2 = Vet(Session(plain / rel, top=top))
            for call in calls:
                run(vet2, call)
            result2 = vet2.finish()
            if not result2.ok:
                raise _fail(seed, "N5", f"the sign-off of the second run failed:\n{result2.report()}", script)
            write_tree(vet2.session, result2, work / "out2")
            if _tree(work / "out2") != _tree(plain):
                raise _fail(seed, "N5", "the second run changed the tree", script)
            bad = [(r.op, r.target, r.status) for r in vet2.log if r.status not in ("skipped", "cancelled")]
            if bad:
                raise _fail(seed, "N5", f"the second run applied {bad}", script)

        # N6: saved and resumed is the same.
        stage = "N6"
        fl3 = _copy(original, Path(filelist), work / "in3")
        vet3 = Vet(Session(fl3, top=top))
        half = len(calls) // 2
        for call in calls[:half]:
            run(vet3, call)
        archive = work / "half.session"
        vet3.save(archive)
        vet3 = Vet.restore(archive)
        for call in calls[half:]:
            run(vet3, call)
        result3 = vet3.finish()
        if result3.ok != sign_off:
            raise _fail(seed, "N6", f"the sign-off is {result3.ok} when resumed and {sign_off} in one run", script)
        if sign_off:
            write_tree(vet3.session, result3, work / "out3")
            if _tree(work / "out3") != tree:
                raise _fail(seed, "N6", "the resumed run wrote another tree", script)
    except Failure:
        raise
    except Exception as e:
        raise _fail(seed, stage, f"{type(e).__name__}: {e}", script) from e
    return script
