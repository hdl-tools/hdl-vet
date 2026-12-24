"""What the body of a child reads outside itself, and what is read or written in it from outside (#240)."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

import pyslang


def _below(path: str, roots: set[str]) -> bool:
    return any(path == r or path.startswith((f"{r}.", f"{r}[")) for r in roots)


def _modport_of(conn: Any) -> list[Any] | None:
    """The members of the modport of the interface pin `conn`; None when the pin cannot be split (PL9).

    It cannot for a generic pin, a pin whose port names no modport, an element of an interface array, and a
    modport that holds anything but plain names (an expression `.r(b)`, a subroutine, a clocking block).
    """
    port = conn.port
    if port.isGeneric or not port.modport or port.declaredRange or conn.ifaceConn is None:
        return None
    iface, modport = conn.ifaceConn
    if iface is None or modport is None or str(iface.hierarchicalPath).endswith("]"):
        return None
    members = list(modport)
    for m in members:
        if m.kind != pyslang.ast.SymbolKind.ModportPort or m.syntax.kind != pyslang.syntax.SyntaxKind.ModportNamedPort:
            return None
    return members


def _body_reads_outside(body: Any) -> tuple[set[str], bool]:
    """The paths of what `body` reads, writes or calls outside itself, and whether that cannot be told (#240).

    An instance below is not entered (its own body is checked), but its pins are read here. A member that a modport
    lists, and an interface instance on a pin of this body, are no such path. A block that is not built is skipped.
    """
    sk, ek = pyslang.ast.SymbolKind, pyslang.ast.ExpressionKind
    constants = (sk.Parameter, sk.TypeParameter, sk.EnumValue, sk.Specparam, sk.Genvar, sk.Iterator)
    own = {str(body.hierarchicalPath)}
    pins: set[str] = set()
    for conn in body.parentInstance.portConnections:
        if conn.port.kind == sk.InterfacePort and conn.ifaceConn is not None and conn.ifaceConn[0] is not None:
            pins.add(str(conn.ifaceConn[0].hierarchicalPath))
            pins.update(str(m.hierarchicalPath) for m in _modport_of(conn) or ())
    found: set[str] = set()
    blind = False

    def look(n: Any) -> Any:
        nonlocal blind
        kind = getattr(n, "kind", None)
        sym = None
        if kind in (ek.NamedValue, ek.HierarchicalValue, ek.ArbitrarySymbol):
            sym = n.symbol
        elif kind == ek.Call and not n.isSystemCall:
            sym = n.subroutine
            # the C side of an import may call an exported function of the design
            blind |= bool(sym.flags & pyslang.ast.MethodFlags.DPIImport)
        elif kind == sk.Net and (resolved := _resolution(n)) is not None:
            if resolved.kind == sk.NetType:
                blind = True
            else:
                sym = resolved
        elif kind == pyslang.ast.StatementKind.RandSequence:  # visit does not enter its productions
            blind = True
        elif kind == sk.PrimitiveInstance and n.delay is not None:  # nor the delay of a gate
            n.delay.visit(look)
        elif kind == sk.GenerateBlock and n.isUninstantiated:
            return pyslang.ast.VisitAction.Skip
        elif kind == sk.Instance:
            for c in n.portConnections:
                if c.expression is not None:
                    c.expression.visit(look)
            return pyslang.ast.VisitAction.Skip
        elif kind == sk.UninstantiatedDef:  # visit does not enter the pins of a black box
            for c in n.portConnections:
                if (expr := getattr(c, "expr", None)) is None:
                    blind = True
                else:
                    expr.visit(look)
        if sym is not None and sym.kind not in constants:
            path = str(sym.hierarchicalPath)
            if path not in pins and not _below(path, own):
                found.add(path)
        return None

    body.visit(look)
    return found, blind


def _scan_definition(syntax: Any, types: set[str]) -> tuple[bool, bool]:
    """Whether a definition cannot be followed as a child, and whether it cannot be followed at all.

    `types` are the classes and the types with a virtual interface that packages and `$unit` give: an import makes
    them reachable without a scope. The second answer is for what no driver shows: an alias, a force, a procedural
    assign, a class handle, a virtual interface. What a body reads outside itself is `_body_reads_outside`.
    """
    kind = pyslang.syntax.SyntaxKind
    token = pyslang.parsing.TokenKind.Identifier
    hidden = (
        kind.NetAlias,
        kind.ProceduralForceStatement,
        kind.ProceduralReleaseStatement,
        kind.ProceduralAssignStatement,
        kind.ProceduralDeassignStatement,
        kind.VirtualInterfaceType,
        kind.ClassDeclaration,
    )
    # a nested definition reads the names around it without a dot (no parent: it is the whole tree)
    nested = syntax.parent is not None and syntax.parent.kind != kind.CompilationUnit
    opaque = False

    def look(n: Any) -> None:
        nonlocal opaque
        if isinstance(n, pyslang.parsing.Token):
            if n.kind == token:
                opaque |= n.valueText in types
        elif n.kind in hidden:
            opaque = True

    syntax.visit(look)
    return nested or opaque, opaque


def _resolution(net: Any) -> Any:
    """The resolution function of the net `net`; its nettype when that cannot be told; None when it has none."""
    nettype = net.netType
    if nettype.netKind != pyslang.ast.NetType.NetKind.UserDefined:
        return None
    if nettype.resolutionFunction is not None:
        return nettype.resolutionFunction
    # an alias of a nettype does not show the function of the nettype that it names
    return nettype if nettype.syntax.type.kind == pyslang.syntax.SyntaxKind.NamedType else None


def _shared_targets(comp: Any) -> list[str]:
    """What the hierarchical names in packages and `$unit` resolve to: no instance holds them (CB11)."""
    ek = pyslang.ast.ExpressionKind
    out: list[str] = []

    def look(n: Any) -> None:
        kind = getattr(n, "kind", None)
        if kind == ek.HierarchicalValue:
            out.append(str(n.symbol.hierarchicalPath))
        elif kind == ek.Call and not n.isSystemCall:
            out.append(str(n.subroutine.hierarchicalPath))

    for scope in [*comp.getPackages(), *comp.getCompilationUnits()]:
        if scope.name != "std":
            for member in scope:
                member.visit(look)
    return out


def _entered(instances: set[str], refs: Iterable[tuple[str, str]]) -> set[str]:
    """The instances below which a name from outside them reaches; `refs` are pairs of a host and a target path."""
    out: set[str] = set()
    for host, target in refs:
        for end in (i for i, ch in enumerate(f"{target}.") if ch == "."):
            path = target[:end]
            if path in instances and not _below(host, {path}):
                out.add(path)
    return out
