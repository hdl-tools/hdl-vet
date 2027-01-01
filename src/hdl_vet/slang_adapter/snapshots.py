"""The elaborated instances of a `Design`: the structural snapshot and the primitive snapshot."""

from __future__ import annotations

import itertools
import re
import sys
from typing import Any

import pyslang

from hdl_vet.slang_adapter.host import _DesignHost
from hdl_vet.slang_adapter.records import InstanceSnap
from hdl_vet.slang_adapter.text import _clean_text


def _net_name(nt: Any) -> str:
    """The name of a net type: `wire`, or for a user-defined one its scope too (`p::mynet`)."""
    return str(nt.name if nt.isBuiltIn else nt.hierarchicalPath)


def _nettype_text(m: Any) -> str:
    """A `nettype` of a body as a declaration: `nettype logic`, `nettype logic with r`, `nettype alias T`.

    An alias is a declaration whose type is the name of another net type; that name is looked up
    in the scope of the declaration, and the target is named as `_net_name` names it.
    """
    decl = m.declaredType
    syntax = None if decl is None else decl.typeSyntax
    if syntax is not None and syntax.kind == pyslang.syntax.SyntaxKind.NamedType:
        try:
            target = m.parentScope.lookupName(str(syntax).strip())
        except RuntimeError:  # a name that slang cannot look up
            target = None
        if target is not None and target.kind == pyslang.ast.SymbolKind.NetType:
            return f"nettype alias {_net_name(target)}"
    text = f"nettype {_resolved(decl.type)}" if decl is not None else "nettype"
    return f"{text} with {m.resolutionFunction.name}" if m.resolutionFunction is not None else text


def _kind_of(symbol: Any) -> str:
    """The net kind of the net or variable behind a port: `wire`, `p::mynet`, `var`; "" for no symbol."""
    if symbol is None:
        return ""
    return _net_name(symbol.netType) if symbol.kind == pyslang.ast.SymbolKind.Net else "var"


def _joined_tokens(node: Any) -> str:
    """The tokens of `node` joined with no white space between them: `x[0]`, `x.src`."""
    words: list[str] = []

    def visit(n: Any) -> None:
        if isinstance(n, pyslang.parsing.Token):
            words.append(n.rawText)

    node.visit(visit)
    return "".join(words)


def _token_text(node: Any) -> str:
    """The tokens of `node` as written, with one space where white space or a comment stood between two.

    A string keeps every character it has: it is one token. A regex over the text would not know it.
    """
    parts: list[str] = []

    def visit(n: Any) -> None:
        if isinstance(n, pyslang.parsing.Token):
            if parts and len(n.trivia) > 0:
                parts.append(" ")
            parts.append(n.rawText)

    node.visit(visit)
    return "".join(parts)


_UNNAMED = re.compile(r"\$\d+")  # slang numbers an unnamed struct or union per compilation


def _resolved(t: Any) -> str:
    """The type behind the aliases, as a key that two compilations agree on.

    The printed canonical form is not a key by itself. Two corrections make it one, and both
    were found by a review after the first attempt used the printed form as it comes.

    Slang ends an unnamed struct or union with a counter (`s$3`). The counter belongs to one
    compilation and moves with the set of elaborated types, so the same typedef prints `s$8`
    on one instance and `s$1` on another, in one compilation. Without the pattern below, an
    identical struct on both sides of a swap is refused, with a message that prints the same
    type twice. The pattern leaves the unpacked-array form `logic$[0:1]`, whose `$` has no
    digit after it.

    The printed form of an enum lists the members and the typedef name, not the base type.
    A four-state and a two-state enum with the same members print the same text. Without the
    marker below, a swap between them is accepted and the sign-off passes, and nothing later
    catches it, because Yosys has no four-state value. A four-state type gets no marker,
    which is the common case, so the usual refusal message stays clean.

    The bit width is not part of the key. The caller compares it on its own. The result is
    interned, because a design has few distinct types and many ports.
    """
    c = t.canonicalType
    text = _UNNAMED.sub("", str(c))
    return sys.intern(text if c.isFourState else f"{text} (two-state)")


