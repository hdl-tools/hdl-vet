"""The walk over the combinational logic of a module: what a net drives."""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping
from typing import Any, NamedTuple

import pyslang

from hdl_vet.slang_adapter.host import _DesignHost
from hdl_vet.slang_adapter.records import AdapterError
from hdl_vet.slang_adapter.text import _first_token


def _below(path: str, roots: set[str]) -> bool:
    return any(path == r or path.startswith((f"{r}.", f"{r}[")) for r in roots)


def _instance_of(symbol: Any) -> str:
    """The path of the instance whose body holds `symbol` (of the body itself for a body)."""
    if symbol.kind != pyslang.ast.SymbolKind.InstanceBody:
        symbol = symbol.parentScope.containingInstance
    return "" if symbol is None else str(symbol.hierarchicalPath)


def _modport_of(conn: Any) -> list[Any] | None:
    """The members of the modport of the interface pin `conn`; None when the pin cannot be split (PL9).

    It cannot for a generic pin, a pin whose port names no modport, an element of an interface array, and a
    modport that holds anything but plain names (an expression `.r(b)`, a subroutine, a clocking block).
    """
    port = conn.port
    if port.isGeneric or not port.modport or port.declaredRange or conn.ifaceConn is None:
        return None
    iface, modport = conn.ifaceConn
    if modport is None or str(iface.hierarchicalPath).endswith("]"):
        return None
    members = list(modport)
    for m in members:
        if m.kind != pyslang.ast.SymbolKind.ModportPort or m.syntax.kind != pyslang.syntax.SyntaxKind.ModportNamedPort:
            return None
    return members


def _written(expr: Any) -> list[Any] | None:
    """The signals that the left side `expr` of an output pin writes; None when they cannot be told."""
    ek = pyslang.ast.ExpressionKind
    if expr.kind == ek.Assignment:
        return _written(expr.left)
    if expr.kind in (ek.NamedValue, ek.HierarchicalValue):
        return [expr.symbol]
    if expr.kind in (ek.ElementSelect, ek.RangeSelect, ek.MemberAccess):
        return _written(expr.value)
    if expr.kind == ek.Concatenation:
        parts = [_written(x) for x in expr.operands]
        return None if None in parts else [s for part in parts if part is not None for s in part]
    return None


def _is_output(port: Any) -> bool:
    """Whether a signal that only passes through `port` is seen by the parent."""
    return bool(port.kind != pyslang.ast.SymbolKind.Port or port.direction != pyslang.ast.ArgumentDirection.In)


def _black_box(scope: Any) -> bool:
    """Whether `scope` holds an instance of a module that is not there."""
    sk = pyslang.ast.SymbolKind
    for m in scope:
        if m.kind == sk.UninstantiatedDef:
            return True
        if m.kind in (sk.InstanceArray, sk.GenerateBlock, sk.GenerateBlockArray) and (
            not getattr(m, "isUninstantiated", False) and _black_box(m)
        ):
            return True
    return False


def _passes_on(body: Any) -> bool:
    """Whether an instance below `body` has an interface pin, or `body` holds a black box."""
    sk = pyslang.ast.SymbolKind
    for m in body:
        if m.kind == sk.UninstantiatedDef:
            return True
        if m.kind in (sk.InstanceArray, sk.GenerateBlock, sk.GenerateBlockArray):
            if not getattr(m, "isUninstantiated", False) and _passes_on(m):
                return True
        elif m.kind == sk.Instance and (
            any(c.port.kind == sk.InterfacePort for c in m.portConnections) or _passes_on(m.body)
        ):
            return True
    return False


def _modport_pins(inst: Any) -> list[tuple[Any, bool, frozenset[str]]] | None:
    """Each interface pin of `inst` with whether `inst` reads it and the members it drives; None: cannot split."""
    ad = pyslang.ast.ArgumentDirection
    pins: list[tuple[Any, bool, frozenset[str]]] = []
    for conn in inst.portConnections:
        if conn.port.kind != pyslang.ast.SymbolKind.InterfacePort:
            continue
        members = _modport_of(conn)
        if members is None or conn.expression is None:
            return None
        reads = any(m.direction != ad.Out for m in members)
        pins.append((conn, reads, frozenset(str(m.name) for m in members if m.direction != ad.In)))
    return None if pins and _passes_on(inst.body) else pins


