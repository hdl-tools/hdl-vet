"""What the compiler binds in a module: the struct fields an expression reaches (#178), widths (#62)."""

from __future__ import annotations

import uuid
from collections.abc import Iterator, Sequence
from typing import Any

import pyslang

from hdl_vet.slang_adapter.hierrefs import _STRUCTS, _lookup
from hdl_vet.slang_adapter.host import _DesignHost
from hdl_vet.slang_adapter.records import AdapterError
from hdl_vet.slang_adapter.text import is_simple_identifier

_SK = pyslang.syntax.SyntaxKind
_PLAIN = (_SK.IdentifierName, _SK.IdentifierSelectName)
_PROBE = "_hv_probe"
_INSTANCE = "_hv_p"


def _plain_path(n: Any) -> bool:
    """True for a path of names and element selects (`s`, `s[0].b`): rule D16 reads those."""
    while True:
        if n.kind in _PLAIN:
            return True
        if n.kind == _SK.ElementSelectExpression or n.kind == _SK.MemberAccessExpression:
            n = n.left
        else:
            return False


def _parts(
    text: str, as_type: bool = False
) -> tuple[list[str], bool, list[tuple[str | None, str]], list[tuple[str, bool]]]:
    """What of `text` only the compiler's own binding can follow (rules D40, D42, D43, D48, D49), from its syntax.

    Four answers. The texts of the parts that need the compiler whatever the design is: a member access whose
    left side is more than names and selects, a member access behind a package-scoped name, and an assignment
    pattern that has a type before it and is not `default` alone. Whether a pattern with no type before it
    (and not `default` alone) stands in the text: it has no type of its own in a probe. Each dotted path of
    names, as (its head, its text; the head is None for `$root`): it needs the compiler only when the module
    cannot follow it. The text of a called path is the whole call (`top.u.fx()`, rule D60), for a bare
    path of a function cannot be bound in a probe. Each name, for the check of a `let` and of a class with
    parameters (`C#(...)` is marked). A text that does not parse has none of these; the sign-off reports it.
    A part keeps the white space that ends it (an escaped name ends in a space).
    """
    if not text.strip():
        return [], False, [], []
    if as_type:
        wrapped = f"module _p;\n{text} _v;\nendmodule\n"
    else:
        wrapped = f"module _p;\nassign _x = _e ? {text} : _k;\nendmodule\n"
    try:
        tree = pyslang.syntax.SyntaxTree.fromText(wrapped)
    except RuntimeError as e:  # the parser gives up on the nesting
        raise AdapterError("the text is nested deeper than 200 levels") from e
    members = list(getattr(tree.root, "members", []))
    parts: list[str] = []
    paths: list[tuple[str | None, str]] = []
    names: list[tuple[str, bool]] = []
    untyped = False

    def written(n: Any) -> str:
        return str(n).lstrip()

    def visit(n: Any) -> None:
        nonlocal untyped
        kind = getattr(n, "kind", None)
        parent = getattr(getattr(n, "parent", None), "kind", None)
        if kind == _SK.MemberAccessExpression and not _plain_path(n.left):
            parts.append(written(n))
        elif kind == _SK.ScopedName and n.separator.rawText == ".":
            left = n.left
            while left.kind == _SK.ScopedName and left.separator.rawText != "::":
                left = left.left
            if left.kind == _SK.ScopedName:  # `pkg::PS.b`: a field behind a package name
                parts.append(written(n))
            elif parent != _SK.ScopedName:  # `u_core.s.b`, `$root.top.s.b`: a path of names
                ident = getattr(left, "identifier", None)
                head = None if ident is None else str(ident.valueText)  # `$root` and `$unit` have none
                call = getattr(n, "parent", None) if parent == _SK.InvocationExpression else n
                # a called path keeps its call: `top.u.fx()` binds, `top.u.fx` does not
                paths.append((head, written(call)))
        elif kind == _SK.ScopedName and n.separator.rawText == "::":
            names.append(("".join(str(n).split()), False))
            names.append(("".join(str(n.left).split()), False))  # a class, a package or a module in front
        elif kind == _SK.ClassName:  # `C#(...)`: a class with parameters
            names.append((str(n.identifier.valueText), True))
        elif kind in _PLAIN and parent != _SK.ScopedName:
            names.append((str(n.identifier.valueText), False))
        elif kind == _SK.AssignmentPatternExpression:
            items = [i for i in n.pattern.items if i.kind == _SK.AssignmentPatternItem]
            only_default = (
                n.pattern.kind == _SK.StructuredAssignmentPattern
                and len(items) == 1
                and items[0].key.kind == _SK.DefaultPatternKeyExpression
            )
            if only_default:
                return
            if n.type is None:
                untyped = True
            else:
                parts.append(written(n))

    try:
        sub = members[0].type if as_type else members[0].assignments[0].right.left
        if len(members) == 1:
            sub.visit(visit)
    except (RuntimeError, AttributeError, IndexError):
        return [], False, [], []
    return list(dict.fromkeys(parts)), untyped, paths, names