_UNKNOWN = itertools.count()
_UNKNOWN_N = re.compile(r" \d+(?=>)")  # the counter of an unreadable level differs per run


def _deep(t: Any) -> str:
    """The type as a key with every level behind its aliases: a member of a struct or union, an element of an array
    and the base of an enum are expanded too, which `_resolved` does not do (it names a typedef inside a type).

    A level that is not expanded here (a class, an associative array, an error) gives a key with a number that no
    other key has, so that two such types are never taken for one.
    """
    c = t.canonicalType
    try:
        shape = _shape(c)
    except (RuntimeError, AttributeError, TypeError):  # a type that is not understood is never equal to another
        shape = f"<unknown {next(_UNKNOWN)}>"
    return shape if shape.startswith("<unknown") else f"{c.bitWidth}:{shape}"  # a width guards every level


def _never_exact(t: Any) -> bool:
    """Whether `str` of a value of the type `t` can be the same for two values: `t` is or holds (as a key, an element
    or a member) a string, which is not escaped, or a 4-state integral of more than 64 bits, whose x and z bits are
    written shortened. An associative array with the wildcard index `[*]` has no index type, so its keys count too."""
    sk = pyslang.ast.SymbolKind
    c = t.canonicalType
    if c.kind in (sk.UnpackedStructType, sk.UnpackedUnionType):
        return any(_never_exact(m.type) for m in c if m.kind == sk.Field)
    if c.isIntegral:
        return bool(c.isFourState) and c.bitWidth > 64
    if c.kind == sk.AssociativeArrayType and c.indexType is None:
        return True
    inner = (c.arrayElementType, getattr(c, "indexType", None))  # only an associative array has an index type
    return bool(c.isString) or any(_never_exact(x) for x in inner if x is not None)


def _value(v: Any, t: Any, element: bool = False) -> str:
    """A parameter value as text, in full, also inside an array.

    `str` shortens an integer of more than 128 bits, and writes one of more than 64 bits with an x or z bit as `'dX`
    or with mixed hex digits, which reads back as other bits. Such a value is written in full: in binary when it has
    an unknown bit. A shortened value that cannot be written in full (a queue, an associative array) gets a text
    that no other value has. A string inside an array or struct (`element`) is quoted and escaped; one on its own stays
    as `str` writes it, as that text also goes to the proof. A value of the parameter type `t` whose elements pyslang
    cannot give gets the unique text too when `str` can write two values of `t` the same (`_never_exact`), and so does
    a string that is not UTF-8.
    """
    try:
        text = str(v)
        inner = v.value
    except UnicodeDecodeError:  # a string that is not UTF-8 has no Python text
        return f"<unknown value {next(_UNKNOWN)}>"
    except RuntimeError:  # pyslang cannot give a queue or an associative array
        if _never_exact(t):  # shortcut: the whole type, so an int queue beside a string in a struct is never equal too
            return f"<unknown value {next(_UNKNOWN)}>"
        inner = None
    if isinstance(inner, pyslang.SVInt):
        if inner.hasUnknown:
            return str(inner.toString(pyslang.LiteralBase.Binary, True, 1 << 24))
        return str(inner.toString(pyslang.LiteralBase.Decimal, True, 1 << 24)) if "..." in text else text
    if isinstance(inner, list):
        return "[" + ",".join(_value(e, t, True) for e in inner) + "]"
    if element and isinstance(inner, str):
        return '"' + inner.replace("\\", "\\\\").replace('"', '\\"') + '"'
    if "..." not in text or isinstance(inner, str):
        return text
    return f"<unknown value {next(_UNKNOWN)}>"


def _literal(v: Any) -> str:
    """The value of an enum label in full, in binary: `str` shortens one of more than 128 bits, and x and z stay."""
    return str(v.value.value.toString(pyslang.LiteralBase.Binary, True, 1 << 24))


