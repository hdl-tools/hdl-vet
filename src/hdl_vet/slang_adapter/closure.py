"""The walk over the combinational logic of a module: what a net drives."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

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


def _scan_definition(syntax: Any, signals: set[str], types: set[str]) -> tuple[bool, bool]:
    """Whether a definition cannot be followed as a child, and whether it cannot be followed at all.

    `signals` and `types` are the names that packages and `$unit` give (signals and subroutines; classes and types
    with a virtual interface): an import makes them reachable without a scope. The second answer is for what no
    driver shows: an alias, a force, a procedural assign, a class handle, a virtual interface.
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
        elif n.kind == kind.ScopedName or (n.kind == kind.InvocationExpression and n.left.kind != kind.SystemName):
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


class _ClosureOps(_DesignHost):
    """`combinational_closure`."""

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
        sk, ek, pk = pyslang.ast.SymbolKind, pyslang.ast.ExpressionKind, pyslang.ast.ProceduralBlockKind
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
                    scans[at] = _scan_definition(body.definition.syntax, given, types)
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

        def is_interface(sym: Any) -> bool:
            if sym.kind == sk.InstanceArray:
                return any(is_interface(x) for x in sym)
            if sym.kind != sk.Instance:
                return False
            return bool(sym.body.definition.definitionKind == pyslang.ast.DefinitionKind.Interface)

        def clocked(blk: Any) -> bool:
            if blk.procedureKind in (pk.AlwaysComb, pk.AlwaysLatch):
                return False
            events: list[Any] = []
            blk.visit(lambda n: events.append(n) if str(getattr(n, "kind", "")).endswith("SignalEvent") else None)
            return bool(events) and all(str(getattr(e, "edge", "")) != "EdgeKind.None_" for e in events)

        instances: list[Any] = []
        self._visit_instances(lambda s: instances.append(s) if s.body.definition.name == module else None)
        opaque = any(subtree(s)[1] for s in instances)

        result: set[str] = set()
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

            def driven(d: Any, names: set[str] = names, inside: set[str] = inside, reads: Any = reads) -> set[str]:
                """What a driver reads; every name for one that lies in a child or in a subroutine."""
                cs = d.containingSymbol
                at = _instance_of(cs)
                if cs.kind == sk.Subroutine or (at not in inside and _below(at, inside)):
                    return names
                if cs.kind == sk.Instance:
                    if subtree(cs)[0]:
                        return names
                    # Connections arrive flattened, so a multiport pin is covered. An interface
                    # connection has no expression to read: fail closed, it reads every name.
                    if is_interface(cs) or any(c.port.kind == sk.InterfacePort for c in cs.portConnections):
                        return names
                    out: set[str] = set()
                    for conn in cs.portConnections:
                        if conn.port.direction != ad.Out and conn.expression is not None:
                            out |= reads(conn.expression)
                    return out
                if cs.kind == sk.ProceduralBlock and clocked(cs):
                    return set()
                return set(reads(cs))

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
                names: set[str] = names,
                inside: set[str] = inside,
                driven: Any = driven,
                reads: Any = reads,
            ) -> set[str]:
                port = members[0].kind == sk.InterfacePort
                out: set[str] = set()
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
            ) -> set[str]:
                if name in nodes:
                    return {x for x in node_sources(name, nodes[name]) if x in names}
                sym = body.find(name)
                if sym is None:
                    return set()
                try:
                    drivers = an.getDrivers(sym)
                except TypeError:
                    return set()
                out: set[str] = set()
                for d in drivers:
                    if not d.isInputPort:
                        out |= driven(d)
                if getattr(sym, "initializer", None) is not None:
                    out |= reads(sym.initializer)
                return {x for x in out if x in names}

            if body.find(net) is None:
                raise AdapterError(f"module {module!r} has no member {net!r}")
            if opaque:
                result |= names
                continue
            fanout: dict[str, set[str]] = {}
            for name in names:
                for src in sources(name):
                    fanout.setdefault(src, set()).add(name)
            seen: set[str] = set()
            stack = [net]
            while stack:
                for nxt in fanout.get(stack.pop(), ()):
                    if nxt not in seen:
                        seen.add(nxt)
                        stack.append(nxt)
            result |= seen
        return frozenset(result)
