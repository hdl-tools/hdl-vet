"""The interface ports of the instances of a module, as the wrapper of the equivalence check needs them.

See `tests/ops/test_interface_wrap.py` and `test_interface_wrap_review.py` for the rules. A module instance
gives a `Shape`, or a text that says which port cannot be taken and why.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any

import pyslang

from hdl_vet.slang_adapter.host import _DesignHost
from hdl_vet.slang_adapter.snapshots import _deep, _value

__all__ = ["IfacePort", "Member", "Shape"]

_Params = tuple[tuple[str, str, str], ...]  # (name, value as text, type) of each value parameter that can be set

# The members that an interface may hold: none of them is logic. A variable or net is checked on its own.
_PLAIN_MEMBERS = frozenset(
    {
        "Parameter",
        "TypeParameter",
        "Modport",
        "TypeAlias",
        "ForwardingTypedef",
        "Subroutine",
        "ClockingBlock",
        "WildcardImport",
        "ExplicitImport",
        "TransparentMember",
        "EnumValue",
        "Genvar",
        "EmptyMember",
    }
)


class _Refused(Exception):
    pass


@dataclass(frozen=True)
class Member:
    name: str
    direction: str  # "input" | "output"
    width: int
    type_key: str


@dataclass(frozen=True)
class IfacePort:
    name: str
    interface: str
    modport: str
    params: _Params
    members: tuple[Member, ...]


@dataclass(frozen=True)
class Shape:
    params: _Params  # of the module
    ports: tuple[tuple[str, str, int], ...]  # the plain ports: (name, direction, width)
    ifaces: tuple[IfacePort, ...]


def _params_of(body: Any) -> _Params:
    sk = pyslang.ast.SymbolKind
    return tuple(
        (str(p.name), _value(p.value, p.type), _deep(p.type))
        for p in body.parameters
        if p.kind == sk.Parameter and not p.isLocalParam
    )


def _direction(d: Any, what: str) -> str:
    found = {"In": "input", "Out": "output"}.get(d.name)
    if found is None:
        raise _Refused(f"{what} is {'inout' if d.name == 'InOut' else 'ref'}")
    return found


def _no_logic(body: Any) -> None:
    """Refuse an interface with ports or with anything that can drive or change a signal."""
    sk = pyslang.ast.SymbolKind
    name = body.definition.name
    if list(body.portList):
        raise _Refused(f"the interface {name} has ports of its own")
    for m in body:
        if m.kind in (sk.Variable, sk.Net):
            if m.initializer is None and (m.kind == sk.Variable or m.netType.name in ("wire", "uwire", "tri")):
                continue
        elif m.kind.name in _PLAIN_MEMBERS:
            continue
        raise _Refused(f"the interface {name} has logic of its own ({m.kind.name} {m.name})".replace(" )", ")"))
    if any(p.kind == sk.TypeParameter and p.isOverridden for p in body.parameters):
        raise _Refused(f"the interface {name} has a type parameter that the instance sets")


def _members(modport: Any, port: str) -> tuple[Member, ...]:
    sk = pyslang.ast.SymbolKind
    found = []
    for q in modport:
        what = f"the member {port}.{q.name} of the modport {modport.name}"
        if q.kind != sk.ModportPort:
            kind = "a clocking block" if q.kind == sk.ModportClocking else "a task or function"
            raise _Refused(f"{what} is {kind}")
        direction = _direction(q.direction, what)
        inner = q.internalSymbol
        if inner is None or inner.name != q.name or inner.kind not in (sk.Variable, sk.Net):
            raise _Refused(f"{what} is a modport expression")
        if inner.kind == sk.Net:  # IR1: the wrapper would drop a driver of the net that is outside the module
            raise _Refused(f"{what} is a net")
        if not q.type.isIntegral:
            raise _Refused(f"{what} has a type that is not packed")
        found.append(Member(str(q.name), direction, q.type.bitWidth, _deep(q.type)))
    return tuple(found)


def _iface_port(port: Any, conn: Any) -> IfacePort:
    if port.isGeneric:
        raise _Refused("it is a generic interface port")
    iface = None if conn is None else conn.ifaceConn
    if iface is None or iface[0] is None:
        raise _Refused("it is not connected to an interface instance")
    instance, modport = iface
    if instance.kind != pyslang.ast.SymbolKind.Instance:
        raise _Refused("it is an array of interfaces")
    name = port.modport or ("" if modport is None else modport.name)
    if not name:
        raise _Refused("it has no modport")
    body = instance.body
    _no_logic(body)
    found = body.find(name)
    if found is None:
        raise _Refused(f"the modport {name} was not found")
    return IfacePort(
        str(port.name), str(body.definition.name), str(name), _params_of(body), _members(found, str(port.name))
    )


def _identifiers(syntax: Any) -> frozenset[str]:
    """Every identifier in the text of a module: no name that it declares is missing."""
    found: set[str] = set()

    def visit(n: Any) -> None:
        if isinstance(n, pyslang.parsing.Token) and n.kind == pyslang.parsing.TokenKind.Identifier:
            found.add(n.valueText)

    syntax.visit(visit)
    return frozenset(found)


def _shared(sym: Any) -> str | None:
    """IR2: two interface ports connected to one interface instance, as a refusal."""
    seen: dict[str, str] = {}
    for conn in sym.portConnections:
        if conn.port.kind == pyslang.ast.SymbolKind.InterfacePort:
            instance = conn.ifaceConn[0]
            if instance is not None:
                other = seen.setdefault(str(instance.hierarchicalPath), str(conn.port.name))
                if other != conn.port.name:
                    return f"port {other}, {conn.port.name}: they are connected to the same interface instance"
    return None


def _writers(sym: Any, port: str, iface: IfacePort, modport: Any, analysis: Any) -> IfacePort | str:
    """IR6 and IR7 for the output members that something outside the instance writes.

    One that the instance never writes is an input of the wrapper; one that it writes too is a refusal. slang may
    record a write made through a passed-on port at an instance above the writer, so a record at an instance above
    this one may be a write from inside: that is a refusal too. The check of the wrapper, which has one instance,
    sees a write from inside again.
    """
    inside = str(sym.hierarchicalPath)
    outputs = {m.name for m in iface.members if m.direction == "output"}
    inputs = set()
    for q in modport:
        if q.name not in outputs:
            continue
        own = outer = False
        for driver in analysis.getDrivers(q.internalSymbol):
            where = driver.containingSymbol
            path = str(where.hierarchicalPath)
            if path == inside or path.startswith(inside + "."):
                own = True
            elif where.kind == pyslang.ast.SymbolKind.Instance and inside.startswith(path + "."):
                return f"port {port}: it cannot be told whether the module writes the member {port}.{q.name}"
            else:
                outer = True
        if own and outer:
            return f"port {port}: the member {port}.{q.name} is also written outside the instance"
        if outer:
            inputs.add(q.name)
    members = tuple(replace(m, direction="input") if m.name in inputs else m for m in iface.members)
    return replace(iface, members=members)


def _shape_of(sym: Any, analyze: Callable[[], Any]) -> Shape | str | None:
    """None for an instance with no interface port."""
    sk = pyslang.ast.SymbolKind
    ports = list(sym.body.portList)
    if not any(p.kind == sk.InterfacePort for p in ports):
        return None
    conns = {c.port.name: c for c in sym.portConnections}
    shared = _shared(sym)
    if shared is not None:
        return shared
    plain: list[tuple[str, str, int]] = []
    ifaces: list[IfacePort] = []
    for port in ports:
        try:
            if port.kind == sk.InterfacePort:
                conn: Any = conns.get(port.name)
                found = _iface_port(port, conn)
                instance, _ = conn.ifaceConn
                seen = _writers(sym, str(port.name), found, instance.body.find(found.modport), analyze())
                if isinstance(seen, str):
                    return seen
                ifaces.append(seen)
                continue
            if port.kind != sk.Port or not port.name:
                raise _Refused("it is not a plain port")
            direction = _direction(port.direction, "it")
            if not port.type.isIntegral:
                raise _Refused("its type is not packed")
            if direction == "input" and port.type.canonicalType.kind == sk.EnumType:
                raise _Refused("it is an input of an enum type")
            plain.append((str(port.name), direction, port.type.bitWidth))
        except _Refused as exc:
            return f"port {port.name}: {exc}"
    names = _identifiers(sym.body.definition.syntax)
    for iface in ifaces:  # IR4
        for member in iface.members:
            flat = f"{iface.name}__{member.name}"
            if flat in names:
                return (
                    f"port {iface.name}: the name {flat} of the wrapper port for the member {member.name} "
                    "is also a name in the module"
                )
    return Shape(_params_of(sym.body), tuple(plain), tuple(ifaces))


def _unwritten(sym: Any, analysis: Any) -> set[str] | None:
    """The output modport members that this instance does not write in every bit; None when that cannot be told."""
    inside = str(sym.hierarchicalPath)
    found: set[str] = set()
    for conn in sym.portConnections:
        if conn.port.kind != pyslang.ast.SymbolKind.InterfacePort:
            continue
        instance, modport = conn.ifaceConn
        name = conn.port.modport or ("" if modport is None else modport.name)
        if instance is None or instance.kind != pyslang.ast.SymbolKind.Instance or not name:
            return None
        for q in instance.body.find(name):
            if q.kind != pyslang.ast.SymbolKind.ModportPort or str(q.direction).split(".")[-1] != "Out":
                continue
            member = q.internalSymbol
            if member is None or not q.type.isIntegral:
                return None
            bits: set[int] = set()
            for driver in analysis.getDrivers(member):
                path = str(driver.containingSymbol.hierarchicalPath)
                if path == inside or path.startswith(inside + "."):
                    bits.update(range(driver.bounds[0], driver.bounds[1] + 1))
            if len(bits) < q.type.bitWidth:
                found.add(str(q.name))
    return found


class _IfaceOps(_DesignHost):
    def hides_a_member(self, module: str) -> bool:
        """True when `module` cannot be compared with the hierarchy of its children kept.

        slang then makes each output modport member a port, and one that the instance does not write drives x on the
        member. This matters when a module at or below `module` names the member.
        """
        everyone = list(self._instances())
        for top in everyone:
            if top.body.definition.name != module:
                continue
            path = str(top.hierarchicalPath)
            below = [s for s in everyone if str(s.hierarchicalPath).startswith(path + ".")]
            unwritten: set[str] = set()
            for sym in (top, *below):
                found = _unwritten(self._view(sym), self._analyze())
                if found is None:
                    return True
                unwritten |= found
            if unwritten and any(unwritten & _identifiers(s.body.syntax) for s in (top, *below) if s.body.syntax):
                return True
        return False

    def iface_shapes(self, module: str) -> dict[str, Shape | str]:
        """For each instance of `module` that has an interface port, by path: its `Shape`, or why it has none."""
        out: dict[str, Shape | str] = {}
        for sym in self._instances():
            if sym.body.definition.name == module:
                shape = _shape_of(self._view(sym), self._analyze)
                if shape is not None:
                    out[str(sym.hierarchicalPath)] = shape
        return out
