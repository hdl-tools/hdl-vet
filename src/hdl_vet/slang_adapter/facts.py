"""The signals of each instance that have no driver (#186)."""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from typing import Any, NamedTuple

import pyslang

from hdl_vet.slang_adapter.records import AdapterError


def _generated(scope: Any, prefix: str = "") -> Iterator[tuple[str, Any]]:
    """`(scoped name, symbol)` of each net or variable in the elaborated generate blocks of `scope`, at any depth.

    A block name, a loop pass as `name[index]`, then the name: `g.mid`, `g[1].t`. An unnamed block has
    the name the compiler gives it (`genblk1`). A block that the elaboration does not take is skipped.
    """
    sk = pyslang.ast.SymbolKind
    for m in scope:
        if getattr(m, "isUninstantiated", False):
            continue
        if m.kind == sk.GenerateBlock:
            yield from _generated(m, f"{prefix}{m.name}.")
        elif m.kind == sk.GenerateBlockArray:
            for p in m:
                if p.kind == sk.GenerateBlock and not p.isUninstantiated:
                    yield from _generated(p, f"{prefix}{m.name}[{p.arrayIndex}].")
        elif prefix and m.kind in (sk.Net, sk.Variable) and m.name:
            yield prefix + str(m.name), m


def _children(body: Any) -> list[Any]:
    """The instances of `body`, through instance arrays and elaborated generate blocks."""
    sk = pyslang.ast.SymbolKind
    out: list[Any] = []
    scopes = [body]
    while scopes:
        for m in scopes.pop():
            if getattr(m, "isUninstantiated", False):
                continue
            if m.kind == sk.Instance:
                out.append(m)
            elif m.kind in (sk.InstanceArray, sk.GenerateBlock, sk.GenerateBlockArray):
                scopes.append(m)
    return out


class InstanceFacts(NamedTuple):
    """One instance: its module, its signals, those without a driver, and the same for generate blocks.

    `inout` names the inout ports of the module: the body of an instance does not show their drivers.
    """

    module: str
    plain: frozenset[str]
    undriven: frozenset[str]
    scoped: frozenset[str]
    undriven_scoped: frozenset[str]
    inout: frozenset[str] = frozenset()


def _under(paths: Iterable[str], root: str | None) -> bool:
    """True when some of `paths` is `root` or lies under it."""
    return root is not None and any(p == root or p.startswith(root + ".") for p in paths)


def instance_facts(comp: Any, analysis: Any) -> dict[str, InstanceFacts]:
    """Each instance under the top by path: its module and the signals that it leaves undriven.

    Body nets and variables by name, generate-block ones by scoped name, apart (H7). A driver inside the
    module is on the canonical body only; one from outside is on the body of the instance it reaches.
    Under the second of two like parents nothing is analysed: paths from the real tree, facts from the like,
    with the drivers from outside that the child's own body shows. Bodies are kept by their path (a pyslang
    object is short-lived: its `id` is reused).
    """
    sk = pyslang.ast.SymbolKind
    cache: dict[str, tuple[Any, ...]] = {}

    def judge(member: Any, here: str) -> tuple[bool, frozenset[str]]:
        """(driven from inside the body at `here`, the containers of the drivers from outside it)."""
        try:
            drivers = analysis.getDrivers(member)
        except (TypeError, RuntimeError):
            return False, frozenset()
        inside = getattr(member, "initializer", None) is not None
        outside: set[str] = set()
        for d in drivers:
            path = str(d.containingSymbol.hierarchicalPath)
            within = path == here or path.startswith(here + ".")
            if d.isInputPort or (d.containingSymbol.kind != sk.InstanceBody and within):
                inside = True
            elif not within:
                outside.add(path)
        return inside, frozenset(outside)

    def of_body(c: Any) -> tuple[Any, ...]:
        here = str(c.hierarchicalPath)
        if here not in cache:
            named = [(str(m.name), m) for m in c if getattr(m, "name", "") and m.kind in (sk.Net, sk.Variable)]
            plain = {n: judge(m, here) for n, m in named}
            scoped = {n: judge(m, here) for n, m in _generated(c)}
            inout = frozenset(
                str(m.name) for m in c if m.kind == sk.Port and m.direction == pyslang.ast.ArgumentDirection.InOut
            )
            kids = {str(k.hierarchicalPath)[len(here) :]: k for k in _children(c)}
            cache[here] = (plain, scoped, frozenset(plain), frozenset(scoped), inout, kids)
        return cache[here]

    facts: dict[str, InstanceFacts] = {}
    todo: list[tuple[Any, Any, str | None]] = [(t, t, None) for t in comp.getRoot().topInstances]
    while todo:
        real, like, root = todo.pop()
        c = like.canonicalBody or like.body
        plain, scoped, plain_names, scoped_names, inout, kids = of_body(c)
        rpath = str(real.hierarchicalPath)
        analysed = rpath == str(like.hierarchicalPath) and like.canonicalBody is None

        def lookups(body: Any) -> tuple[Any, Any]:
            """`(plain lookup, scoped lookup)` of the members of `body`; the generate blocks are listed on first use."""
            listed: dict[str, Any] = {}

            def scoped_of(name: str) -> Any:
                if not listed:
                    listed.update(_generated(body))
                return listed.get(name)

            return body.find, scoped_of

        def undriven(
            info: dict[str, tuple[bool, frozenset[str]]],
            own: Any,
            twin: Any,
            analysed: bool,
            twin_canonical: bool,
            root: str | None,
        ) -> frozenset[str]:
            def driven(name: str, inside: bool, outside: frozenset[str]) -> bool:
                if analysed:
                    return inside or bool(outside)
                if inside:
                    return True
                # U16: a driver from outside counts when it reaches the twin itself (not its canonical sibling)
                # from the part that the like parents share (U15); or it reaches the instance's own body
                if twin_canonical:
                    if _under(outside, root):
                        return True
                elif root is not None and (m := twin(name)) is not None and _under(judge(m, "")[1], root):
                    return True
                return (m := own(name)) is not None and any(judge(m, ""))

            return frozenset(n for n, (i, o) in info.items() if not driven(n, i, o))

        own_plain, own_scoped = lookups(real.body)
        twin_plain, twin_scoped = lookups(like.body)

        facts[rpath] = InstanceFacts(
            str(c.definition.name),
            plain_names,
            undriven(plain, own_plain, twin_plain, analysed, like.canonicalBody is None, root),
            scoped_names,
            undriven(scoped, own_scoped, twin_scoped, analysed, like.canonicalBody is None, root),
            inout,
        )
        base = str(real.body.hierarchicalPath)
        for k in _children(real.body):
            rel = str(k.hierarchicalPath)[len(base) :]
            shared = base == str(c.hierarchicalPath)
            twin = k if shared else kids.get(rel)
            if twin is None:
                raise AdapterError(f"instance {k.hierarchicalPath}: no like under the analysed parent")
            # U17: below a twin the shared part is its canonical body, not the root of an outer like parent
            todo.append((k, twin, None if shared else str(c.hierarchicalPath)))
    return facts
