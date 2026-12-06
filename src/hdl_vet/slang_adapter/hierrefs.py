"""Hierarchical references and the sites of instances in a `Design`."""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from typing import Any

import pyslang

from hdl_vet.slang_adapter.facts import InstanceFacts, _generated, instance_facts
from hdl_vet.slang_adapter.host import _DesignHost
from hdl_vet.slang_adapter.model import _DIRECTIVES
from hdl_vet.slang_adapter.pkgchain import package_gives
from hdl_vet.slang_adapter.records import AdapterError, BindRef, Driver, DriverDetail, HierRef, InstanceSite
from hdl_vet.slang_adapter.text import _first_token

_HEAD_RE = re.compile(r"\s*([A-Za-z_][A-Za-z0-9_$]*)")


_SK = pyslang.syntax.SyntaxKind
_Region = tuple[Any, int, int, str, bool]  # buffer, start, end, the directive that opens it, has an else branch


def _kind(node: Any) -> str:
    return str(node.kind).rsplit(".", 1)[-1]


def _paths(text: str, as_type: bool = False) -> list[tuple[list[str], list[str], bool]]:
    """The names of the expression `text` (or of the type `text`), each as its parts split at `::` and `.`.

    A path is a triple: the plain names, the same parts with their selects (`u[0]`), and whether the path is
    called (it is the direct child of an invocation: `sq.size()`, not an argument `a.b` in `f(a.b)`).

    A part of a path is a plain name; `a::b` and `a.b.c` are one path each. Read from the syntax tree.
    """
    if not text.strip():
        return []
    if as_type:
        wrapped = f"module _p;\n{text} _v;\nendmodule\n"
    else:
        wrapped = f"module _p;\nassign _x = _e ? {text} : _k;\nendmodule\n"
    try:
        tree = pyslang.syntax.SyntaxTree.fromText(wrapped)
    except RuntimeError as e:  # the parser gives up on the nesting
        raise AdapterError("the text is nested deeper than 200 levels") from e
    members = list(getattr(tree.root, "members", []))
    names = (_SK.IdentifierName, _SK.IdentifierSelectName)
    out: list[tuple[list[str], list[str], bool]] = []

    def flat(n: Any, selects: bool) -> list[str]:
        if n.kind == _SK.ScopedName:
            return [*flat(n.left, selects), str(n.separator.rawText), *flat(n.right, selects)]
        if n.kind not in names:
            return []
        return [str(n).strip() if selects else str(n.identifier.valueText)]

    def visit(n: Any) -> None:
        kind = getattr(n, "kind", None)
        parent = getattr(n, "parent", None)
        if kind not in (*names, _SK.ScopedName) or getattr(parent, "kind", None) == _SK.ScopedName:
            return
        parts = flat(n, False)
        if parts and all(parts):  # a missing name (a text that does not parse) is left to the sign-off
            out.append((parts, flat(n, True), getattr(parent, "kind", None) == _SK.InvocationExpression))

    try:
        # Only the sub-tree of the user's text is walked, so no spelling of a name is taken for the wrapper's own.
        if as_type:
            sub = members[0].type if len(members) == 1 else None
        else:
            sub = members[0].assignments[0].right.left if len(members) == 1 else None
        if sub is None:
            return []
        sub.visit(visit)
    except (RuntimeError, AttributeError, IndexError):  # a text that does not parse: the sign-off reports it
        return []
    return out


_SCOPES = ("Instance", "InstanceArray", "InstanceBody", "GenerateBlock", "GenerateBlockArray")
_STRUCTS = ("PackedStructType", "UnpackedStructType", "PackedUnionType", "UnpackedUnionType", "TaggedUnionType")


def _is_scope(sym: Any) -> bool:
    return sym is not None and str(sym.kind).rsplit(".", 1)[-1] in _SCOPES


def _is_struct(scope: Any) -> bool:
    return scope is not None and str(getattr(scope, "kind", "")).rsplit(".", 1)[-1] in _STRUCTS


def _same(a: Any, b: Any) -> bool:
    """True when `a` and `b` are one symbol (the compiler hands out a new wrapper for each lookup)."""
    return a is not None and b is not None and (a.kind, a.name, a.location) == (b.kind, b.name, b.location)


def _has_builtin_methods(ty: Any) -> bool:
    """True when the canonical type `ty` is an unpacked array (of any kind), a string or an enum."""
    return bool(ty.isUnpackedArray or ty.isString or ty.isEnum)


def _lookup(scope: Any, name: str) -> Any:
    try:
        return scope.lookupName(name)
    except RuntimeError:
        return None