def _let_holds_field(let: Any, seen: set[Any] | None = None) -> bool:
    """True when the body of the `let` has a member access, an assignment pattern or a call of such a `let` (D49).

    Read from the syntax of the declaration. A dotted name (`x.b`, `pkg::P.b`) is a member access. The names in
    the body are looked up from the scope of the declaration; a `let` among them is followed, once each.
    """
    seen = set() if seen is None else seen
    key = (let.name, let.location)
    if key in seen:
        return False
    seen.add(key)
    hit = False
    names: list[str] = []

    def visit(n: Any) -> None:
        nonlocal hit
        kind = getattr(n, "kind", None)
        parent = getattr(getattr(n, "parent", None), "kind", None)
        if kind in (_SK.MemberAccessExpression, _SK.AssignmentPatternExpression) or (
            kind == _SK.ScopedName and n.separator.rawText == "."
        ):
            hit = True
        elif kind == _SK.ScopedName:
            names.append("".join(str(n).split()))
        elif kind in _PLAIN and parent != _SK.ScopedName:
            names.append(str(n.identifier.valueText))

    let.syntax.expr.visit(visit)
    for name in names:
        sym = _lookup(let.parentScope, name)
        if getattr(sym, "kind", None) == pyslang.ast.SymbolKind.LetDecl and _let_holds_field(sym, seen):
            return True
    return hit


def _field_symbols(t: Any) -> list[Any]:
    """The fields of the struct type `t` and, inside it, of every struct in a field and in an element (rule D42)."""
    t = t.canonicalType
    if hasattr(t, "elementType"):
        return _field_symbols(t.elementType)
    if str(t.kind).rsplit(".", 1)[-1] not in _STRUCTS:
        return []
    out: list[Any] = []
    for m in t:
        if m.kind == pyslang.ast.SymbolKind.Field:
            out.append(m)
            out.extend(_field_symbols(m.type))
    return out


def _probe_instances(scope: Any, body: Any, module: str, probe: str) -> Iterator[tuple[Any, Any]]:
    """(probe instance, body of `module` that holds it) for every elaborated instance of `module` under `scope`."""
    sk = pyslang.ast.SymbolKind
    for mem in scope:
        if mem.kind == sk.Instance and mem.body.definition.name == probe:
            if body.definition.name == module:
                yield mem, body
        elif mem.kind == sk.Instance:
            yield from _probe_instances(mem.body, mem.body, module, probe)
        elif mem.kind in (sk.InstanceArray, sk.GenerateBlock, sk.GenerateBlockArray):
            yield from _probe_instances(mem, body, module, probe)


def _bits_argument(e: Any) -> Any:
    """The argument of the `$bits` call that the connection `e` holds, or None."""
    while e.kind == pyslang.ast.ExpressionKind.Conversion:  # the port converts the integral size
        e = e.operand
    return e.arguments[0] if e.kind == pyslang.ast.ExpressionKind.Call and len(e.arguments) == 1 else None