def _shape(c: Any) -> str:
    sk = pyslang.ast.SymbolKind
    k = c.kind
    if k in (sk.PackedStructType, sk.UnpackedStructType, sk.PackedUnionType, sk.UnpackedUnionType):
        signed = " signed" if k in (sk.PackedStructType, sk.PackedUnionType) and c.isSigned else ""
        signed += " tagged" if k in (sk.PackedUnionType, sk.UnpackedUnionType) and c.isTagged else ""
        fields = []
        for m in c:
            if m.kind == sk.TransparentMember:  # a label of an enum declared in place: its enum is a field
                continue
            if m.kind != sk.Field:
                return f"<unknown {m.kind.name} {next(_UNKNOWN)}>"
            fields.append(f"{m.name!r}:{_deep(m.type)}")
        return f"{k.name}{signed}{{{';'.join(fields)}}}"
    if k == sk.EnumType:
        return f"enum<{_deep(c.baseType)}>{{{','.join(f'{v.name!r}={_literal(v)!r}' for v in c)}}}"
    if k in (sk.PackedArrayType, sk.FixedSizeUnpackedArrayType):
        signed = " signed" if k == sk.PackedArrayType and c.isSigned else ""  # at every level (#225, Q9)
        return f"{k.name}{signed}[{c.fixedRange.left}:{c.fixedRange.right}]({_deep(c.elementType)})"
    if k in (sk.DynamicArrayType, sk.QueueType):
        return f"{k.name}[{_UNNAMED.sub('', str(c))!r}]({_deep(c.elementType)})"
    if k in (sk.ScalarType, sk.PredefinedIntegerType, sk.FloatingType, sk.StringType, sk.VoidType):
        return f"{k.name} {str(c)!r}{'' if c.isFourState else ' (two-state)'}"
    return f"<unknown {k.name} {next(_UNKNOWN)}>"


_DIRECTIONS = {
    "In": "input",
    "Out": "output",
    "InOut": "inout",
    "Ref": "ref",
}


