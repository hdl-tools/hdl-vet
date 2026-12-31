"""Which signals of a parent take an element of a net that an instance `u_<bus>` drives (`tests/core/test_bag.py`)."""

from __future__ import annotations

from collections import Counter
from typing import Any

import pyslang

from hdl_vet.slang_adapter.host import _DesignHost
from hdl_vet.slang_adapter.pins import _refs
from hdl_vet.slang_adapter.records import BusTap


def _scope_members(scope: Any) -> Any:
    """The members of an instance body, those of the generate blocks that exist included."""
    sk = pyslang.ast.SymbolKind
    for m in scope:
        if m.kind == sk.GenerateBlockArray or (m.kind == sk.GenerateBlock and not m.isUninstantiated):
            yield from _scope_members(m)
        elif m.kind != sk.GenerateBlock:
            yield m


def _positions(typ: Any) -> tuple[int, int] | None:
    """(elements, bits) of a type whose outermost range is packed `[N-1:0]`, else None."""
    t = typ.canonicalType
    if t.kind != pyslang.ast.SymbolKind.PackedArrayType or t.range.right != 0 or t.range.left < 0:
        return None
    return t.range.left + 1, t.bitWidth


def _no_slaves(body: Any) -> int | None:
    """The value of the integer parameter `NoSlaves` of the module of `body`; None when it has none."""
    p = body.find("NoSlaves")
    if p is None or p.kind != pyslang.ast.SymbolKind.Parameter:
        return None
    value = p.value.value
    if not isinstance(value, pyslang.SVInt) or value.hasUnknown:
        return None
    return int(value)


def _spelled(syntax: Any) -> tuple[Counter[str], bool]:
    """How often each name is written as a name in an expression of the text of a module, nested modules included;
    and whether that text has a construct whose writes the elaborated design does not show (`randsequence`, the
    notifier of a timing check in `specify`) or a header port of the form `.name(expr)`, under which the outside sees
    another name."""
    kind = pyslang.syntax.SyntaxKind
    count: Counter[str] = Counter()
    hidden = False

    def add(node: Any) -> None:
        nonlocal hidden
        found = getattr(node, "kind", None)
        if found in (kind.IdentifierName, kind.IdentifierSelectName):
            count[str(node.identifier.valueText)] += 1
        elif found in (kind.RandSequenceStatement, kind.SpecifyBlock, kind.ExplicitAnsiPort, kind.ExplicitNonAnsiPort):
            hidden = True

    syntax.visit(add)
    return count, hidden


def _element(expr: Any) -> tuple[Any, int] | None:
    """(symbol, index) when `expr` is, at its root, an element of a named signal with a constant index."""
    ek = pyslang.ast.ExpressionKind
    while expr.kind == ek.Conversion and expr.isImplicit:
        expr = expr.operand
    while expr.kind in (ek.ElementSelect, ek.RangeSelect, ek.MemberAccess):
        if expr.kind == ek.ElementSelect and expr.value.kind == ek.NamedValue:
            constant = expr.selector.constant
            if constant is None or constant.value.hasUnknown:  # not a constant
                return None
            return expr.value.symbol, int(constant.value)
        expr = expr.value
    return None


