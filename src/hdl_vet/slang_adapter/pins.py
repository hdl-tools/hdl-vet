"""The connections of the instances of a module, as the compiler resolves them: one pin, and the output nets that
something outside an instance drives (`tests/ops/test_output_drivers.py`)."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

import pyslang

from hdl_vet.slang_adapter.host import _DesignHost
from hdl_vet.slang_adapter.records import PinConn
from hdl_vet.slang_adapter.text import _clean_text

_LITERALS = frozenset(
    {
        pyslang.syntax.SyntaxKind.IntegerLiteralExpression,
        pyslang.syntax.SyntaxKind.IntegerVectorExpression,
        pyslang.syntax.SyntaxKind.UnbasedUnsizedLiteralExpression,
    }
)
# A literal of the value 0: no x or z digit, no sign marker, no brackets (those are other syntax nodes).
_ZERO = re.compile(r"(?:\d+)?'[bBoOdDhH]0[0_]*\Z|0[0_]*\Z|'0\Z")
_INDEX = re.compile(r"\[[^\]]*\]")
# Net types whose value comes only from drivers; any other gives a value by itself or cannot be judged.
_PLAIN_NETS = frozenset({"Wire", "Tri", "WAnd", "WOr", "TriAnd", "TriOr", "UWire"})


def _refs(expr: Any) -> list[Any]:
    """Every value symbol that an expression names, the indices of its selects included."""
    ek = pyslang.ast.ExpressionKind
    found: list[Any] = []

    def visit(n: Any) -> None:
        if getattr(n, "kind", None) in (ek.NamedValue, ek.HierarchicalValue):
            found.append(n.symbol)

    expr.visit(visit)
    return found


def _is_net_ref(expr: Any) -> bool:
    """True when the expression is a net, a select of one, or a concatenation of them: nothing that drives a value."""
    ek = pyslang.ast.ExpressionKind
    while expr.kind == ek.Assignment or (expr.kind == ek.Conversion and expr.isImplicit):
        expr = expr.left if expr.kind == ek.Assignment else expr.operand
    if expr.kind == ek.Concatenation:
        return all(_is_net_ref(e) for e in expr.operands)
    while expr.kind in (ek.ElementSelect, ek.RangeSelect, ek.MemberAccess):
        expr = expr.value
    return expr.kind in (ek.NamedValue, ek.HierarchicalValue) and expr.symbol.kind == pyslang.ast.SymbolKind.Net


def _members(scope: Any) -> Any:
    """The members of an instance body, those of its generate blocks included."""
    sk = pyslang.ast.SymbolKind
    for m in scope:
        if m.kind in (sk.GenerateBlock, sk.GenerateBlockArray):
            yield from _members(m)
        else:
            yield m


def _forced(comp: Any) -> Any:
    """Every value symbol that a `force` statement of the design names, with the place that holds the statement."""
    ast = pyslang.ast
    found: list[tuple[Any, str]] = []

    def visit(n: Any) -> None:
        if getattr(n, "kind", None) == ast.StatementKind.ProceduralAssign and n.isForce:
            for s in _refs(n.assignment.left):
                if s.kind == ast.SymbolKind.ModportPort:
                    s = s.internalSymbol
                found.append((s, _clean_text(n.syntax) if n.syntax is not None else "force"))

    for scope in (comp.getRoot(), *comp.getPackages(), *comp.getCompilationUnits()):
        scope.visit(visit)
    return found


def _below(path: str, instance: str) -> bool:
    return path == instance or path.startswith(instance + ".")


class _NetGraph:
    """Which nets are one net through the ports and aliases of the design."""

    def __init__(self, instances: tuple[Any, ...], comp: Any) -> None:
        sk = pyslang.ast.SymbolKind
        self.nets: dict[str, Any] = {}
        self.links: dict[str, set[str]] = {}
        self.ports: set[tuple[str, str]] = set()  # (outer net, child): the child's output port is followed inside
        self.inner: set[str] = set()  # input port nets whose outside is followed through the connection
        self.unknown: dict[str, str] = {}  # net -> why its drivers cannot be told
        real: set[tuple[str, str]] = set()  # (outer net, child): another connection of the child stands for itself
        # A force overrides every driver and slang lists none for it; wherever it is written, it counts.
        self.forced = {self.add(s): text for s, text in _forced(comp) if s.kind == sk.Net}
        for sym in instances:
            here = str(sym.hierarchicalPath)
            for conn in sym.portConnections:
                port, expr = conn.port, conn.expression
                if port.kind == sk.InterfacePort or expr is None:
                    continue
                outer = [self.add(s) for s in _refs(expr) if s.kind == sk.Net]
                inner = port.internalSymbol if port.kind == sk.Port else None
                if inner is None or inner.kind != sk.Net:
                    real.update((o, here) for o in outer)
                    continue
                name = self.add(inner)
                for o in outer:
                    self.link(o, name)
                direction = port.direction.name
                if direction == "Out":
                    self.ports.update((o, here) for o in outer)
                else:
                    real.update((o, here) for o in outer)
                    if direction == "In" and _is_net_ref(expr):
                        self.inner.add(name)
            for m in _members(sym.body):
                if m.kind == sk.NetAlias:
                    ends = [self.add(s) for e in m.netReferences for s in _refs(e)]
                    for end in ends[1:]:
                        self.link(ends[0], end)
                elif m.kind == sk.UninstantiatedDef:  # a black box: what it drives is not known
                    for c in m.portConnections:
                        expr = getattr(c, "expr", None)
                        for s in [] if expr is None else _refs(expr):
                            self.unknown[self.add(s)] = f"{m.hierarchicalPath}, which has no definition, connects to it"
        self.ports -= real

    def add(self, symbol: Any) -> str:
        path = str(symbol.hierarchicalPath)
        self.nets[path] = symbol
        return path

    def link(self, a: str, b: str) -> None:
        self.links.setdefault(a, set()).add(b)
        self.links.setdefault(b, set()).add(a)

    def outside_driver(self, start: list[str], inside: str, analysis: Any) -> str | None:
        """Why the nets of `start` may have a driver that is not below the instance `inside`, else None."""
        sk = pyslang.ast.SymbolKind
        todo, seen = list(start), set(start)
        while todo:
            net = todo.pop()
            if net in self.unknown:
                return self.unknown[net]
            if net in self.forced:
                return f"{net} is the target of `{self.forced[net]}`"
            kind = self.nets[net].netType.netKind.name
            if kind not in _PLAIN_NETS:  # slang lists no driver for the value of a supply, pull or held charge
                return f"{net} has a net type ({kind}) whose value cannot be judged from its drivers"
            for driver in analysis.getDrivers(self.nets[net]):
                where = driver.containingSymbol
                path = str(where.hierarchicalPath)
                if _below(path, inside):
                    continue
                if (
                    where.kind == sk.Instance
                    and (net, path) in self.ports
                    and driver.flags & pyslang.analysis.DriverFlags.OutputPort.value
                ):
                    continue  # the value of a child's output port: its own net is looked at
                if net in self.inner and driver.isInputPort:
                    continue  # the value of the connection: the outer net is looked at
                return f"{net} is driven in {path}"
            new = [n for n in self.links.get(net, ()) if n not in seen and not _below(n, inside)]
            seen.update(new)
            todo += new
        return None


class _PinOps(_DesignHost):
    """`pin_connections` and `driven_outputs`."""

    def driven_outputs(self, modules: Sequence[str]) -> dict[str, str]:
        """For each module of `modules` with an instance that has an output port of a net type whose outside net is
        driven by something else than that instance (or may be): why, as text."""
        found: dict[str, str] = {}
        try:
            sk = pyslang.ast.SymbolKind
            graph: _NetGraph | None = None
            everyone = self._instances()
            for sym in everyone:
                module = str(sym.body.definition.name)
                if module not in modules or module in found:
                    continue
                inside = str(sym.hierarchicalPath)
                outputs: list[tuple[str, list[Any]]] = []
                for conn in sym.portConnections:
                    port, expr = conn.port, conn.expression
                    if port.kind == sk.InterfacePort or expr is None or port.direction.name != "Out":
                        continue
                    inner = port.internalSymbol if port.kind == sk.Port else None
                    if inner is None:
                        found[module] = f"{module}: port {port.name} of {inside}: it cannot be told what drives it"
                    elif inner.kind == sk.Net:
                        outputs.append((str(port.name), _refs(expr)))
                for i, (name, refs) in enumerate(outputs):
                    graph = graph or _NetGraph(everyone, self._comp)
                    others = {str(s.hierarchicalPath) for _, r in outputs[:i] + outputs[i + 1 :] for s in r}
                    nets = [graph.add(s) for s in refs if s.kind == sk.Net]
                    why = None
                    if any(s.kind not in (sk.Net, sk.Variable, sk.Parameter, sk.Genvar, sk.EnumValue) for s in refs):
                        why = "its connection is not a plain signal"
                    elif others & set(nets):
                        why = "another output port of the instance is on the same net"
                    elif nets:
                        why = graph.outside_driver(nets, inside, self._analyze())
                    if why is not None:
                        found.setdefault(
                            module, f"{module}: port {name} of {inside} is a net that may be driven outside: {why}"
                        )
        except Exception as exc:
            why = f"the drivers of the output ports could not be listed ({type(exc).__name__})"
            return {module: found.get(module, f"{module}: {why}") for module in modules}
        return found

    def pin_connections(self, child: str, pin: str) -> list[PinConn]:
        """The connection of `pin` on each elaborated instance of the module `child`.

        Every elaboration of the parent counts: one entry for each distinct (parent module, instance path,
        connection). An instance with no connection for the pin has the text "".
        """
        ek = pyslang.ast.ExpressionKind
        found: dict[tuple[str, str, str], PinConn] = {}
        for sym in self._instances():
            if sym.body.definition.name != child:
                continue
            parent = sym.parentScope.containingInstance if sym.parentScope is not None else None
            if parent is None:
                continue  # a top instance has no parent
            # A multiport is reported as its constituents, as the instance's own connection list does.
            names = {pin}
            for p in sym.body.portList:
                if p.name == pin and p.kind == pyslang.ast.SymbolKind.MultiPort:
                    names = {str(q.name) for q in p.ports}
            exprs = [c.expression for c in sym.portConnections if str(c.port.name) in names]
            for expr in exprs or [None]:
                while expr is not None and (
                    expr.kind == ek.Assignment or (expr.kind == ek.Conversion and expr.isImplicit)
                ):
                    expr = expr.left if expr.kind == ek.Assignment else expr.operand
                text, kind, port = "", "other", ""
                if expr is not None:
                    if expr.syntax is None:  # an implicit `.name` or `.*`: the signal of that name
                        symbol = getattr(expr, "symbol", None)
                        text = str(getattr(symbol, "name", None) or pin)
                    else:
                        text = _clean_text(expr.syntax)
                    port = self._parent_port(parent, expr)
                    if port:
                        kind = "port"
                    elif self._is_zero(expr):
                        kind = "zero"
                path, base = str(sym.hierarchicalPath), str(parent.hierarchicalPath)
                label = _INDEX.sub("", path[len(base) + 1 :])
                module = str(parent.definition.name)
                found.setdefault(
                    (module, label, text), PinConn(module, label, text, kind, port if kind == "port" else "")
                )
        return list(found.values())

    @staticmethod
    def _parent_port(parent: Any, expr: Any) -> str:
        """The name of the input port of `parent` that the expression is, else ''. The symbol decides, not the text."""
        if expr.kind != pyslang.ast.ExpressionKind.NamedValue:
            return ""
        target = str(expr.symbol.hierarchicalPath)
        for port in parent.portList:
            inner = getattr(port, "internalSymbol", None)
            is_input = port.kind == pyslang.ast.SymbolKind.Port and port.direction.name == "In"
            if is_input and inner is not None and str(inner.hierarchicalPath) == target:
                return str(port.name)
        return ""

    def _is_zero(self, expr: Any) -> bool:
        """True when the connection is, as written, one literal of the value 0 (not in brackets, not from a macro)."""
        syntax = expr.syntax
        if syntax is None or syntax.kind not in _LITERALS:
            return False
        first = syntax.getFirstToken()
        if not first or self._sm.isMacroLoc(first.location):
            return False
        return _ZERO.match(str(syntax).strip()) is not None