class _FieldOps(_DesignHost):
    """`reached_fields` and `bound_widths`."""

    def _probe_compilation(self, module: str, parts: list[str]) -> tuple[str, Any, str] | None:
        """(probe module name, compilation, probe file): the trees of the design with `$bits` of each part bound.

        The probe has one port for each part and is bound into `module`. None when the probe has a parse error.
        """
        taken = {d.name for d in self._comp.getDefinitions()}
        n = 0
        while f"{_PROBE}{n}" in taken:
            n += 1
        probe = f"{_PROBE}{n}"
        target = module if is_simple_identifier(module) else f"\\{module} "
        ports = ", ".join(f"input int p{i}" for i in range(len(parts)))
        # a space after the part: it may end in an escaped name
        conns = ", ".join(f".p{i}($bits({part} ))" for i, part in enumerate(parts))
        source = f"module {probe} ({ports});\nendmodule\nbind {target} {probe} {_INSTANCE} ({conns});\n"
        path = f"__hdlvet_probe_{uuid.uuid4().hex}.sv"
        ptree = pyslang.syntax.SyntaxTree.fromText(source, self._sm, "probe.sv", path, self._bag)
        if len(ptree.diagnostics):
            return None
        comp = pyslang.ast.Compilation(self._bag)
        for tree in self._trees.values():
            comp.addSyntaxTree(tree)
        comp.addSyntaxTree(ptree)
        return probe, comp, path

    def _probe_error(self, comp: Any, path: str, *codes: Any) -> bool:
        """True when the compiler has an error, or a diagnostic of one of `codes`, in the probe file `path`."""
        return any(
            (d.isError() or d.code in codes) and str(self._sm.getFullPath(d.location.buffer)).endswith(path)
            for d in comp.getAllDiagnostics()
        )

    def bound_widths(self, module: str, exprs: Sequence[str]) -> list[list[int | None]] | None:
        """`$bits` of each expression as bound in `module`, for each canonical body of it, with no load (#62).

        None when it cannot be told: the probe has an error, a body has no probe instance, an expression has a
        macro (the probe does not see the defines of the files), or the bind does not see a name (one of `$unit`
        or of a wildcard import becomes an implicit net of 1 bit). A width that is not integral is None.
        """
        if any("`" in e for e in exprs):
            return None
        try:
            paths = [str(body.hierarchicalPath) for body in self._canonical_bodies(module).values()]
            # the inner parentheses: the in-module probe writes `$bits(( e ))` too
            built = self._probe_compilation(module, [f"({e} )" for e in exprs])
            if built is None:
                return None
            probe, comp, path = built
            found: dict[str, list[int | None]] = {}

            def read(comp: Any) -> None:
                for top in comp.getRoot().topInstances:
                    for inst, body in _probe_instances(top.body, top.body, module, probe):
                        widths: list[int | None] = []
                        for pc in inst.portConnections:
                            e = pc.expression
                            arg = None if e is None or e.bad else _bits_argument(e)
                            good = arg is not None and not arg.bad and arg.type.isIntegral
                            widths.append(int(arg.type.bitWidth) if arg is not None and good else None)
                        found[str(body.hierarchicalPath)] = widths

            failed = self._probe_error(comp, path, pyslang.Diags.ImplicitNet)
            if not failed:
                read(comp)
            del comp, built  # the symbols go before their compilation
        except (AdapterError, RuntimeError):
            return None
        if failed or any(p not in found for p in paths):
            return None
        return [found[p] for p in paths]

    def _needed(
        self, module: str, text: str, as_type: bool
    ) -> tuple[list[str], bool, tuple[str, str] | None, set[str]]:
        """What `text` needs from the compiler: the parts, an untyped pattern, a name that blocks, the head paths.

        The parts are those of `_parts` and each dotted path that `module` cannot follow: the path check looks
        a path up from the body of the module (`Scope.lookupName`), so a path whose head resolves to nothing
        there in some elaborated instance (`top.u_core.s.b`), or that starts at `$root`, is left to the compiler
        (those paths are the fourth answer). A name that blocks is (kind, name): a name that resolves to a let
        declaration (`lb`, `spkg::lb`), whose body is bound where it is called, or a class with parameters
        (written with `#(...)`, or a name that resolves to a generic class definition), whose methods are bound
        for the types of the call.
        """
        parts, untyped, paths, names = _parts(text, as_type)
        blocked: tuple[str, str] | None = next((("class", n) for n, generic in names if generic), None)
        try:
            bodies = list(self._canonical_bodies(module).values())
        except AdapterError:
            return parts, untyped, blocked, set()
        if blocked is None:
            for name, _ in names:
                for body in bodies:
                    kind = str(getattr(_lookup(body, name), "kind", "")).rsplit(".", 1)[-1]
                    sym = _lookup(body, name)
                    if kind == "GenericClassDef" or (kind == "LetDecl" and _let_holds_field(sym)):
                        blocked = ("let" if kind == "LetDecl" else "class", name)
                        break
                if blocked is not None:
                    break
        heads: set[str] = set()
        for head, path in paths:
            if head is None or self.unfollowed_path(module, path):
                parts.append(path)
                heads.add(path)
        return list(dict.fromkeys(parts)), untyped, blocked, heads

    def needs_field_check(self, module: str, text: str, as_type: bool = False) -> bool:
        """True when `text` has a part that only the compiler's own binding can follow (rule D40)."""
        parts, untyped, blocked, _ = self._needed(module, text, as_type)
        return bool(parts) or untyped or blocked is not None

    def blocked_name(self, module: str, text: str, as_type: bool = False) -> tuple[str, str] | None:
        """(`let` or `class`, its name) of a name in `text` that cannot be followed (rules D49, D52), or None."""
        return self._needed(module, text, as_type)[2]

    def reached_fields(
        self, module: str, text: str, as_type: bool = False
    ) -> tuple[dict[str, str], bool, list[tuple[str, bool]]]:
        """The fields of structs that `text` reaches in `module` and that a conditional directive holds.

        The answer is (field name -> directive, whether the compiler could bind every part, the parts it could
        not bind as (text, whether it is a path that the module cannot look up)). A second
        compilation of the same trees gets one more tree: a module with one port for each part of the text
        (see `_parts`), bound into `module` with `$bits(part)` as the connection (the size is integral
        whatever the value is), which the compiler binds in the scope of `module`. Every member access and every
        named value in the bound part gives its field or its symbol (through selects, conversions, calls and each
        step of a path); a pattern at the root gives every field of its type. A field is judged by the
        place of its own declaration. The fields of every elaborated instance of `module` count. Not bound:
        a pattern with no type, no probe instance of `module` was found, the probe has a parse error, or a
        part is bad (a name that only a wildcard import brings is not found from a bind). A call of a function
        of a hierarchical path (`top.u.fx()`, rule D60) is judged like a hierarchical value: each step of its
        path and the declaration of the function. A system call (`$bits`) is not judged.
        """
        parts, untyped, blocked, heads = self._needed(module, text, as_type)
        if untyped or blocked is not None:
            return {}, False, []
        if not parts:
            return {}, True, []
        sk, ek = pyslang.ast.SymbolKind, pyslang.ast.ExpressionKind
        built = self._probe_compilation(module, parts)
        if built is None:
            return {}, False, []
        probe, comp, path = built
        roots = [comp.getRoot()]
        found: dict[str, str] = {}
        seen = [0]
        ok = [True]
        lost: list[tuple[str, bool]] = []

        def count(body: Any, sym: Any) -> None:
            label = self._conditional(body, sym, True)  # its own place only: no import rule
            if label is not None:
                found.setdefault(str(sym.name), label)

        def steps(sym: Any, body: Any, whole: list[bool]) -> None:
            """D58: judge each instance and block on the hierarchical path of `sym`, each in the body that holds it.

            pyslang gives no list of the steps of a hierarchical reference (the expression has only `symbol`), so
            the steps are those of the path of the symbol it bound, each looked up again from the root. A step
            that cannot be looked up makes the part not typed.
            """
            names = str(sym.hierarchicalPath).split(".")
            holder = None
            for k in range(1, len(names)):
                step = _lookup(roots[0], ".".join(names[:k]))
                if step is None:
                    whole[0] = False
                    return
                if holder is not None:
                    count(holder, step)
                if step.kind == sk.Instance:
                    holder = step.body

        def see(e: Any, body: Any, whole: list[bool]) -> Any:
            if getattr(e, "bad", False):
                whole[0] = False
            elif getattr(e, "kind", None) == ek.MemberAccess:
                count(body, e.member)
            elif getattr(e, "kind", None) == ek.HierarchicalValue:
                steps(e.symbol, body, whole)
                count(body, e.symbol)  # D55: the place of its own declaration; plain names are the old check's
            elif getattr(e, "kind", None) == ek.NamedValue:
                count(body, e.symbol)
            elif (
                getattr(e, "kind", None) == ek.Call
                and not e.isSystemCall
                and isinstance(e.subroutine, pyslang.ast.SubroutineSymbol)
            ):  # D60: a called function judges its steps and its own place, as a hierarchical value does
                steps(e.subroutine, body, whole)
                count(body, e.subroutine)
            return pyslang.ast.VisitAction.Advance

        def look(inst: Any, body: Any) -> None:
            for part, pc in zip(parts, inst.portConnections, strict=False):
                e = pc.expression
                r = None if e is None or e.bad else _bits_argument(e)
                good = [r is not None and not r.bad]  # the visit skips an invalid expression
                if r is not None and good[0]:
                    e.visit(lambda x, body=body, good=good: see(x, body, good))
                    if "AssignmentPattern" in str(r.kind):
                        for field in _field_symbols(r.type):
                            count(body, field)
                if not good[0]:
                    ok[0] = False
                    lost.append((part, part in heads))

        try:
            # the visit skips an invalid expression inside a valid one, so an error in the probe counts too
            if self._probe_error(comp, path):
                ok[0] = False
            for top in comp.getRoot().topInstances:
                for inst, body in _probe_instances(top.body, top.body, module, probe):
                    seen[0] += 1
                    look(inst, body)
        except RuntimeError:
            return {}, False, []
        typed = ok[0] and seen[0] > 0
        roots.clear()
        del comp, built  # the symbols go before their compilation
        return found, typed, lost