class _SnapshotOps(_DesignHost):
    """The elaborated instances, `snapshot`, `gate_snapshot` and `instance_snap`."""

    # --- elaborated structure ----------------------------------------------

    def _visit_instances(self, fn: Any) -> None:
        """Call `fn` on every instance reachable from the top instance(s).

        Visiting the whole root would also reach the "$unit" instances slang makes
        for definitions nobody instantiates; those are not part of the design.
        """
        for sym in self._instances():
            fn(sym)

    def _instances(self, exhaustive: bool = False) -> tuple[Any, ...]:
        """Every instance symbol under the top instance(s), in visit order.

        The whole tree is traversed either way; the difference is who filters.
        By default slang filters by node kind in C++ (`lookup_table`) and calls
        back only for instances. Filtering in a Python callback instead means
        2.1 million calls for 4,836 instances on the demo_ss sample, about fifteen
        times slower; that is what `exhaustive=True` does, uncached, so tests can
        cross-check the fast path. Nothing is pruned, so there is no list of
        "kinds that can contain instances" to keep right.
        The result is cached (as a tuple): a Design never changes.
        """
        if not exhaustive and self._instance_cache is not None:
            return self._instance_cache
        instance = pyslang.ast.SymbolKind.Instance
        out: list[Any] = []

        def plain(node: Any) -> None:
            if node.kind == instance:
                out.append(node)

        for top in self._comp.getRoot().topInstances:
            if exhaustive:
                top.visit(plain)
            else:
                top.visit(lookup_table={instance: out.append})
        result = tuple(out)
        if not exhaustive:
            self._instance_cache = result
        return result

    def elaborated_instance_paths(self, exhaustive: bool = False) -> list[str]:
        """Hierarchical paths of all instances under the top(s), sorted."""
        return sorted(str(s.hierarchicalPath) for s in self._instances(exhaustive))

    def elaborated_instance_count(self) -> int:
        return len(self._instances())

    def generate_copies(self, base: str, blocks: tuple[str, ...], name: str) -> list[str]:
        """The paths of the instances `name` in the generate blocks `blocks` of the instance at `base`.

        Every step is a generate block (each entry of a loop), so nothing below an instance is reached.
        """
        sk = pyslang.ast.SymbolKind
        if self._by_path is None:
            self._by_path = {str(s.hierarchicalPath): s for s in self._instances()}
        scopes = [self._by_path[base].body]
        for block in blocks:
            found = [m for scope in scopes for m in scope if m.name == block]
            scopes = [m for m in found if m.kind == sk.GenerateBlock]
            scopes += [e for m in found if m.kind == sk.GenerateBlockArray for e in m.entries]
            scopes = [s for s in scopes if not s.isUninstantiated]
        return [str(m.hierarchicalPath) for scope in scopes for m in scope if m.kind == sk.Instance and m.name == name]

    def declaring_block(self, path: str, name: str) -> str | None:
        """The generate block around the instance at `path` that declares or imports `name`, by path; else None.

        The step of a loop holds its genvar, so the genvar counts.
        """
        sk = pyslang.ast.SymbolKind
        parts = path.split(".")
        for k in range(len(parts) - 1, 0, -1):
            prefix = ".".join(parts[:k])
            scope = self._comp.getRoot().lookupName(prefix)
            if scope is None or scope.kind not in (sk.GenerateBlock, sk.GenerateBlockArray):
                return None  # the instance that holds the blocks
            if scope.kind == sk.GenerateBlockArray:
                continue
            if scope.find(name) is not None:
                return prefix
            for m in scope:
                if m.kind == sk.ExplicitImport and m.importName == name:
                    return prefix
                if m.kind == sk.WildcardImport and m.package is not None and m.package.find(name) is not None:
                    return prefix
        return None

    def snapshot(self) -> dict[str, InstanceSnap]:
        if self._snap is None:
            self._snap = self._build_snapshot()
        return dict(self._snap)

    def _build_snapshot(self) -> dict[str, InstanceSnap]:
        tops = {t.hierarchicalPath for t in self._comp.getRoot().topInstances}
        out: dict[str, InstanceSnap] = {}

        def one(sym: Any) -> None:
            out[sym.hierarchicalPath] = self._snap_of(sym, sym.hierarchicalPath in tops)

        self._visit_instances(one)
        return out

    def _snap_of(self, sym: Any, is_top: bool) -> InstanceSnap:
        sk = pyslang.ast.SymbolKind
        body = sym.body
        params: dict[str, str] = {}
        for p in body.parameters:
            params[p.name] = _value(p.value, p.type) if p.kind == sk.Parameter else str(p.targetType.type)
        ports: dict[str, tuple[str, int]] = {}
        port_types: dict[str, str] = {}
        port_resolved: dict[str, str] = {}
        port_deep: dict[str, str] = {}
        conns: dict[str, str] = {}
        modports: dict[str, str] = {}
        for port in body.portList:
            if port.kind in (sk.Port, sk.MultiPort):
                ports[port.name] = (_DIRECTIONS[port.direction.name], port.type.bitWidth)
                # the net kind is part of the text: `wire logic`, `wand logic[3:0]`, `var logic`
                kinds = [_kind_of(q.internalSymbol) for q in (port.ports if port.kind == sk.MultiPort else [port])]
                lead = f"{{{', '.join(kinds)}}} " if port.kind == sk.MultiPort else f"{kinds[0]} " if kinds[0] else ""
                port_types[port.name] = f"{lead}{port.type}"
                port_resolved[port.name] = _resolved(port.type)
                # a multiport is keyed by each member, as the joined type loses the sign and the state of a member
                members = [q.internalSymbol.type for q in port.ports] if port.kind == sk.MultiPort else [port.type]
                keys = [_UNKNOWN_N.sub("", _deep(t)) for t in members]
                port_deep[port.name] = keys[0] if len(keys) == 1 and port.kind != sk.MultiPort else repr(tuple(keys))
            else:
                ports[port.name] = ("interface", 0)
                modports[port.name] = ""
                idef = port.interfaceDef
                port_types[port.name] = (
                    "interface"
                    if idef is None
                    else f"interface {idef.name}.{port.modport}"
                    if port.modport
                    else f"interface {idef.name}"
                )
        if not is_top:
            # portConnections flattens a multiport into its constituents; getPortConnection raises on one.
            for conn in sym.portConnections:
                conns[conn.port.name] = self._connection_text(conn.port, conn, sym)
                if conn.port.name in modports and conn.ifaceConn is not None and conn.ifaceConn[1] is not None:
                    modports[conn.port.name] = conn.ifaceConn[1].name
        decls: dict[str, str] = {}
        deep: dict[str, str] = {}
        attrs: dict[str, str] = {}
        self._add_attrs(attrs, "instance:", sym.syntax, sym)
        self._add_attrs(attrs, "module:", body.definition.syntax, body.definition)
        own: set[str] = set()  # the net or variable behind each port, which can have another name than the port
        for port in body.portList:
            if port.kind == sk.MultiPort:
                own.update(q.internalSymbol.name for q in port.ports if q.internalSymbol is not None)
            elif port.kind == sk.Port:  # `.q()` has no internal symbol: it leaves out nothing
                if port.internalSymbol is not None:
                    own.add(port.internalSymbol.name)
            else:
                own.add(port.name)  # an interface port
        nonansi: dict[str, Any] = {}  # a port of a non-ANSI list: its attributes stand on `input i;` in the body
        for item in getattr(body.definition.syntax, "members", ()):
            if item.kind == pyslang.syntax.SyntaxKind.PortDeclaration:
                for d in item.declarators:
                    if hasattr(d, "name"):
                        nonansi[d.name.valueText] = item
        for port in body.portList:
            if port.name:
                # `.i(x)` is the signal x, `.i({x, y})` the signals x and y: their declarations are the port's
                inners = (
                    [q.internalSymbol for q in port.ports]
                    if port.kind == sk.MultiPort
                    else [port.internalSymbol]
                    if port.kind == sk.Port
                    else []
                )
                holders = [h for q in inners if q is not None for h in (nonansi.get(q.name), q.syntax)]
                if not holders:
                    holders = [port.syntax]
                self._add_attrs(attrs, f"port.{port.name}:", holders, port)
        self._declarations(body, "", own, decls, attrs, deep)
        return InstanceSnap(
            body.definition.name,
            params,
            ports,
            conns,
            port_types,
            port_resolved,
            modports=modports,
            attrs=attrs,
            decls=decls,
            decl_deep=deep,
            port_deep=port_deep,
        )

    def _add_attrs(self, out: dict[str, str], key: str, syntax: Any, sym: Any) -> None:
        """Add the attributes of one object to `out` as `key + name`: the value text, `, ` between repeats.

        `syntax` is a node, or a list of nodes (a port of a non-ANSI list has several). They are read
        from the lists written before the object, in the order of the text, because slang keeps only
        the last of a repeated name. A symbol without such a syntax falls back to what slang keeps.
        """
        nodes = syntax if isinstance(syntax, list) else [syntax]
        found: dict[int, tuple[str, str]] = {}
        known = False
        for node in nodes:
            holder = None if node is None else node if hasattr(node, "attributes") else node.parent
            lists = getattr(holder, "attributes", None)
            if lists is None:
                continue
            known = True
            for item in lists:
                for spec in item.specs:
                    if spec.kind == pyslang.syntax.SyntaxKind.AttributeSpec:
                        text = "" if spec.value is None else _token_text(spec.value.expr)
                        found[spec.getFirstToken().location.offset] = (spec.name.valueText, text)
        if not known:
            for a in self._comp.getAttributes(sym):
                out[key + a.name] = "" if a.syntax.value is None else _token_text(a.syntax.value.expr)
            return
        joined: dict[str, list[str]] = {}
        for at in sorted(found):
            joined.setdefault(found[at][0], []).append(found[at][1])
        for name, texts in joined.items():
            out[key + name] = ", ".join(texts)

    def _declarations(
        self, scope: Any, prefix: str, ports: set[str], out: dict[str, str], attrs: dict[str, str], deep: dict[str, str]
    ) -> None:
        """Add the nets and variables of `scope` to `out`, those of built generate blocks under their names.

        A port has a net or variable member of its own name; it is compared as a port, so it is left out.
        An implicit net (made by a connection or an assignment) is recorded as `implicit net T`: its type
        follows `default_nettype`. The sign-off does not compare one that is on one side only.
        A declaration in a block of a statement is not a member here and is not compared.
        """
        sk = pyslang.ast.SymbolKind
        for m in scope:
            k = m.kind
            if k == sk.Variable or k == sk.Net:
                if prefix or m.name not in ports:
                    implicit = k == sk.Net and m.isImplicit
                    kind = (
                        "variable"
                        if k == sk.Variable
                        else f"{'implicit ' if implicit else ''}net {_net_name(m.netType)}"
                    )
                    out[prefix + m.name] = f"{kind} {_resolved(m.type)}"
                    deep[prefix + m.name] = _UNKNOWN_N.sub("", _deep(m.type))  # an unreadable level: a stable text
                    if not implicit:
                        self._add_attrs(attrs, f"decl.{prefix}{m.name}:", m.syntax, m)
            elif k == sk.NetType:
                out[prefix + m.name] = _nettype_text(m)
            elif k == sk.GenerateBlock:
                if not m.isUninstantiated:
                    self._declarations(m, f"{prefix}{m.name}.", ports, out, attrs, deep)
            elif k == sk.GenerateBlockArray:
                for e in m.entries:
                    if not e.isUninstantiated:
                        self._declarations(e, f"{prefix}{m.name}[{e.constructIndex}].", ports, out, attrs, deep)

    def parameters_of(self, names: frozenset[str]) -> dict[str, dict[str, str]]:
        """The parameter values of each instance of a module in `names`, by hierarchical path.

        A value parameter is its value as text, a type parameter its type, as in `snapshot()`.
        """
        sk = pyslang.ast.SymbolKind
        out: dict[str, dict[str, str]] = {}
        for sym in self._instances():
            body = sym.body
            if body.definition.name in names:
                out[str(sym.hierarchicalPath)] = {
                    p.name: _value(p.value, p.type) if p.kind == sk.Parameter else str(p.targetType.type)
                    for p in body.parameters
                }
        return out

    def overridden_types(self, module: str) -> list[tuple[str, str]]:
        """(name, type) of each type parameter that an instance of `module` sets, over every instance.

        The type is as slang prints it. A type parameter that no instance sets is at its default.
        """
        sk = pyslang.ast.SymbolKind
        found: dict[tuple[str, str], None] = {}
        for sym in self._instances():
            body = sym.body
            if body.definition.name == module:
                for p in body.parameters:
                    if p.kind == sk.TypeParameter and p.isOverridden:
                        found[(str(p.name), str(p.targetType.type))] = None
        return list(found)

    def type_parameters(self, module: str) -> dict[str, dict[str, tuple[str, str, bool]]]:
        """For each instance of `module`, by path: its type parameters as name -> (the type as slang prints it,
        the type with every level behind its aliases as `_deep` gives it, whether an instance sets it).
        """
        sk = pyslang.ast.SymbolKind
        out: dict[str, dict[str, tuple[str, str, bool]]] = {}
        for sym in self._instances():
            body = sym.body
            if body.definition.name == module:
                found: dict[str, tuple[str, str, bool]] = {}
                for p in body.parameters:
                    if p.kind == sk.TypeParameter:
                        t = p.targetType.type
                        key = _deep(t)
                        found[str(p.name)] = (str(t), key, bool(p.isOverridden))
                out[str(sym.hierarchicalPath)] = found
        return out

    def packed_ranges(self, module: str, name: str) -> list[tuple[str, tuple[tuple[int, int], ...]]]:
        """For each instance of `module`: (path, the packed dimensions of the port, net or variable `name`).

        Only the dimensions that the declaration writes are given, outermost first: the walk stops at a typedef.
        A dimension is (left, right) as declared, so `logic [-1:0] w` gives ((-1, 0),).
        The tuple is empty when the symbol is not there or has no packed dimension, so a caller
        cannot take "nothing read" for "good".
        """
        out: list[tuple[str, tuple[tuple[int, int], ...]]] = []
        for sym in self._instances():
            body = sym.body
            if body.definition.name != module:
                continue
            dims: list[tuple[int, int]] = []
            found = body.find(name)
            t = None if found is None else getattr(found, "type", None)
            # a type alias is where the declaration's own dimensions end: what is inside is the typedef's
            while t is not None and t.kind == pyslang.ast.SymbolKind.PackedArrayType:
                r = t.fixedRange
                dims.append((r.left, r.right))
                t = t.elementType
            out.append((str(sym.hierarchicalPath), tuple(dims)))
        return out

    def gate_snapshot(self) -> dict[str, InstanceSnap]:
        """The snapshot of the instances that are not module instances: primitives and checkers.

        Same shape as `snapshot()`. The `module` is the primitive or checker type, there are
        no parameters and no ports, and `connections` maps the position of the terminal ("0",
        "1", ...) to its text. A named instance has the path of its name; an unnamed one has
        `<scope>.<TYPE:N>`, N counting the unnamed instances of that type in the scope from 0.
        Kept apart from `snapshot()` so that nothing that reads the module instances sees these.
        """
        if self._gate_snap is None:
            self._gate_snap = self._build_gate_snapshot()
        return dict(self._gate_snap)

    def _build_gate_snapshot(self) -> dict[str, InstanceSnap]:
        sk = pyslang.ast.SymbolKind
        found: list[Any] = []
        for top in self._comp.getRoot().topInstances:
            top.visit(lookup_table={sk.PrimitiveInstance: found.append, sk.CheckerInstance: found.append})
        out: dict[str, InstanceSnap] = {}
        unnamed: dict[tuple[str, str], int] = {}
        for sym in found:
            if sym.parentScope.isUninstantiated:  # a generate branch that is not taken
                continue
            if sym.kind == sk.PrimitiveInstance:
                kind = str(sym.primitiveType.name)
                terminals = list(sym.portConnections)
            else:
                kind = str(sym.body.name)
                terminals = [c.actual for c in sym.portConnections]
            path = str(sym.hierarchicalPath)
            if sym.arrayName:  # an element of an array of primitives: its path ends in the index
                path += "".join(f"[{i}]" for i in sym.arrayPath)
            elif not sym.name:
                n = unnamed.get((path, kind), 0)
                unnamed[(path, kind)] = n + 1
                path = f"{path}.<{kind}:{n}>"
            written = self._written_terminals(sym)
            conns = {}
            for i, e in enumerate(terminals):
                text = self._terminal_text(e)
                if not text and i < len(written):  # an element of an array: its bit has no text of its own
                    text = written[i]
                conns[str(i)] = text
            delay, strength = self._gate_timing(sym)
            attrs: dict[str, str] = {}
            self._add_attrs(attrs, "instance:", sym.syntax, sym)
            out[path] = InstanceSnap(kind, {}, {}, conns, delay=delay, strength=strength, attrs=attrs)
        return out

    def _gate_timing(self, sym: Any) -> tuple[str, str]:
        """The written delay and drive strength of a gate, from its syntax; ("", "") when there is none.

        The elaborated route is unusable (see tests/core/test_gate_timing.py). A checker
        instance or a node without syntax has no gate statement, so it gets ("", "").
        """
        syntax = sym.syntax
        stmt = None if syntax is None else syntax.parent
        if stmt is None:
            return "", ""
        delay, strength = getattr(stmt, "delay", None), getattr(stmt, "strength", None)
        return (_clean_text(delay) if delay is not None else "", _clean_text(strength) if strength is not None else "")

    def _written_terminals(self, sym: Any) -> list[str]:
        """The texts of the ordered connections of the statement that holds `sym`."""
        syntax = sym.syntax
        if syntax is None or not hasattr(syntax, "connections"):
            return []
        return [_clean_text(c.expr) for c in syntax.connections if getattr(c, "expr", None) is not None]

    def _terminal_text(self, e: Any) -> str:
        ek = pyslang.ast.ExpressionKind
        if e is None:
            return ""
        while e.kind in (ek.Assignment, ek.Conversion):
            if e.kind == ek.Assignment:
                e = e.left
            elif e.isImplicit:
                e = e.operand
            else:
                break
        return "" if e.syntax is None else _clean_text(e.syntax)

    def instance_snap(self, path: str) -> InstanceSnap | None:
        """The snapshot of the one instance at `path`, without building the whole snapshot.

        None when there is no instance at that path. Equal to `snapshot().get(path)`.
        """
        if self._snap is not None:
            return self._snap.get(path)
        sym = self._lookup_instance(path)
        if sym is None:
            return self.snapshot().get(path)
        if sym.kind != pyslang.ast.SymbolKind.Instance:
            return None
        return self._snap_of(sym, "." not in path)

    def _lookup_instance(self, path: str) -> Any:
        try:
            return self._comp.getRoot().lookupName(path)
        except RuntimeError:  # slang cannot look up a name such as `top.module`
            return None

    def port_deep(self, path: str, port: str) -> str | None:
        """The type of a port of the instance at `path` with every level expanded (`_deep`), for a comparison.

        Computed on demand: only a swap compares it. None when the instance or the port is not found.
        """
        sym = self._lookup_instance(path)
        if sym is None:  # a path that lookup does not find (under an unnamed generate block): the walk reaches it
            found: list[Any] = []
            self._visit_instances(lambda s: found.append(s) if s.hierarchicalPath == path else None)
            sym = found[0] if found else None
        if sym is None or sym.kind != pyslang.ast.SymbolKind.Instance:
            return None
        for p in sym.body.portList:
            if p.kind in (pyslang.ast.SymbolKind.Port, pyslang.ast.SymbolKind.MultiPort) and p.name == port:
                return _deep(p.type)
        return None

    def _through_port(self, port: Any, holder: Any, scope: Any) -> str | None:
        """The written connection of `port` when it names an interface port of `scope` (`.p(x)`, `.p(x[0])`).

        The elaborated connection has resolved the port away, so the written name is looked up among the
        interface ports of the instance that holds the connection. None when it is none of them.
        """
        syntax = getattr(holder, "syntax", None)
        if scope is None or syntax is None:
            return None
        sk = pyslang.ast.SymbolKind
        ports = {q.name for q in getattr(scope, "body", scope).portList if q.kind not in (sk.Port, sk.MultiPort)}
        for c in getattr(syntax, "connections", ()):
            if getattr(c, "name", None) is not None and c.name.valueText == port.name:
                expr = getattr(c, "expr", None)
                if expr is None:  # `.p` names port p
                    return port.name if port.name in ports else None
                text = _joined_tokens(expr)  # `x[0]`, `x.src`: the tokens without their white space
                head = re.match(r"\w+", text)
                return text if head is not None and head.group() in ports else None
        return None

    def _connection_text(self, port: Any, conn: Any, holder: Any = None) -> str:
        ek = pyslang.ast.ExpressionKind
        if conn is None:
            return ""
        iface = conn.ifaceConn
        if iface is not None and iface[0] is not None:
            # the path of the interface instance from the instance that holds the connection (`g[0].bi`)
            scope = getattr(getattr(holder, "parentScope", None), "containingInstance", None)
            where = None if scope is None else f"{scope.hierarchicalPath}."
            path = str(iface[0].hierarchicalPath)
            if where is not None and path.startswith(where):
                return path[len(where) :]
            # outside the scope: a pass-through of an interface port of the holder is that port, else the full path
            through = self._through_port(port, holder, scope)
            return path if through is None else through
        e = conn.expression
        if e is None:
            return ""
        # Outputs and inouts arrive as an assignment to the connected signal, and
        # a width mismatch as an implicit conversion around it; the text is the
        # signal's. An explicit cast is part of what the designer wrote: it stays.
        while True:
            if e.kind == ek.Assignment:
                e = e.left
            elif e.kind == ek.Conversion and e.isImplicit:
                e = e.operand
            else:
                break
            if e.syntax is not None:
                break
        if e.syntax is None:
            # Implicit `.name`, `.*` and interface ports have no source expression.
            symbol = getattr(e, "symbol", None)
            return str(getattr(symbol, "name", None) or port.name)
        return _clean_text(e.syntax)
