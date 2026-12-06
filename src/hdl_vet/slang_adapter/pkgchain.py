"""How a package gives a name of another package through its imports and exports (rules D68 to D71)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

_EXPORTS = ("PackageExportDeclaration", "PackageExportAllDeclaration")
_UNREADABLE = "a package that cannot be read"

# (plain, directive, packages on the chain)
Gives = tuple[bool, str | None, frozenset[str]]


def _kind(node: Any) -> str:
    return str(node.kind).rsplit(".", 1)[-1]


def package_gives(
    comp: Any,
    label_at: Callable[[Any, Any], str | None],
    imported: str,
    package: str,
    name: str,
    seen: frozenset[str] = frozenset(),
) -> Gives | None:
    """How the package `imported` gives `name` as the one of `package`, read from its own items.

    A package gives a name when it imports it (from `package`, or from a package that gives it) and
    exports it (`export pk::*`, `export pk::name`, `export *::*`). The export may name the package of the
    import, the declaring package, or any package on the chain between them. Each item counts with its own
    directive, judged by `label_at(location, syntax)`. The answer is (plain, directive, chain): plain when
    some way has no directive on any item. None when the package gives nothing. A package that cannot be
    read, or that loops, answers as a conditional way, the safe side.
    """
    pkg = comp.getPackage(imported)
    syntax = None if pkg is None else pkg.syntax
    if syntax is None or imported in seen:
        return (False, _UNREADABLE, frozenset({imported, package}))  # fail safe: refused, never taken
    members = list(getattr(syntax, "members", []))
    exports = [m for m in members if _kind(m) in _EXPORTS]
    found: list[tuple[bool, str | None]] = []
    chain = {imported}
    for m in members:
        if _kind(m) != "PackageImportDeclaration":
            continue
        for item in m.items:
            if item.item.rawText not in ("*", name):
                continue
            source = str(item.package.valueText)
            via: Gives | None = (
                (True, None, frozenset({package}))
                if source == package
                else package_gives(comp, label_at, source, package, name, seen | {imported})
            )
            if via is None:
                continue
            reach = {source, package, *via[2]}
            for e in exports:
                for item_e in [None] if _kind(e) == "PackageExportAllDeclaration" else e.items:
                    if item_e is not None and not (
                        str(item_e.package.valueText) in reach and item_e.item.rawText in ("*", name)
                    ):
                        continue
                    mine = [
                        label_at(x.getFirstToken().location, syntax) for x in (item, e if item_e is None else item_e)
                    ]
                    label = next((x for x in [*mine, via[1]] if x is not None), None)
                    found.append((label is None and via[0], label))
                    chain |= reach
    if not found:
        return None
    plain = any(f[0] for f in found)
    return plain, None if plain else next((f[1] for f in found if f[1] is not None), None), frozenset(chain)