class _BusOps(_DesignHost):
    """`bus_taps`."""

    def _design_uses(self) -> tuple[Counter[str], Counter[str], set[str]]:
        """Over the elaborated design: how often the expressions name each signal, how often each may be written,
        and the signals that are named by a hierarchical name. Every instance body, and the port expressions of its
        header (`.p(expr)`)."""
        ek, sk = pyslang.ast.ExpressionKind, pyslang.ast.SymbolKind
        count: Counter[str] = Counter()
        written: Counter[str] = Counter()
        hierarchical: set[str] = set()

        def add(node: Any) -> None:
            path = str(node.symbol.hierarchicalPath)
            count[path] += 1
            if node.kind == ek.HierarchicalValue:
                hierarchical.add(path)

        def write(expr: Any) -> None:
            def one(node: Any) -> None:
                written[str(node.symbol.hierarchicalPath)] += 1

            expr.visit(lookup_table={ek.NamedValue: one, ek.HierarchicalValue: one})

        steps = ("Preincrement", "Predecrement", "Postincrement", "Postdecrement")

        def assigned(node: Any) -> None:  # continuous, procedural, `force`, output port and output argument
            write(node.left)

        def stepped(node: Any) -> None:
            if node.op.name in steps:
                write(node.operand)

        def called(node: Any) -> None:  # any argument: a `ref` or a system task can write it
            for argument in node.arguments:
                write(argument)

        table = {ek.NamedValue: add, ek.HierarchicalValue: add}
        writers = {ek.Assignment: assigned, ek.UnaryOp: stepped, ek.Call: called}
        self._comp.getRoot().visit(lookup_table={**table, **writers})
        for sym in self._instances():
            for conn in sym.portConnections:
                port = conn.port
                if port.kind == sk.Port and port.direction.name in ("InOut", "Ref") and conn.expression is not None:
                    write(conn.expression)
            for port in sym.body.portList:
                for p in getattr(port, "ports", None) or (port,):  # the parts of a multiport
                    expr = getattr(p, "internalExpr", None)
                    if expr is not None:  # the visitor of the root does not reach it
                        expr.visit(lookup_table=table)
        return count, written, hierarchical

    def bus_taps(self) -> tuple[list[BusTap], frozenset[str]]:
        """One record for each plain tap: a continuous assignment of a parent that takes an element of a net that an
        output port of its bus instance drives, into a named signal; and the names of the unreadable buses.

        A bus instance is `u_<bus>` of a module with an integer parameter `NoSlaves`; only its ports named `m_*`
        count, the side that drives the slaves. The index is None when it is not a position among the slaves. A bus
        is `unreadable` when a net of it is read in any other way than by a plain tap, or is not connected whole."""
        sk, ek = pyslang.ast.SymbolKind, pyslang.ast.ExpressionKind
        found: list[BusTap] = []
        counted: tuple[Counter[str], Counter[str], set[str]] | None = None
        unreadable: set[str] = set()
        for sym in self._instances():
            members = list(_scope_members(sym.body))
            driven: dict[str, list[tuple[str, str, str, int]]] = {}  # net -> (bus, path, signal, width or 0)
            connected: Counter[str] = Counter()  # net -> its connections to bus ports
            broken: set[str] = set()  # paths of the bus instances that cannot be read
            names: dict[str, str] = {}  # path of a bus instance -> bus
            for m in members:
                if m.kind != sk.Instance or not str(m.name).startswith("u_"):
                    continue
                slaves = _no_slaves(m.body)
                if slaves is None:
                    continue
                owner, path = str(m.name)[2:], str(m.hierarchicalPath)
                names[path] = owner
                for conn in m.portConnections:
                    port, expr = conn.port, conn.expression
                    out = port.kind != sk.InterfacePort and port.direction.name == "Out"
                    if not out or expr is None or not str(port.name).startswith("m_"):
                        continue
                    if expr.kind == ek.Assignment:  # an output connection assigns the outer net
                        expr = expr.left
                    shape = None
                    if port.kind == sk.Port and expr.kind == ek.NamedValue:
                        shape = _positions(port.type)
                        if shape != _positions(expr.symbol.type):
                            shape = None
                    if shape is None:
                        broken.add(path)
                    size = slaves if shape and shape[0] == slaves else 0
                    for s in _refs(expr):
                        net = str(s.hierarchicalPath)
                        connected[net] += 1
                        driven.setdefault(net, []).append(
                            (owner, path, str(port.name).removeprefix("m_").removesuffix("_o"), size)
                        )
            if not names:
                continue
            taps: list[tuple[str, str, int]] = []  # (net, left, index)
            lefts: dict[str, set[str]] = {}  # left side of the taps -> the nets they read
            tapped: Counter[str] = Counter()  # left side -> its taps
            driven_from_outside = {  # variables that a port of the parent lets the outside write
                str(p.internalSymbol.hierarchicalPath)
                for p in sym.body.portList
                if p.kind == sk.Port and p.internalSymbol is not None and p.direction.name != "Out"
            }
            for m in members:
                if m.kind != sk.ContinuousAssign or m.assignment.kind != ek.Assignment:
                    continue
                left, element = m.assignment.left, _element(m.assignment.right)
                if left.kind != ek.NamedValue or element is None:
                    continue
                net_symbol, index = element
                net = str(net_symbol.hierarchicalPath)
                if net not in driven:
                    continue
                taps.append((net, str(left.symbol.name), index))
                target = str(left.symbol.hierarchicalPath)
                lefts.setdefault(target, set()).add(net)
                tapped[target] += 1
                # The left side is a variable of the module itself, not a net and not of an inner scope.
                nested = target != f"{sym.hierarchicalPath}.{left.symbol.name}"
                if nested or left.symbol.kind != sk.Variable or target in driven_from_outside:
                    broken.update(path for _, path, *_ in driven[net])
            plain = connected + Counter(t[0] for t in taps)
            exported = set()  # nets that are ports of the parent: they are read outside
            for p in sym.body.portList:
                inner = getattr(p, "internalSymbol", None)
                if inner is not None:
                    exported.add(str(inner.hierarchicalPath))
            if counted is None:
                counted = self._design_uses()
            reads, written, hierarchical = counted
            for target, nets in lefts.items():
                if written[target] != tapped[target]:  # something else writes the left side
                    broken.update(path for net in nets for _, path, *_ in driven[net])
            # The text too: the elaborated design has no expression for some places (a gate delay, a default
            # disable). One name in the text can give several taps, so only more names than taps counts.
            spelled, hidden = _spelled(sym.body.definition.syntax)
            if hidden:
                broken.update(names)
            for net, owners in driven.items():
                name = net.rsplit(".", 1)[-1]
                expected = sum(plain[other] for other in driven if other.rsplit(".", 1)[-1] == name)
                if reads[net] != plain[net] or spelled[name] > expected or net in exported:
                    broken.update(path for _, path, *_ in owners)
            for path in names:
                if any(target.startswith(f"{path}.m_") for target in hierarchical):
                    broken.add(path)
            for net, left_name, index in taps:
                for owner, path, signal, size in driven[net]:
                    position = index if 0 <= index < size else None
                    found.append(BusTap(owner, path, left_name, signal, position))
            unreadable.update(names[path] for path in broken)
        return found, frozenset(unreadable)