def _member_names(inst: Any) -> dict[str, frozenset[str]]:
    """Per interface pin of `inst` that can be split, the names that its modport lists."""
    out: dict[str, frozenset[str]] = {}
    for conn in inst.portConnections:
        if conn.port.kind == pyslang.ast.SymbolKind.InterfacePort and (members := _modport_of(conn)) is not None:
            out[str(conn.port.name)] = frozenset(str(m.name) for m in members)
    return out


def _member_of_pin(node: Any, pins: dict[str, frozenset[str]]) -> bool:
    """Whether the scoped name `node` is `<pin>.<member>`, or goes on below such a member."""
    kind = pyslang.syntax.SyntaxKind
    while node.left.kind == kind.ScopedName:
        if node.separator.kind != pyslang.parsing.TokenKind.Dot:
            return False
        node = node.left
    names = (kind.IdentifierName, kind.IdentifierSelectName)
    return (
        node.separator.kind == pyslang.parsing.TokenKind.Dot
        and node.left.kind == kind.IdentifierName
        and node.right.kind in names
        and str(node.right.identifier.valueText) in pins.get(str(node.left.identifier.valueText), ())
    )


def _scan_definition(
    syntax: Any, signals: set[str], types: set[str], pins: dict[str, frozenset[str]]
) -> tuple[bool, bool]:
    """Whether a definition cannot be followed as a child, and whether it cannot be followed at all.

    `signals` and `types` are the names that packages and `$unit` give (signals and subroutines; classes and types
    with a virtual interface): an import makes them reachable without a scope. The second answer is for what no
    driver shows: an alias, a force, a procedural assign, a class handle, a virtual interface. A member of an
    interface pin (`pins`, of `_member_names`) is written with a dot and is no hierarchical name.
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
    unfollowed = syntax.parent is not None and syntax.parent.kind != kind.CompilationUnit
    opaque = False

    def look(n: Any) -> None:
        nonlocal unfollowed, opaque
        if isinstance(n, pyslang.parsing.Token):
            if n.kind == token:
                unfollowed |= n.valueText in signals
                opaque |= n.valueText in types
        elif n.kind in hidden:
            opaque = True
        elif (n.kind == kind.ScopedName and not _member_of_pin(n, pins)) or (
            n.kind == kind.InvocationExpression and n.left.kind != kind.SystemName
        ):
            unfollowed = True

    syntax.visit(look)
    return unfollowed or opaque, opaque


def _hides(t: Any) -> bool:
    """Whether the type `t` is a class or holds a virtual interface."""
    t = t.canonicalType
    if t.isClass or t.isVirtualInterface:
        return True
    if t.isUnpackedArray:
        return _hides(t.arrayElementType)
    sk = pyslang.ast.SymbolKind
    fields = t if t.kind in (sk.UnpackedStructType, sk.UnpackedUnionType) else ()
    return any(_hides(f.type) for f in fields if f.kind == sk.Field)


class _Body(NamedTuple):
    """One elaborated body of a module, as the walk reads it."""

    body: Any
    names: set[str]
    fanout: dict[str, set[str]] | None  # None: every name drives every name
    reads: Any  # the module-level names that an expression reads
    blind: list[bool]  # `_cannot_follow` of the body, once it is asked
    fed: Any  # whether a child reads the net on an output pin (PL12)

    def closure(self, starts: Iterable[str]) -> set[str]:
        """The names that the names `starts` drive."""
        if self.fanout is None:
            return set(self.names)
        seen: set[str] = set()
        stack = list(starts)
        while stack:
            if new := self.fanout.get(stack.pop(), set()) - seen:
                seen |= new
                stack.extend(new)
        return seen


def _leaf_ports(port: Any) -> list[Any]:
    """The ports that connections name for `port`: a port expression `.a({p, q})` is connected as `p` and `q`."""
    if port.kind != pyslang.ast.SymbolKind.MultiPort:
        return [port]
    return [leaf for part in port.ports for leaf in _leaf_ports(part)]


def _port_names(port: Any) -> set[str] | None:
    """The names in the body behind `port`; None when they cannot be told."""
    sk = pyslang.ast.SymbolKind
    if port.kind == sk.InterfacePort:
        return {str(port.name)}
    if port.kind == sk.MultiPort:
        parts = [_port_names(p) for p in port.ports]
        return None if None in parts else set().union(*(p for p in parts if p is not None))
    inner = port.internalSymbol
    return None if inner is None else {str(inner.name)}


def _named(node: Any) -> list[Any]:
    """Every symbol that the expression `node` reads or writes by name."""
    found: list[Any] = []

    def look(n: Any) -> None:
        if getattr(n, "kind", None) == pyslang.ast.ExpressionKind.NamedValue:
            found.append(n.symbol)

    node.visit(look)
    return found


def _constant(node: Any, loops: set[str]) -> bool:
    """Whether the expression `node` reads only parameters, enum values and the loop variables `loops`."""
    sk, ek = pyslang.ast.SymbolKind, pyslang.ast.ExpressionKind
    bad: list[Any] = []

    def look(n: Any) -> None:
        kind = getattr(n, "kind", None)
        signal = kind == ek.NamedValue and n.symbol.kind not in (sk.Parameter, sk.EnumValue)
        outer = kind in (ek.HierarchicalValue, ek.ArbitrarySymbol) or (kind == ek.Call and not n.isSystemCall)
        if outer or (signal and n.symbol.name not in loops):
            bad.append(n)

    node.visit(look)
    return not bad


def _fixed_target(node: Any, loops: set[str]) -> bool:
    """Whether the left side `node` writes a place that no signal chooses."""
    ek = pyslang.ast.ExpressionKind
    if node.kind == ek.NamedValue:
        return True
    if node.kind == ek.ElementSelect:
        return _constant(node.selector, loops) and _fixed_target(node.value, loops)
    if node.kind == ek.RangeSelect:
        return all(_constant(x, loops) for x in (node.left, node.right)) and _fixed_target(node.value, loops)
    if node.kind == ek.MemberAccess:
        return _fixed_target(node.value, loops)
    return node.kind == ek.Concatenation and all(_fixed_target(x, loops) for x in node.operands)


def _constant_assigns(stmt: Any, loops: set[str]) -> bool:
    """Whether `stmt` holds nothing but assignments of constants."""
    kind = pyslang.ast.StatementKind
    if stmt.kind == kind.Block:
        return _constant_assigns(stmt.body, loops)
    if stmt.kind == kind.List:
        return all(_constant_assigns(x, loops) for x in stmt.list)
    if stmt.kind == kind.ForLoop:
        return _constant_assigns(stmt.body, loops | {str(v.name) for v in stmt.loopVars})
    if stmt.kind in (kind.Empty, kind.VariableDeclaration):
        return True
    if stmt.kind != kind.ExpressionStatement or stmt.expr.kind != pyslang.ast.ExpressionKind.Assignment:
        return False
    return _constant(stmt.expr.right, loops) and _fixed_target(stmt.expr.left, loops)


def _register_events(blk: Any) -> list[Any] | None:
    """The expressions through which a procedural block is not a register: None for no register at all.

    A block with one edge event is a register and ends the walk (no expression). A block with several is one only
    when it starts `if (<event signals>) <constant assignments> else ...`; its event signals go on through it.
    """
    pk, kind = pyslang.ast.ProceduralBlockKind, pyslang.ast.StatementKind
    if blk.procedureKind in (pk.AlwaysComb, pk.AlwaysLatch):
        return None
    events: list[Any] = []
    blk.visit(lambda n: events.append(n) if str(getattr(n, "kind", "")).endswith("SignalEvent") else None)
    if not events or any(str(getattr(e, "edge", "")) == "EdgeKind.None_" for e in events):
        return None
    if len(events) == 1:
        return []
    stmt = blk.body.stmt if blk.body.kind == kind.Timed else None
    signals = {str(s.name) for e in events for s in _named(e.expr)}
    resets = 0
    while stmt is not None:
        if stmt.kind == kind.Block or (stmt.kind == kind.List and len(stmt.list) == 1):
            stmt = stmt.body if stmt.kind == kind.Block else stmt.list[0]
            continue
        if stmt.kind != kind.Conditional or len(stmt.conditions) != 1 or stmt.conditions[0].pattern is not None:
            break
        if not _constant(stmt.conditions[0].expr, signals):
            break
        if stmt.ifFalse is None or not _constant_assigns(stmt.ifTrue, set()):
            return None
        stmt, resets = stmt.ifFalse, resets + 1
    return [e.expr for e in events] if resets else None


def _children(scope: Any) -> Iterator[Any]:
    """The instances that `scope` holds itself, also in generate blocks and arrays."""
    sk = pyslang.ast.SymbolKind
    for m in scope:
        if m.kind == sk.Instance:
            yield m
        elif m.kind in (sk.InstanceArray, sk.GenerateBlock, sk.GenerateBlockArray) and not getattr(
            m, "isUninstantiated", False
        ):
            yield from _children(m)


def _plain_interface(inst: Any, members: Iterable[str]) -> bool:
    """Whether `inst` is one interface instance that drives nothing, and each of `members` is a net or variable of it.

    An interface with ports, or with anything but declarations and modports, is not: a loop could go through it.
    """
    sk = pyslang.ast.SymbolKind
    if inst is None or inst.kind != sk.Instance or list(inst.body.portList):
        return False
    body = inst.body
    if body.definition.definitionKind != pyslang.ast.DefinitionKind.Interface:
        return False
    declarations = (
        sk.Variable,
        sk.Net,
        sk.Parameter,
        sk.TypeParameter,
        sk.Modport,
        sk.TypeAlias,
        sk.ForwardingTypedef,
        sk.TransparentMember,
        sk.EnumValue,
        sk.ExplicitImport,
        sk.WildcardImport,
    )
    if any(m.kind not in declarations or (m.kind == sk.Net and m.initializer is not None) for m in body):
        return False
    return all(getattr(body.find(m), "kind", None) in (sk.Variable, sk.Net) for m in members)


class _ClosureOps(_DesignHost):
    """`combinational_closure`, and which names of a value it can follow."""

    def unfollowable_heads(
        self, module: str, names: Iterable[str], paths: Mapping[str, frozenset[str] | None] | None = None
    ) -> list[str]:
        """The names of `names` that the loop walk cannot follow in `module`, sorted.

        A name is followable when, in EVERY elaborated body of `module`, it resolves to a net,
        a variable or a parameter: the walk reads those by name. It is also followable when `paths`
        (of `value_member_paths`) shows only `<name>.<member>`, and in every body the name is an
        interface port with a modport, or an interface instance, neither in an array, of an interface
        for which `_plain_interface` holds. Anything else (a child instance, a generate block, a
        subroutine, a package, or a name that does not resolve) leads to logic that the walk does not
        enter, so a loop through it would go unseen.
        """
        sk = pyslang.ast.SymbolKind
        kinds = {sk.Net, sk.Variable, sk.Parameter}
        bodies = list(self._canonical_bodies(module).values())
        instances: list[Any] = []
        self._visit_instances(lambda s: instances.append(s) if s.body.definition.name == module else None)

        def behind(inst: Any, name: str) -> Any:
            """The interface instance on the modport port `name` of `inst`, else None."""
            port = next((p for p in inst.body.portList if p.name == name), None)
            if port is None or port.kind != sk.InterfacePort or port.isGeneric or not port.modport:
                return None
            if port.declaredRange:
                return None
            conn = next((c for c in inst.portConnections if c.port.name == name), None)
            return None if conn is None or conn.ifaceConn is None else conn.ifaceConn[0]

        def followable(name: str) -> bool:
            found = [b.find(name) for b in bodies]
            if all(getattr(s, "kind", None) in kinds for s in found):
                return True
            members = None if paths is None else paths.get(name)
            if members is None:
                return False
            if all(getattr(s, "kind", None) == sk.InterfacePort for s in found):
                return bool(instances) and all(_plain_interface(behind(i, name), members) for i in instances)
            return all(_plain_interface(s, members) for s in found)

        return sorted(n for n in set(names) if not followable(n))

    def combinational_closure(self, module: str, net: str) -> frozenset[str]:
        """Every module-level name that `net` drives through combinational logic in `module`.

        Fails closed: what the walk cannot classify, it follows. Every driver of a net is followed
        (an `assign`, a combinational block, a gate primitive), and of each driver the WHOLE
        symbol is read, so a condition, a case selector, a loop bound and an index on the left
        side count as reads, and so does a name that the driver itself writes. A net declared
        with an initialiser (`wire t = n;`) also reads the initialiser. A driver that is a child
        instance is not entered: the net counts as driven by every name that the instance's
        non-output pins (input, inout, ref) read. This assumes that every output depends on every
        non-output pin, so it over-refuses on purpose. A member cannot be followed through an
        interface connection, so an instance that has one counts as reading every module-level name
        (an over-refusal). Only a driver that is an edge-clocked procedural block (a
        register) ends the walk, and an input port is skipped.

        Each interface instance, interface port and generate block of the module is one node,
        named by its head (`i0`, `p`, `g`). A read of anything below the head is a read of the node,
        and the drivers of every net and variable below it drive the node. A driver in the module
        is followed as any driver; one inside a child instance or inside the interface makes the
        node driven by every name, as does an interface that has ports; one outside the module is
        not followed. The result is the union over every elaborated body of `module`.

        A name declared below a node (a signal local to a generate block, a `for` block too) is
        that node, also without a path. A driver that calls a function or a task of the design
        reads every name: the subroutine is not entered (a system call is no such call). So does a
        driver that lies in a child. A hierarchical read in the module whose
        target is in no node (`u0.x`, `top.w`) reads every name.

        Blocks that share a name are one node, and a block that is not built is in none. A read in
        the module of a signal declared outside it (a package or `$unit` variable, a static property
        of a class) reads every name.

        A child is not searched route by route: it reads every name when its definition, or one below
        it, holds a hierarchical or scoped name, a call that is not a system call, a class or virtual
        interface type, an `alias`, a `force`, `release`, `assign` or `deassign` statement, or a name
        that a package or `$unit` gives to a signal or a subroutine, or when it is declared inside
        another definition. When the module, or an instance
        below it, holds what no driver shows (`alias`, `force`, `release`, procedural `assign` and
        `deassign`, a class handle, a virtual interface), every net drives every name.
        """
        result: set[str] = set()
        for body in self._walk_bodies(module).values():
            if body.body.find(net) is None:
                raise AdapterError(f"module {module!r} has no member {net!r}")
            result |= body.closure([net])
        return frozenset(result)

    def _walk_bodies(self, module: str) -> dict[str, _Body]:
        """The walk data of every distinct body of `module`, by the path of that body."""
        if module not in self._walks:
            self._walks[module] = self._walk_data(module)
        return self._walks[module]

    def _walk_data(self, module: str) -> dict[str, _Body]:
        sk, ek = pyslang.ast.SymbolKind, pyslang.ast.ExpressionKind
        ad = pyslang.ast.ArgumentDirection
        an = self._analyze()
        signals_kinds = (sk.Net, sk.Variable, sk.ClassProperty)

        def outside(sym: Any, roots: set[str]) -> bool:
            """Whether `sym` is a signal that is declared outside the instances `roots`."""
            if sym.kind not in signals_kinds:
                return False
            path = str(sym.hierarchicalPath)
            return "::" in path or not _below(path, roots)

        given: set[str] = set()  # what a package or `$unit` gives to a signal or a subroutine
        types: set[str] = set()  # and to a class or a type with a virtual interface
        for scope in [*self._comp.getPackages(), *self._comp.getCompilationUnits()]:
            if scope.name == "std":
                continue
            for m in scope:
                if m.kind in (sk.Net, sk.Variable, sk.Subroutine, sk.LetDecl):
                    given.add(m.name)
                elif m.kind in (sk.ClassType, sk.GenericClassDef) or (
                    m.kind == sk.TypeAlias and _hides(m.targetType.type)
                ):
                    types.add(m.name)
        scans: dict[tuple[int, int], tuple[bool, bool]] = {}  # per definition
        trees: dict[str, tuple[bool, bool]] = {}  # per elaborated body, with all below it

        def subtree(inst: Any) -> tuple[bool, bool]:
            """`_scan_definition` of the instance and of every instance below it, or-ed."""
            body = inst.canonicalBody or inst.body
            key = str(body.hierarchicalPath)
            if key not in trees:
                loc = body.definition.location
                at = (loc.buffer.id, loc.offset)
                if at not in scans:
                    scans[at] = _scan_definition(body.definition.syntax, given, types, _member_names(inst))
                unfollowed, opaque = scans[at]
                for child in children(inst.body):
                    below = (True, False) if child is None else subtree(child)
                    unfollowed, opaque = unfollowed or below[0], opaque or below[1]
                trees[key] = unfollowed, opaque
            return trees[key]

        def children(scope: Any) -> Iterator[Any]:
            """The instances below `scope` that it holds itself; None for a checker."""
            for m in scope:
                if m.kind == sk.Instance:
                    yield m
                elif m.kind == sk.CheckerInstance:
                    yield None
                elif m.kind in (sk.InstanceArray, sk.GenerateBlock, sk.GenerateBlockArray) and not getattr(
                    m, "isUninstantiated", False
                ):
                    yield from children(m)

        inner = self._inner  # per body, the ports that are driven inside

        def coerced_ports(inst: Any) -> frozenset[str]:
            """The input ports of `inst` that have a driver inside it, or for which that cannot be told (PL10)."""
            body = inst.canonicalBody or inst.body
            key = str(body.hierarchicalPath)
            if key not in inner:
                # a child of `inst` that drives its own input leaves no driver on the signal of `inst`
                below: set[str] = set()
                for child in _children(body):
                    found = coerced_ports(child)
                    for c in child.portConnections:
                        if c.port.kind != sk.InterfacePort and c.expression is not None and c.port.name in found:
                            below.update(str(x.name) for x in _named(c.expression))
                blind = _black_box(body)

                def driven(name: str, body: Any = body, below: set[str] = below) -> bool:
                    sym = body.find(name)
                    if sym is None or name in below:
                        return True
                    try:
                        return any(not d.isInputPort for d in an.getDrivers(sym))
                    except TypeError:
                        return True

                out: set[str] = set()
                for port in (leaf for p in body.portList for leaf in _leaf_ports(p)):
                    if port.kind != sk.InterfacePort and port.direction == ad.In:
                        names_of = _port_names(port)
                        if blind or names_of is None or any(driven(n) for n in names_of):
                            out.add(str(port.name))
                inner[key] = frozenset(out)
            return inner[key]

        def shared(child: Any, sym: Any) -> bool:
            """Whether `sym`, which `child` drives, has or may have another driver."""
            # an initialiser is no driver of the analysis
            if sym is None or getattr(sym, "initializer", None) is not None:
                return True
            try:
                drivers = an.getDrivers(sym)
            except TypeError:
                return True
            path = str(child.hierarchicalPath)
            mine: list[tuple[int, int]] = []
            others: list[tuple[int, int]] = []
            for d in drivers:
                cs = d.containingSymbol
                at = str(cs.hierarchicalPath) if cs.kind == sk.Instance else _instance_of(cs)
                (mine if _below(at, {path}) else others).append(d.bounds)
            return not mine or any(a <= d and c <= b for a, b in mine for c, d in others)

        everywhere = {str(s.hierarchicalPath): s for s in self._instances()}
        upward: dict[str, set[str]] = {}

        def driven_above(path: str) -> set[str]:
            """The signals behind the output ports of the instance `path` that are driven from above (PL12)."""
            if path not in upward:
                upward[path] = set()
                inst, top = everywhere[path], _instance_of(everywhere[path])
                if top in everywhere:  # a port of the top is not driven (PL4)
                    body = everywhere[top].canonicalBody or everywhere[top].body
                    key = str(body.hierarchicalPath)
                    twin = next((c for c in _children(body) if str(c.hierarchicalPath) == key + path[len(top) :]), None)
                    blind = twin is None or _black_box(body)
                    hidden = {
                        str(x.name)
                        for c in _children(body)
                        for conn in c.portConnections
                        if conn.port.kind != sk.InterfacePort
                        and conn.expression is not None
                        and conn.port.name in coerced_ports(c)
                        for x in _named(conn.expression)
                    }
                    higher = driven_above(top)
                    for conn in (twin or inst).portConnections:
                        if conn.port.kind == sk.InterfacePort or not _is_output(conn.port):
                            continue
                        written = None if conn.expression is None else _written(conn.expression)
                        if (
                            blind
                            or (conn.expression is not None and written is None)
                            or any(x.name in hidden or x.name in higher or shared(twin, x) for x in written or ())
                        ):
                            upward[path] |= _port_names(conn.port) or {str(x) for x in inst.body.portList}
            return upward[path]

        def is_interface(sym: Any) -> bool:
            if sym.kind == sk.InstanceArray:
                return any(is_interface(x) for x in sym)
            if sym.kind != sk.Instance:
                return False
            return bool(sym.body.definition.definitionKind == pyslang.ast.DefinitionKind.Interface)

        instances: list[Any] = []
        self._visit_instances(lambda s: instances.append(s) if s.body.definition.name == module else None)
        opaque = any(subtree(s)[1] for s in instances)

        walks: dict[str, _Body] = {}
        for key, body in self._canonical_bodies(module).items():
            same = [s for s in instances if str((s.canonicalBody or s.body).hierarchicalPath) == key]
            inside = {key, *(str(s.hierarchicalPath) for s in same)}
            nodes: dict[str, list[Any]] = {}
            for m in body:
                if m.kind in (sk.GenerateBlock, sk.GenerateBlockArray):
                    if not getattr(m, "isUninstantiated", False):
                        nodes.setdefault(m.name or m.externalName, []).append(m)
                elif m.kind == sk.InterfacePort or is_interface(m):
                    nodes[m.name] = [m]
            names = {str(m.name) for m in body if m.name and body.find(str(m.name)) is not None} | set(nodes)

            def reads(
                node: Any, nodes: dict[str, Any] = nodes, names: set[str] = names, inside: set[str] = inside
            ) -> set[str]:
                out: set[str] = set()

                def node_of(path: str) -> tuple[str, bool]:
                    """The first name of `path` below the module, and whether `path` goes on below it."""
                    for root in inside:
                        if path.startswith(f"{root}."):
                            rest = path[len(root) + 1 :]
                            head = rest.split(".")[0].split("[")[0]
                            return head, rest != head
                    return "", False

                def go(n: Any) -> None:
                    kind, sym = getattr(n, "kind", None), getattr(n, "symbol", None)
                    if kind == ek.NamedValue and sym is not None and getattr(sym, "name", ""):
                        head, deeper = node_of(str(sym.hierarchicalPath))
                        out.add(head if deeper and head in nodes else str(sym.name))
                        if outside(sym, inside):
                            out.update(names)
                    elif kind in (ek.HierarchicalValue, ek.ArbitrarySymbol):
                        head = "" if n.syntax is None else _first_token(n.syntax).valueText
                        if head not in nodes:
                            head = node_of(str(n.symbol.hierarchicalPath))[0]
                        out.update([head] if head in nodes else names)
                    elif kind == ek.Call and not n.isSystemCall:
                        out.update(names)

                node.visit(go)
                return out

            hidden: set[str] = set()

            above = set().union(*(driven_above(str(s.hierarchicalPath)) for s in same))

            def fed(
                child: Any,
                conn: Any,
                above: set[str] = above,
                hidden: set[str] = hidden,
                black: bool = _black_box(body),
            ) -> bool:
                """Whether the net on the output pin `conn` of `child` has, or may have, another driver (PL12).

                A read of the port inside the child changes nothing without one: the net is then the port.
                """
                written = None if conn.expression is None else _written(conn.expression)
                if black or written is None:
                    return True
                return any(sym.name in above or sym.name in hidden or shared(child, sym) for sym in written)

            def through(child: Any, names: set[str] = names, reads: Any = reads) -> set[str]:
                """What the outputs of the child read: its non-output pins and, by modport, its input members."""
                pins = _modport_pins(child)
                if pins is None:
                    return names
                out: set[str] = set()
                # Connections arrive flattened, so a multiport pin is covered.
                for conn in child.portConnections:
                    if conn.port.kind == sk.InterfacePort or conn.expression is None:
                        continue
                    if conn.port.direction != ad.Out or fed(child, conn):
                        out |= reads(conn.expression)
                for conn, wanted, drives in pins:
                    iface = conn.ifaceConn[0].body
                    if wanted or any(shared(child, iface.find(name)) for name in drives):
                        out |= reads(conn.expression)
                return out

            def by_modport(path: str, sym: Any, key: str = key, inside: set[str] = inside, body: Any = body) -> bool:
                """Whether the driver of `sym` in the instance `path` is an output member of a child."""
                for child in _children(body):
                    rel = str(child.hierarchicalPath)[len(key) :]
                    if any(path == root + rel for root in inside):
                        pins = _modport_pins(child)
                        return pins is not None and not subtree(child)[0] and any(sym.name in p[2] for p in pins)
                return False

            def driven(d: Any, names: set[str] = names, inside: set[str] = inside, reads: Any = reads) -> set[str]:
                """What a driver reads; every name for one that lies in a child or in a subroutine."""
                cs = d.containingSymbol
                at = _instance_of(cs)
                if cs.kind == sk.Subroutine or (at not in inside and _below(at, inside)):
                    return names
                if cs.kind == sk.Instance:
                    if subtree(cs)[0]:
                        return names
                    return names if is_interface(cs) else through(cs)
                if cs.kind == sk.ProceduralBlock and (events := _register_events(cs)) is not None:
                    return set().union(*(reads(e) for e in events))
                return set(reads(cs))

            inward = [  # the pins of the input ports that are driven inside their child
                (child, conn)
                for child in _children(body)
                for conn in child.portConnections
                if conn.port.kind != sk.InterfacePort
                and conn.expression is not None
                and conn.port.name in coerced_ports(child)
            ]
            hidden.clear()  # the nets that such a pin drives, which no driver shows
            for _, conn in inward:
                hidden.update(reads(conn.expression))
            coerced: dict[str, set[str]] = {}  # per name, what a child drives it from through an input pin
            for child, conn in inward:
                behind = names if is_interface(child) or subtree(child)[0] else through(child)
                for pin_net in reads(conn.expression):
                    coerced.setdefault(pin_net, set()).update(behind)

            def signals(scope: Any) -> Iterator[Any]:
                """Every net and variable below `scope`; None for an interface that has ports."""
                if scope.kind == sk.Instance:
                    if not is_interface(scope):
                        return
                    if list(scope.portConnections):
                        yield None
                    scope = scope.body
                for m in scope:
                    if m.kind in (sk.Net, sk.Variable):
                        yield m
                    elif m.kind in (
                        sk.Instance,
                        sk.InstanceArray,
                        sk.GenerateBlock,
                        sk.GenerateBlockArray,
                    ) and not getattr(m, "isUninstantiated", False):
                        yield from signals(m)

            def connected(port: str, same: list[Any] = same) -> Iterator[Any]:
                """The interface instances on the port `port`; None when that cannot be told."""
                for inst in same:
                    conn = next((c for c in inst.portConnections if c.port.name == port), None)
                    found = None if conn is None or conn.ifaceConn is None else conn.ifaceConn[0]
                    yield found if found is not None and is_interface(found) else None
                if not same:
                    yield None

            def node_sources(
                head: str,
                members: list[Any],
                body: Any = body,
                through: Any = through,
                by_modport: Any = by_modport,
                names: set[str] = names,
                inside: set[str] = inside,
                driven: Any = driven,
                reads: Any = reads,
            ) -> set[str]:
                port = members[0].kind == sk.InterfacePort
                out: set[str] = set()
                # a child with a modport pin on this node drives it as the modport says (PL9)
                for child in _children(body):
                    if is_interface(child):
                        continue
                    for conn in child.portConnections:
                        if conn.port.kind != sk.InterfacePort:
                            continue
                        if conn.expression is not None and head not in reads(conn.expression):
                            continue
                        pins = _modport_pins(child)
                        if pins is None or subtree(child)[0]:
                            return names
                        if any(c.port.name == conn.port.name and drives for c, _, drives in pins):
                            out |= through(child)
                for scope in connected(head) if port else members:
                    if scope is None:
                        return names
                    logic = {str(scope.hierarchicalPath)} if port or is_interface(scope) else set()
                    for sym in signals(scope):
                        if sym is None:
                            return names
                        try:
                            drivers = an.getDrivers(sym)
                        except TypeError:
                            return names
                        for d in drivers:
                            path = _instance_of(d.containingSymbol)
                            if path in inside:
                                out |= driven(d)
                            elif _below(path, inside | logic):
                                if not by_modport(path, sym):
                                    return names
                            elif not port:  # written from outside (IM7); a port's writers are walked in loops.py
                                return names
                        if getattr(sym, "initializer", None) is not None:
                            out |= reads(sym.initializer)
                return out

            def sources(
                name: str,
                body: Any = body,
                nodes: dict[str, Any] = nodes,
                names: set[str] = names,
                node_sources: Any = node_sources,
                driven: Any = driven,
                reads: Any = reads,
                coerced: dict[str, set[str]] = coerced,
            ) -> set[str]:
                if name in nodes:
                    return {x for x in node_sources(name, nodes[name]) | coerced.get(name, set()) if x in names}
                sym = body.find(name)
                if sym is None:
                    return set()
                try:
                    drivers = an.getDrivers(sym)
                except TypeError:
                    return set()
                out: set[str] = set(coerced.get(name, ()))
                for d in drivers:
                    if not d.isInputPort:
                        out |= driven(d)
                if getattr(sym, "initializer", None) is not None:
                    out |= reads(sym.initializer)
                return {x for x in out if x in names}

            fanout: dict[str, set[str]] | None = None
            if not opaque:
                fanout = {}
                for name in names:
                    for src in sources(name):
                        fanout.setdefault(src, set()).add(name)
            walks[key] = _Body(body, names, fanout, reads, [], fed)
        return walks