def _guard_name(trivia: list[Any], i: int) -> str | None:
    """The macro that the first directive after `trivia[i]` defines, or None."""
    for t in trivia[i + 1 :]:
        if t.kind == pyslang.parsing.TriviaKind.Directive:
            node = t.syntax()
            return str(node.name.valueText) if node is not None and _kind(node) == "DefineDirective" else None
    return None


class _HierRefOps(_DesignHost):
    """`drivers_in`, `drivers_of`, `hierarchical_refs` and `instance_sites`."""

    def _canonical_bodies(self, module: str) -> dict[str, Any]:
        """The canonical body of every distinct parameterisation of `module`, by hierarchical path."""
        bodies: dict[str, Any] = {}

        def one(sym: Any) -> None:
            if sym.body.definition.name == module:
                body = sym.canonicalBody or sym.body
                bodies.setdefault(str(body.hierarchicalPath), body)

        self._visit_instances(one)
        if not bodies:
            raise AdapterError(f"module {module!r} is not elaborated under the top")
        return bodies

    def drivers_in(self, module: str, name: str, hints: Sequence[str] = ()) -> list[Driver]:
        """Drivers of module-level `name` over every elaborated instance of `module`.

        slang analyses one canonical body per distinct parameterisation, so every
        instance is visited and each canonical body is looked at once. A declaration
        initialiser counts as a driver. The implicit driver an inout port has from
        its own port connection is not reported.
        """
        out: list[Driver] = []
        self._analyze()  # the canonical bodies are known only after the analysis
        for body in self._canonical_bodies(module).values():
            sym = body.find(name)
            if sym is None:
                raise AdapterError(f"module {module!r} has no member {name!r}")
            try:
                drivers = self._analyze().getDrivers(sym)
            except TypeError as e:
                raise AdapterError(f"{module}.{name}: not a net or variable, so it has no drivers") from e
            for d in drivers:
                if d.isInputPort or d.containingSymbol.kind != pyslang.ast.SymbolKind.InstanceBody:
                    via = d.containingSymbol if d.containingSymbol.kind == pyslang.ast.SymbolKind.Instance else None
                    out.append(Driver(bool(d.isInputPort), None if via is None else str(via.name)))
            if getattr(sym, "initializer", None) is not None:
                out.append(Driver(False))
        return out

    def _bodies_by_module(self) -> dict[str, list[Any]]:
        """The canonical bodies of the elaborated design, each once, by module name (one walk of the instances)."""
        self._analyze()  # the canonical bodies are known only after the analysis
        bodies: dict[str, list[Any]] = {}
        for sym in self._instances():
            body = sym.canonicalBody or sym.body
            seen = bodies.setdefault(body.definition.name, [])
            if not any(b is body for b in seen):
                seen.append(body)
        return bodies

    def instance_facts(self) -> dict[str, InstanceFacts]:
        """Each instance under the top by path, with the signals that it leaves undriven (see `facts.py`)."""
        if self._facts is None:
            self._facts = instance_facts(self._comp, self._analyze())
        return self._facts

    def generated_declared(self) -> frozenset[tuple[str, str]]:
        """Every `(module, scoped name)` of a net or variable that an elaborated generate block declares."""
        return frozenset(
            (module, scoped)
            for module, module_bodies in self._bodies_by_module().items()
            for body in module_bodies
            for scoped, _ in _generated(body)
        )

    def generated_reads(self, names: Iterable[tuple[str, str]]) -> frozenset[tuple[str, str]]:
        """The `(module, scoped name)` of `names` that some expression of the design names.

        Meant for signals that have no driver: every expression that names one is then a read. A
        reference by hierarchical path counts, from any module. Each symbol is told apart by its
        own hierarchical path, so two blocks with a signal of one name are two signals.
        """
        wanted = set(names)
        bare = {scoped.rsplit(".", 1)[-1] for _, scoped in wanted}
        keys: dict[str, tuple[str, str]] = {}
        canonical: dict[str, Any] = {}
        for inst in self._instances():
            module = str(inst.body.definition.name)
            body = inst.canonicalBody or inst.body
            canonical.setdefault(str(body.hierarchicalPath), body)
            for b in {id(x): x for x in (inst.body, body)}.values():
                for scoped, sym in _generated(b):
                    if (module, scoped) in wanted:
                        keys[str(sym.hierarchicalPath)] = (module, scoped)
        hit: set[tuple[str, str]] = set()

        def visit(node: Any) -> Any:
            if isinstance(node, pyslang.ast.GenerateBlockSymbol) and node.isUninstantiated:
                return pyslang.ast.VisitAction.Skip  # a block that is not elaborated reads nothing
            if isinstance(node, pyslang.ast.ValueExpressionBase) and node.symbol.name in bare:
                found = keys.get(str(node.symbol.hierarchicalPath))
                if found is not None:
                    hit.add(found)
            return None

        for body in canonical.values():
            body.visit(visit)
        return frozenset(hit)

    def elaborated_modules(self) -> frozenset[str]:
        """The names of the modules with at least one instance under the top (one walk, for the whole design)."""
        return frozenset(sym.body.definition.name for sym in self._instances())

    def unfollowable_heads(self, module: str, names: Iterable[str]) -> list[str]:
        """The names of `names` that the loop walk cannot follow in `module`, sorted.

        A name is followable only when, in EVERY elaborated body of `module`, it resolves to a net,
        a variable or a parameter: the walk reads those by name. Anything else (a child instance,
        a generate block, a subroutine, a package, or a name that does not resolve) leads to
        logic that the walk does not enter, so a loop through it would go unseen.
        """
        kinds = {pyslang.ast.SymbolKind.Net, pyslang.ast.SymbolKind.Variable, pyslang.ast.SymbolKind.Parameter}
        bodies = list(self._canonical_bodies(module).values())

        def followable(name: str) -> bool:
            return all(getattr(b.find(name), "kind", None) in kinds for b in bodies)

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
        non-output pin, so it over-refuses on purpose. An interface port of the instance is
        skipped (a stated limit). Only a driver that is an edge-clocked procedural block (a
        register) ends the walk, and an input port is skipped. The walk stays in
        the one module body. The result is the union over every elaborated body of `module`.
        """
        sk, ek, pk = pyslang.ast.SymbolKind, pyslang.ast.ExpressionKind, pyslang.ast.ProceduralBlockKind
        ad = pyslang.ast.ArgumentDirection
        an = self._analyze()

        def reads(node: Any) -> set[str]:
            out: set[str] = set()

            def go(n: Any) -> None:
                sym = getattr(n, "symbol", None)
                if getattr(n, "kind", None) == ek.NamedValue and sym is not None and getattr(sym, "name", ""):
                    out.add(str(sym.name))

            node.visit(go)
            return out

        def clocked(blk: Any) -> bool:
            if blk.procedureKind in (pk.AlwaysComb, pk.AlwaysLatch):
                return False
            events: list[Any] = []
            blk.visit(lambda n: events.append(n) if str(getattr(n, "kind", "")).endswith("SignalEvent") else None)
            return bool(events) and all(str(getattr(e, "edge", "")) != "EdgeKind.None_" for e in events)

        result: set[str] = set()
        for body in self._canonical_bodies(module).values():

            def sources(name: str, body: Any = body) -> set[str]:
                sym = body.find(name)
                if sym is None:
                    return set()
                try:
                    drivers = an.getDrivers(sym)
                except TypeError:
                    return set()
                out: set[str] = set()
                for d in drivers:
                    cs = d.containingSymbol
                    if d.isInputPort:
                        continue
                    if cs.kind == sk.Instance:
                        # Connections arrive flattened, so a multiport pin is covered. An interface
                        # connection has no expression and adds nothing: a stated limit.
                        for conn in cs.portConnections:
                            if conn.port.direction != ad.Out and conn.expression is not None:
                                out |= reads(conn.expression)
                        continue
                    if cs.kind == sk.ProceduralBlock and clocked(cs):
                        continue
                    out |= reads(cs)
                if getattr(sym, "initializer", None) is not None:
                    out |= reads(sym.initializer)
                return {x for x in out if body.find(x) is not None}

            if body.find(net) is None:
                raise AdapterError(f"module {module!r} has no member {net!r}")
            fanout: dict[str, set[str]] = {}
            for member in body:
                if member.name:
                    for src in sources(str(member.name)):
                        fanout.setdefault(src, set()).add(str(member.name))
            seen: set[str] = set()
            stack = [net]
            while stack:
                for nxt in fanout.get(stack.pop(), ()):
                    if nxt not in seen:
                        seen.add(nxt)
                        stack.append(nxt)
            result |= seen
        return frozenset(result)

    def driver_details(self, module: str, name: str) -> list[tuple[int, list[DriverDetail]]]:
        """For each elaborated body of `module`: the width of the signal `name` and each driver of it.

        A driver is an `assign`, a procedural block (`process`), an output pin of an instance, an input
        port, an initialiser, or `other` (a primitive, for example). `low` and `high` are the bits it drives.
        """
        sk = pyslang.ast.SymbolKind
        kinds = {sk.ContinuousAssign: "assign", sk.ProceduralBlock: "process", sk.Instance: "instance"}
        out: list[tuple[int, list[DriverDetail]]] = []
        self._analyze()  # the canonical bodies are known only after the analysis
        for body in self._canonical_bodies(module).values():
            sym = body.find(name)
            if sym is None:
                raise AdapterError(f"module {module!r} has no member {name!r}")
            try:
                drivers = self._analyze().getDrivers(sym)
            except TypeError as e:
                raise AdapterError(f"{module}.{name}: not a net or variable, so it has no drivers") from e
            width = int(sym.type.bitWidth)
            found = [
                DriverDetail(
                    "input" if d.isInputPort else kinds.get(d.containingSymbol.kind, "other"),
                    int(d.bounds[0]),
                    int(d.bounds[1]),
                )
                for d in drivers
            ]
            if getattr(sym, "initializer", None) is not None:
                found.append(DriverDetail("initializer", 0, max(width - 1, 0)))
            out.append((width, found))
        return out

    def parameter_values(self, module: str, names: Sequence[str]) -> list[dict[str, int | None]]:
        """For each elaborated body of `module`: the integer value of each named parameter (None if it has none)."""
        out: list[dict[str, int | None]] = []
        for body in self._canonical_bodies(module).values():
            found: dict[str, int | None] = {}
            for name in names:
                sym = body.find(name)
                try:
                    found[name] = int(str(sym.value)) if sym is not None else None
                except (ValueError, AttributeError):
                    found[name] = None
            out.append(found)
        return out

    def drivers_of(self, hier_path: str) -> list[Driver]:
        symbol = self._comp.getRoot().lookupName(hier_path)
        if symbol is None:
            raise AdapterError(f"no such hierarchical name: {hier_path}")
        try:
            drivers = self._analyze().getDrivers(symbol)
        except TypeError as e:
            raise AdapterError(f"{hier_path}: not a net or variable, so it has no drivers") from e
        return [Driver(bool(d.isInputPort)) for d in drivers]

    def hierarchical_refs(self) -> list[HierRef]:
        """Every hierarchical name in the elaborated design, once per instance that holds it.

        Seen: a hierarchical value (any use of a signal, down, up or from the top) and a call of a
        task or function reached through a hierarchical name, in the module's own items (generate
        blocks included) and in the port connections of the instances it holds (also those in
        instance arrays and generate blocks). Each instance body is looked at on its own, so a
        name that is relative (`u_c0.q`, `blk.m`) is resolved for every instance. A name that
        starts at one of the module's own interface ports is a use of the port and is not reported.
        """
        sk, ek = pyslang.ast.SymbolKind, pyslang.ast.ExpressionKind
        out: list[HierRef] = []
        for inst in self._instances():
            host, module, body = str(inst.hierarchicalPath), inst.body.definition.name, inst.body

            def add(node: Any, host: str = host, module: str = module, body: Any = body) -> None:
                if node.kind == ek.HierarchicalValue:
                    target = str(node.symbol.hierarchicalPath)
                elif node.isSystemCall:
                    return
                else:  # a call; one of its own module's subroutines, or a package's, is not hierarchical
                    target = str(node.subroutine.hierarchicalPath)
                    if "." not in target or target.rpartition(".")[0] == host:
                        return
                head = _HEAD_RE.match(str(node.syntax))
                port = None if head is None else body.find(head.group(1))
                if port is not None and port.kind == sk.InterfacePort:
                    return
                out.append(HierRef(host, module, target))

            table = {ek.HierarchicalValue: add, ek.Call: add}

            def walk(scope: Any, table: dict[Any, Any] = table) -> None:
                for member in scope:
                    if member.kind == sk.Instance:
                        for conn in member.portConnections:
                            if conn.expression is not None:
                                conn.expression.visit(lookup_table=table)
                    elif member.kind in (sk.InstanceArray, sk.GenerateBlock, sk.GenerateBlockArray):
                        walk(member)
                    else:
                        member.visit(lookup_table=table)

            walk(inst.body)
        return out

    def binds(self) -> list[BindRef]:
        """Every instance that a `bind` put into the design, as the elaborated design has it.

        The target of a bind is what slang resolved it to, not the way it is written: an instance that the compiler
        built from a `bind` directive (its syntax lies under the directive) is listed with the path of the instance
        that holds it, and the module that holds the directive. Nothing here reads the text of a target.
        """
        kind = pyslang.syntax.SyntaxKind
        out: list[BindRef] = []
        for inst in self._instances():
            node = inst.syntax
            while node is not None and node.kind != kind.BindDirective:
                node = node.parent
            if node is None:
                continue
            host = None
            up = node.parent
            while up is not None:
                header = getattr(up, "header", None)
                if header is not None and getattr(header, "name", None) is not None:
                    host = str(header.name.valueText)
                    break
                up = up.parent
            parent = str(inst.hierarchicalPath).rpartition(".")[0]
            out.append(BindRef(parent, [], host, " ".join(str(node).split())))
        return out

    # --- instance sites ----------------------------------------------------

    def instance_sites(self, module: str) -> list[InstanceSite]:
        definition = self._comp.tryGetDefinition(module, self._comp.getRoot()).definition
        if definition is None or definition.syntax is None:
            raise AdapterError(f"no such module: {module}")
        sites: list[InstanceSite] = []

        def visit(node: Any) -> None:
            if node.kind == pyslang.syntax.SyntaxKind.HierarchyInstantiation:
                sites.extend(self._sites_of(node))

        definition.syntax.visit(visit)
        return sites

    def _udp_names(self) -> frozenset[str]:
        """Names of the user-defined primitives: definitions that are not modules, interfaces or programs."""
        if self._udps is None:
            self._udps = frozenset(
                d.name for d in self._comp.getDefinitions() if getattr(d, "definitionKind", None) is None
            )
        return self._udps

    def _sites_of(self, inst: Any, plain: bool | None = None) -> list[InstanceSite]:
        if inst.type.valueText in self._udp_names():
            return []
        sm = self._sm
        from_macro = False

        def scan(node: Any) -> None:
            nonlocal from_macro
            if isinstance(node, pyslang.parsing.Token) and sm.isMacroLoc(node.location):
                from_macro = True

        if not (self._plain(inst) if plain is None else plain):
            inst.visit(scan)
        first, last = _first_token(inst), inst.getLastToken()
        start = first.location
        while sm.isMacroLoc(start):
            start = sm.getExpansionRange(start).start
        if sm.isMacroLoc(last.location):
            rng = sm.getExpansionRange(last.location)
            while sm.isMacroLoc(rng.end):
                rng = sm.getExpansionRange(rng.end)
            end = rng.end
        else:
            end = last.range.end
        path = self._buffer_path(start.buffer)
        if path is None or end.buffer != start.buffer:
            raise AdapterError("instantiation does not lie in one source file")
        if not start.offset < end.offset:
            raise AdapterError(f"{path}: cannot map instantiation to a source range")
        module_name = inst.type.valueText
        return [
            InstanceSite(
                instance_name=i.decl.name.valueText,
                module_name=module_name,
                path=path,
                start=start.offset,
                end=end.offset,
                from_macro=from_macro,
            )
            for i in inst.instances
            if i.kind == pyslang.syntax.SyntaxKind.HierarchicalInstance and i.decl is not None
        ]

    def conditional_declarations(self, module: str, text: str, as_type: bool = False) -> dict[str, str]:
        """The names of the expression `text` that `module` finds declared inside a conditional directive.

        Each path of the expression is looked up in the body of every elaborated instance of `module`
        (`Scope.lookupName`: the body, an import, a package, the compilation unit, an instance, a member
        of a child). The first symbol and the last one count, and for a path that stops at a variable
        (`s.b`) the fields of its struct type. A symbol counts when its declaration lies inside a
        conditional region (see `_regions`), or its file was included from inside one, or a macro that
        holds a conditional directive made it. A symbol of a package that the path does not name
        (`PC`) came through an import: it counts when an import of that package stands in a region.
        A name that resolves to nothing is left out. The answer maps the path text to the directive.
        """
        paths = _paths(text, as_type)
        if not paths:
            return {}
        try:
            bodies = list(self._canonical_bodies(module).values())
        except AdapterError:
            return {}
        out: dict[str, str] = {}
        for body in bodies:
            for parts, full, called in paths:
                if len(parts) == 1 and not self._symbols_of(body, parts, full, called):
                    # D70: a name no lookup finds may still come through a package that exports it only in a region
                    for pkg in self._comp.getPackages():
                        if _lookup(pkg, parts[0]) is not None:
                            label = self._import_label(body, str(pkg.name), parts[0])
                            if label is not None:
                                out.setdefault(parts[0], label)
                for sym in self._symbols_of(body, parts, full, called):
                    unresolved = isinstance(sym, str)
                    unit = parts[0] == "::"
                    label = (
                        _UNRESOLVED if unresolved else self._conditional(body, sym, "::" in parts and not unit, unit)
                    )
                    if label is not None:
                        out.setdefault(sym if unresolved else str(sym.name), label)
        return out

    def _symbols_of(self, body: Any, parts: list[str], full: list[str], called: bool = False) -> list[Any]:
        """The symbol of each part of the path, as the compiler finds it, and the fields behind a variable."""
        return self._follow(body, parts, full, called)[0]

    def _follow(self, body: Any, parts: list[str], full: list[str], called: bool = False) -> tuple[list[Any], bool]:
        """The symbols of the path and whether every step of it was followed to its last one.

        The head, and a part behind a scope (an instance, a block), are looked up with the prefix of the path
        and its selects (`u_arr[0].x`). A part behind a value (a variable, a net, a parameter, a field) is a
        field of the type of that value (an element type for an array): the lookup of the whole path is not used
        to name it, for it gives the head again (`x2.m.x2` gives `x2`). A part that cannot be found while the head
        of a longer path can is answered as its name (a str): the caller refuses it, fail safe. A `break` before
        the last step (a `let` has no type and is no scope) means not followed. When the path is called
        (`sq.size()`) and its last step stands behind a value and is no field, it is a built-in method of the
        value: the path counts as followed and the step gives no symbol (rule D59). Only an unpacked array,
        a string and an enum have built-in methods; any other value (a virtual interface) goes on (rule D61).
        So does a value that is written with a select before the method (`vifs[0].fy()`): the select reaches
        the element, not the array (rule D62).
        """
        if parts[0] == "::":  # `$unit::name`: the syntax has no identifier for `$unit`; the name is in the unit
            name = "".join(full[1:])
            sym = _lookup(body.compilationUnit, name)
            # fail safe: a name of the unit that is not found is answered as its text, which the caller refuses
            return ([f"$unit::{name}"] if sym is None else [sym]), sym is not None
        if "::" in parts:
            sym = _lookup(body, "".join(full))
            return ([] if sym is None else [sym]), sym is not None
        names, texts = parts[::2], full[::2]
        found: list[Any] = []
        last: Any = None
        for k, name in enumerate(names):
            value = getattr(last, "type", None) is not None
            sym = None if value else _lookup(body, ".".join(texts[: k + 1])) or _lookup(body, ".".join(names[: k + 1]))
            # an element of an array of instances has no name
            if sym is not None and sym.name in (name, "") and not _same(sym, last):
                found.append(sym)
                last = sym
                continue
            scope = getattr(getattr(last, "type", None), "canonicalType", None)
            while scope is not None and hasattr(scope, "elementType"):
                scope = scope.elementType.canonicalType
            field = scope.find(name) if scope is not None and hasattr(scope, "find") else None
            if field is not None:
                found.append(field)
                last = field
            elif (
                called
                and value
                and k == len(names) - 1
                and texts[k - 1] == names[k - 1]  # D62: no select before the method
                and _has_builtin_methods(last.type.canonicalType)
            ):
                return found, True  # a built-in method (`size`, `num`) of the value
            elif found and len(names) > 1 and (_is_scope(last) or _is_struct(scope)):
                found.append(name)
                return found, False
            else:
                return found, False
        return found, True

    def unfollowed_path(self, module: str, text: str) -> bool:
        """True when `module` cannot follow the dotted path `text` to its last step in some elaborated instance."""
        try:
            bodies = list(self._canonical_bodies(module).values())
        except AdapterError:
            return False
        return any(
            not self._follow(body, parts, full, called)[1]
            for parts, full, called in _paths(text)[:1]
            if len(parts) > 1
            for body in bodies
        )

    def _conditional(self, body: Any, sym: Any, scoped: bool, unit: bool = False) -> str | None:
        """The directive that makes `sym` conditional for the module `body`, or None.

        `unit`: the name is written `$unit::name`, which looks in the compilation unit alone, so only
        the imports of the unit count and not those of the module.
        """
        if getattr(sym, "location", None) is None:
            return None
        label = self._label_at(sym.location, body.definition.syntax, True)
        if label is not None:
            return label
        top = getattr(sym, "syntax", None)
        while top is not None and top.parent is not None:
            top = top.parent
        if top is not None and _kind(top) == "PackageDeclaration" and not scoped:
            return self._import_label(body, str(top.header.name.valueText), str(sym.name), unit)
        return None

    def _label_at(self, loc: Any, mod: Any, leave_out_module: bool) -> str | None:
        """The directive that holds `loc`: a macro with a directive, or a region (one around `mod` may be left out)."""
        sm = self._sm
        while sm.isMacroLoc(loc):  # a macro whose text holds a conditional directive
            macro = str(sm.getMacroName(loc))
            if any(macro in self._tree_facts(t)[1] for t in self._trees.values()):
                return f"a conditional directive in the macro `{macro}"
            loc = sm.getExpansionLoc(loc)
        tree = self._tree_of(loc)
        regions = [] if tree is None else self._tree_facts(tree)[0]
        holds = None
        if leave_out_module:
            head, tail = mod.getFirstToken().location, mod.getLastToken().location
            # fail safe: a module that starts or ends in a macro, or in two files, is not "whole" in one file
            if not (sm.isMacroLoc(head) or sm.isMacroLoc(tail)) and head.buffer == tail.buffer:
                holds = (head, mod.getLastToken().range.end.offset)
        return self._region_at(loc, regions, holds)

    def conditional_member(self, module: str, name: str | None = None) -> str | None:
        """The directive that makes a port or a parameter `name` of `module` (or `module` itself) conditional.

        Read from the syntax of the definition, so a module with no instance works. A port or a parameter counts
        when a declaration of it stands inside a conditional region (a region round the whole module does not
        count). With no name, the definition of the module is judged, and every region counts.
        """
        found = self._comp.tryGetDefinition(module, self._comp.getRoot()).definition
        if found is None or found.syntax is None:
            return None
        mod = found.syntax
        if name is None:
            return self._label_at(mod.getFirstToken().location, mod, False)
        labels: list[str | None] = []

        def visit(n: Any) -> None:
            ident = getattr(n, "name", None)
            if _kind(n) not in _NAMED or ident is None or ident.valueText != name:
                return
            up, member = n, False
            # the module's own port or parameter: no subroutine, block or nested unit lies between
            while up is not None and not (
                _kind(up) in _UNITS and up.getFirstToken().location == mod.getFirstToken().location
            ):
                if _kind(up) in _INNER or _kind(up) in _UNITS:
                    return
                member = member or _kind(up) in _MEMBERS
                up = up.parent
            if member and self._sm.isMacroLoc(ident.location):  # shortcut: every name a macro makes is refused
                labels.append(
                    f"a macro (`{self._sm.getMacroName(ident.location)}) that may differ in another configuration"
                )
            elif member:
                labels.append(self._label_at(ident.location, mod, True))

        mod.visit(visit)
        return next((x for x in labels if x is not None), None)

    def _region_at(self, loc: Any, regions: list[_Region], holds: tuple[Any, int] | None = None) -> str | None:
        """The directive of the region that holds `loc`, or that holds an include line that led to its file.

        A region that holds the whole module `holds` = (its first location, its end offset) does not count.
        """
        while True:
            for buffer, start, end, label, branched in regions:
                whole = holds is not None and buffer == holds[0].buffer and start <= holds[0].offset and end >= holds[1]
                whole = whole and not branched  # with an `else` the other configuration can have another module
                if buffer == loc.buffer and start < loc.offset < end and not whole:
                    return label
            loc = self._sm.getIncludedFrom(loc.buffer)
            if loc is None or loc.buffer.id == 0:
                return None

    def _import_label(self, body: Any, package: str, name: str, unit_only: bool = False) -> str | None:
        """The directive of an import of `package` (wildcard, or of `name`) in a region, visible to `body`.

        An import of another package counts when that package gives `name` as the one of `package` (an
        `export`). With `unit_only` the imports inside the module do not count (`$unit::name`).
        """
        syn = body.definition.syntax
        tree = self._tree_of(self._original(syn.getFirstToken().location))
        if tree is None:
            return None
        found: list[str] = []
        outside = False

        def visit(n: Any) -> None:
            nonlocal outside
            if getattr(n, "kind", None) != _SK.PackageImportDeclaration:
                return
            up, unit, nested = n.parent, None, False
            while up is not None and unit is None:  # what holds the import: a module, or a subroutine or block first
                if _kind(up) in _UNITS:
                    unit = up
                elif _kind(up) in _INNER:
                    nested = True
                up = up.parent
            mine = unit is not None and unit.getFirstToken().location == syn.getFirstToken().location
            if nested or (unit is not None and not mine) or (unit_only and mine):
                return  # the import does not reach the module, or `$unit::` does not look at it
            for item in n.items:
                if item.item.rawText not in ("*", name):
                    continue
                # a macro whose text holds a directive counts, as for a declaration
                hit = self._label_at(item.getFirstToken().location, syn, False)
                imported = str(item.package.valueText)
                via = (
                    (True, None)
                    if imported == package
                    else package_gives(
                        self._comp, lambda loc, sy: self._label_at(loc, sy, False), imported, package, name
                    )
                )
                if via is None:  # the package gives nothing: it is no import of the name
                    continue
                label = hit or via[1]
                if label is not None:
                    found.append(label)
                else:
                    # D72: a chain only adds a refusal; the export of a name a package never uses proves nothing
                    outside = outside or imported == package

        tree.root.visit(visit)
        return found[0] if found and not outside else None  # one import outside every region is enough

    def _tree_of(self, loc: Any) -> Any:
        """The syntax tree of the file that holds `loc`, through the include lines that lead to its buffer."""
        buffer = loc.buffer
        while (at := self._sm.getIncludedFrom(buffer)).buffer.id != 0:
            buffer = at.buffer
        path = self._buffer_path(buffer)
        return None if path is None else self._trees.get(path)

    def _tree_facts(self, tree: Any) -> tuple[list[_Region], frozenset[str]]:
        """The conditional regions of `tree`, and its macros whose text holds an `ifdef` or `ifndef`.

        A region runs from an `ifdef` or `ifndef` to its `endif`. An include guard (`ifndef NAME` with
        `define NAME` as the first directive in it) is no region.
        """
        cache: dict[int, tuple[list[_Region], frozenset[str]]] = self.__dict__.setdefault("_cond_cache", {})
        hit = cache.get(id(tree))
        if hit is not None:
            return hit
        regions, macros = self._scan_regions(tree.root)
        if getattr(tree.root, "endOfFile", None) is None:
            # A tree of one member has no end-of-file token, so an `else` after the member is out of reach.
            # The same text with a member behind it has one: its `else` marks the regions that open there.
            first = self._original(tree.root.getFirstToken().location).buffer
            text = self._sm.getSourceText(first).rstrip("\x00") + "\nmodule __hdlvet_end; endmodule\n"
            more = self._scan_regions(pyslang.syntax.SyntaxTree.fromText(text).root)[0]
            branched = {start for _, start, _, _, br in more if br}
            regions = [(b, s, e, lb, br or (b == first and s in branched)) for b, s, e, lb, br in regions]
        cache[id(tree)] = (regions, macros)
        return cache[id(tree)]

    def _scan_regions(self, root: Any) -> tuple[list[_Region], frozenset[str]]:
        open_: list[tuple[Any, int, str, bool, bool]] = []
        regions: list[_Region] = []
        macros: set[str] = set()

        def scan(n: Any) -> None:
            if not isinstance(n, pyslang.parsing.Token):
                return
            trivia = list(n.trivia)
            for i, t in enumerate(trivia):
                node: Any = t.syntax() if t.kind == pyslang.parsing.TriviaKind.Directive else None
                if node is None:
                    continue
                name = _kind(node)
                kind = _DIRECTIVES.get(name)
                if name == "DefineDirective":
                    if any(k.kind == pyslang.parsing.TokenKind.Directive and k.rawText in _COND for k in node.body):
                        macros.add(str(node.name.valueText))
                elif kind in ("`ifdef", "`ifndef"):
                    at = node.directive.location
                    expr = str(node.expr).strip()
                    guard = kind == "`ifndef" and _guard_name(trivia, i) == expr
                    open_.append((at.buffer, at.offset, f"{kind} {expr}", guard, False))
                elif kind in ("`else", "`elsif") and open_:
                    open_[-1] = (*open_[-1][:4], True)
                elif kind == "`endif" and open_:
                    buffer, start, label, guard, branched = open_.pop()
                    if not guard:
                        regions.append((buffer, start, node.directive.location.offset, label, branched))

        root.visit(scan)
        if (eof := getattr(root, "endOfFile", None)) is not None:  # an `endif` at the end of a file is its trivia
            scan(eof)
        # A tree of one member has no end-of-file token to read: what is still open ends with the file.
        regions += [(buffer, start, 1 << 62, label, br) for buffer, start, label, guard, br in open_ if not guard]
        return regions, frozenset(macros)


_NAMED = ("Declarator", "TypeAssignment", "ExplicitAnsiPort", "ExplicitNonAnsiPort")
_MEMBERS = (
    "ImplicitAnsiPort",
    "ExplicitAnsiPort",
    "ExplicitNonAnsiPort",
    "PortDeclaration",
    "ParameterDeclaration",
    "TypeParameterDeclaration",
)
_COND = frozenset({"`ifdef", "`ifndef"})
_INNER = (
    "FunctionDeclaration",
    "TaskDeclaration",
    "ClassDeclaration",
    "GenerateBlock",
    "IfGenerate",
    "LoopGenerate",
    "CaseGenerate",
)
_UNRESOLVED = "a place that hdl-vet cannot look up"
_UNITS = ("ModuleDeclaration", "InterfaceDeclaration", "ProgramDeclaration", "PackageDeclaration")
