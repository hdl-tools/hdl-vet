"""The functions that load a design, read parameter names and sort an expression.

`check_expression` says whether a text reads as one expression of its own. `is_wiring` says whether an
expression is wiring or logic.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from pathlib import Path
from typing import Any

import pyslang

from hdl_vet.filelist import Filelist, read_filelist
from hdl_vet.slang_adapter.design import Design
from hdl_vet.slang_adapter.ifaces import Shape
from hdl_vet.slang_adapter.loading import LoadCache, _Entry, _Loader, _Shared, _Unsafe
from hdl_vet.slang_adapter.model import _param_kind
from hdl_vet.slang_adapter.records import AdapterError
from hdl_vet.slang_adapter.text import _items


def load(
    filelist: Path | Filelist,
    top: str | None = None,
    overrides: Mapping[Path, bytes] | None = None,
    base: Path | None = None,
    *,
    check_overrides: bool = True,
    cache: LoadCache | None = None,
    param_overrides: Mapping[str, str] | None = None,
    synthesis: bool = False,
) -> Design:
    """Load a design.

    `filelist` is a path (read now) or an already parsed `Filelist`. With
    `check_overrides`, an override for a file that is neither a source nor an
    included file is an error. `cache` carries what stays valid from one load
    of a session to the next (see LoadCache): file-system answers and parse trees.
    `param_overrides` gives values to parameters of `top` (like the tool option `-G`); it needs no `cache`.
    `synthesis` reads the design as Yosys does: `SYNTHESIS` defined and the text between translate_off and
    translate_on comments (and the other forms Yosys knows) skipped; it needs no `cache` either.
    """
    if param_overrides and (cache is not None or top is None):
        raise ValueError("param_overrides needs a top module and no cache")
    if synthesis and cache is not None:
        raise ValueError("synthesis needs no cache")
    fl = filelist if isinstance(filelist, Filelist) else read_filelist(filelist, base=base)
    if cache is None:
        ov = {Path(k).resolve(): bytes(v) for k, v in (overrides or {}).items()}
        # ADR-0011 D2
        use = LoadCache(reuse=False)
    else:
        cache.bind(fl)
        cache.bind_top(top)
        ov = {cache.resolved(Path(k)): bytes(v) for k, v in (overrides or {}).items()}
        use = cache

    shared = use._shared if use.reuse else None
    if shared is not None and (shared.unsafe or shared.grown() or not shared.headers_unchanged(ov, use)):
        shared = None  # not provably safe (or too big) to reuse: start over
    for _attempt in (0, 1):
        reused = shared is not None
        if shared is None:
            shared = _Shared(fl, top, param_overrides, synthesis)
            if use.reuse:
                use._shared = shared
        try:
            return _load(fl, top, ov, check_overrides, use, shared, strict=reused)
        except _Unsafe:
            shared = use._shared = None  # redo the load on a fresh state
        except BaseException as e:
            # ADR-0011 D3
            if shared.dirty or not isinstance(e, AdapterError):
                use._shared = None
                if reused and not isinstance(e, AdapterError):
                    shared = None  # the reused state may be why (slang remembers failed lookups)
                    continue
            raise
    raise AssertionError("a fresh state cannot be unsafe")  # pragma: no cover


def _load(
    fl: Filelist,
    top: str | None,
    ov: dict[Path, bytes],
    check_overrides: bool,
    cache: LoadCache,
    shared: _Shared,
    strict: bool = False,
) -> Design:
    loader = _Loader(fl, ov, shared, cache, strict)
    bag = shared.bag
    trees = []
    for src in fl.files:
        tree = loader.reusable(src)
        trees.append(tree if tree is not None else loader.tree(src, bag))
    _refuse_modules_in_checkers([(src, shared.entries[src]) for src in fl.files])
    if shared.initial is None:
        shared.initial = shared.nbuf
    used = shared.included(fl.files)
    for header in sorted(used & shared.bad.keys()):
        raise AdapterError(f"{header}: not valid UTF-8, refusing to load ({shared.bad[header]})")
    if check_overrides:
        for key in ov:
            if key not in fl.files and key not in used:
                raise AdapterError(f"{key}: override is neither a source nor an included file")

    comp = pyslang.ast.Compilation(bag)
    for tree in trees:
        comp.addSyntaxTree(tree)
    if top is not None and not comp.getRoot().topInstances:
        raise AdapterError(f"top module {top!r} not found")
    return Design(fl, loader, shared, dict(zip(fl.files, trees, strict=True)), comp, used)


_SK = pyslang.syntax.SyntaxKind
_MEMBERS = (pyslang.syntax.MemberSyntax, pyslang.syntax.ElseClauseSyntax, pyslang.syntax.CaseItemSyntax)
# Members that hold no declaration and no instance: the walk does not look inside them. Any other kind is entered.
_CLOSED = frozenset(
    (
        _SK.AlwaysBlock,
        _SK.AlwaysCombBlock,
        _SK.AlwaysFFBlock,
        _SK.AlwaysLatchBlock,
        _SK.InitialBlock,
        _SK.FinalBlock,
        _SK.ContinuousAssign,
        _SK.DataDeclaration,
        _SK.NetDeclaration,
        _SK.TypedefDeclaration,
        _SK.ParameterDeclarationStatement,
        _SK.PortDeclaration,
        _SK.FunctionDeclaration,
        _SK.TaskDeclaration,
        _SK.HierarchyInstantiation,
        _SK.CheckerInstantiation,
        _SK.PrimitiveInstantiation,
        _SK.UdpDeclaration,
    )
)
_DEFINITIONS = frozenset((_SK.ModuleDeclaration, _SK.InterfaceDeclaration, _SK.ProgramDeclaration))


def _declarations(root: Any) -> list[tuple[Any, str | None]]:
    """The members of a tree, also inside generate constructs, each with the checker around it (or None).

    Statements and expressions are not entered, so this stays cheap on a large design, and the loop has no
    recursion to run out of.
    """
    found: list[tuple[Any, str | None]] = []
    stack: list[tuple[Any, str | None]] = [(root, None)]
    while stack:
        node, checker = stack.pop()
        found.append((node, checker))
        kind = node.kind
        if kind in _CLOSED:
            continue
        if kind == _SK.CheckerDeclaration:
            checker = node.name.valueText
        for i in range(len(node)):
            child = node[i]
            if isinstance(child, _MEMBERS):
                stack.append((child, checker))
    return found


def _scan(root: Any) -> tuple[set[str], set[str], list[tuple[str, str]]]:
    """Of one tree: the names of the definitions that are no checkers, the names of the checkers, and each
    instance in a checker as (checker, type)."""
    definitions: set[str] = set()
    checkers: set[str] = set()
    uses: list[tuple[str, str]] = []
    for node, checker in _declarations(root):
        kind = node.kind
        if kind in _DEFINITIONS:
            definitions.add(node.header.name.valueText)
        elif kind == _SK.UdpDeclaration:
            definitions.add(node.name.valueText)
        elif kind == _SK.CheckerDeclaration:
            checkers.add(node.name.valueText)
        elif checker is not None and kind == _SK.HierarchyInstantiation:
            uses.append((checker, node.type.valueText))
        elif checker is not None and kind == _SK.CheckerInstantiation:  # named with a scope, `p::c`
            name = node.type
            uses.append((checker, getattr(name, "right", name).identifier.valueText))
    return definitions, checkers, uses


def _refuse_modules_in_checkers(sources: Sequence[tuple[Path, _Entry]]) -> None:
    """Refuse a checker that instantiates anything but a checker (#61).

    slang dies while it elaborates one when a `bind` is in the design, and hdl-vet adds a `bind` when it probes
    a width. So this runs before a Compilation sees the trees. The scan of a tree is kept with the tree.
    """
    for _, entry in sources:
        if entry.scan is None:
            entry.scan = _scan(entry.tree.root)
    scans = [(path, entry.scan) for path, entry in sources]
    definitions = set().union(*(s[0] for _, s in scans))
    # a name that a definition has too can mean the definition where the instance stands
    checkers = set().union(*(s[1] for _, s in scans)) - definitions
    for path, (_, _, uses) in scans:
        for checker, kind in uses:
            if kind not in checkers:
                raise AdapterError(
                    f"{path}: the checker {checker!r} instantiates {kind!r}, which is not a checker "
                    f"or is also the name of a module, interface, program or primitive; "
                    f"hdl-vet refuses it because slang crashes on it"
                )


def is_atom(text: str) -> bool:
    """True when `text` is one name, one name with scopes in front, or one number; False for anything else.

    Decided from the syntax tree of the text. A text that does not parse, a comment and an escaped name are False.
    """
    if check_expression(text) is not None or text.strip().startswith("\\"):
        return False
    tree = pyslang.syntax.SyntaxTree.fromText(f"module _p;\nassign _x = _e ? {text} : _k;\nendmodule\n")
    root: Any = tree.root
    kind = next(iter(next(iter(root.members)).assignments)).right.left.kind
    sk = pyslang.syntax.SyntaxKind
    return kind in (sk.IdentifierName, sk.ScopedName, sk.IntegerLiteralExpression, sk.IntegerVectorExpression)


MAX_DEPTH = 200
DEEP = f"nested deeper than {MAX_DEPTH} levels"
_EXPR = "module _p;\nassign _x = _e ? {} : _k;\nendmodule\n"
_RANGE = "module _p;\nwire {} _x;\nendmodule\n"
_TYPE = "module _p;\n{} _v;\nendmodule\n"


def _deeper(tree: Any, limit: int) -> bool:
    """True when some path of the tree, counted from its root, has more than `limit` syntax nodes (tokens do not).

    The walk is a loop with a stack, not a recursion, and stops at the first node that is too deep. Nothing
    of pyslang that walks the whole tree (`visit`, `str`) may run before it: they end the process when deep.
    """
    syntax_node = pyslang.syntax.SyntaxNode
    stack = [(tree.root, 1)]
    while stack:
        node, depth = stack.pop()
        if depth > limit:
            return True
        for i in range(len(node)):
            child = node[i]
            if isinstance(child, syntax_node):
                stack.append((child, depth + 1))
    return False


def _parse(wrapped: str) -> Any | None:
    """The tree of `wrapped`, or None when the parser of pyslang gives up on the nesting (it throws a RuntimeError)."""
    try:
        return pyslang.syntax.SyntaxTree.fromText(wrapped)
    except RuntimeError:
        return None


def _levels_above(wrapper: str) -> int:
    """How many levels of the wrapper stand above a text put into it (measured with a chain of 20 names)."""
    tree = _parse(wrapper.format(" | ".join(["a"] * 20)))
    if tree is None:  # pragma: no cover
        raise AdapterError("the wrapper of a text cannot be parsed")
    top = 0
    while _deeper(tree, top):
        top += 1
    return top - 20


_ABOVE_EXPR = _levels_above(_EXPR)
_ABOVE_ERROR = 3  # a text with a parse error may leave its place: it sits at the level 4 at the shallowest
_ABOVE_DECL = 2  # the unit and the module: a declaration is the level 1 of a range or a type


def _over(tree: Any, above: int) -> bool:
    """True when the tree is deeper than MAX_DEPTH past `above` (a tree with a diagnostic: past `_ABOVE_ERROR`)."""
    return _deeper(tree, MAX_DEPTH + above) or (
        above > _ABOVE_ERROR and bool(list(tree.diagnostics)) and _deeper(tree, MAX_DEPTH + _ABOVE_ERROR)
    )


def _directive(tree: Any) -> bool:
    """True when a compiler directive (not the use of a macro) stands in the tree, read from token trivia.

    A macro use is a node that hangs in the trivia of the next token; its own name is its first token, and any
    other token of the kind Directive in it (the `define` inside its arguments) is a directive.
    """
    sk, syntax_node, token = pyslang.syntax.SyntaxKind, pyslang.syntax.SyntaxNode, pyslang.parsing.Token
    stack = [tree.root]
    while stack:
        node = stack.pop()
        usage = node.kind == sk.MacroUsage
        for i in range(len(node)):
            child = node[i]
            if isinstance(child, syntax_node):
                stack.append(child)
            elif isinstance(child, token):
                if child.kind == pyslang.parsing.TokenKind.Directive and not (usage and i == 0):
                    return True
                for t in child.trivia:
                    syn = t.syntax() if t.kind == pyslang.parsing.TriviaKind.Directive else None
                    if syn is not None:
                        if syn.kind != sk.MacroUsage:
                            return True
                        stack.append(syn)
    return False


DIRECTIVE = "not allowed: it has a compiler directive"


def unfit(text: str, in_range: bool = False, as_type: bool = False) -> str | None:
    """The reason a text must be refused before anything else reads it, or None: DEEP or DIRECTIVE.

    The text is read as an expression, or as a range in brackets (`in_range`) or a type (`as_type`), which are
    counted from the declaration that wraps them. Every part of the parsed wrapper is measured, so a text that
    leaves its place is judged too. A text that the parser cannot take for its nesting is too deep. A compiler
    directive is found in the trivia of the tokens; the use of a macro is not one.
    """
    wrap, above = (_RANGE, _ABOVE_DECL) if in_range else (_TYPE, _ABOVE_DECL) if as_type else (_EXPR, _ABOVE_EXPR)
    tree = _parse(wrap.format(text))
    if tree is None or _over(tree, above):
        return DEEP
    return DIRECTIVE if _directive(tree) else None


def check_expression(text: str) -> str | None:
    """None when `text` reads as ONE expression of its own, else the reason it does not.

    The text is put into `assign x = e ? TEXT : k;` and parsed. It must parse without a diagnostic as one
    assignment whose then-branch is the whole text. A comment is refused too. A text nested deeper than
    MAX_DEPTH levels (or past the limit of the parser) is refused first, before any walk of its tree.
    """
    if "//" in text or "/*" in text:
        return "it has a comment"
    tree = _parse(_EXPR.format(text))
    if tree is None or _over(tree, _ABOVE_EXPR):
        return f"it is {DEEP}"
    if _directive(tree):
        return "it has a compiler directive"
    reason = "it cannot be read as one expression"
    if list(tree.diagnostics):
        return reason
    root: Any = tree.root
    members = list(root.members)
    assigns = list(members[0].assignments) if len(members) == 1 else []
    if len(assigns) != 1:
        return reason
    expr = assigns[0].right
    if expr.kind != pyslang.syntax.SyntaxKind.ConditionalExpression:
        return reason
    if str(expr.left).strip() != text.strip() or str(expr.right).strip() != "_k":
        return reason
    return None


_LITERALS = frozenset({_SK.IntegerLiteralExpression, _SK.IntegerVectorExpression, _SK.UnbasedUnsizedLiteralExpression})
_ARITHMETIC = frozenset(
    {
        _SK.AddExpression,
        _SK.SubtractExpression,
        _SK.MultiplyExpression,
        _SK.DivideExpression,
        _SK.ModExpression,
        _SK.UnaryMinusExpression,
        _SK.UnaryPlusExpression,
        _SK.LogicalShiftLeftExpression,
        _SK.LogicalShiftRightExpression,
    }
)
_RANGES = (_SK.SimpleRangeSelect, _SK.AscendingRangeSelect, _SK.DescendingRangeSelect)


def _constant(node: Any, names: frozenset[str]) -> bool:
    """True when `node` is made of literals, the `names`, parentheses and plain arithmetic."""
    kind = node.kind
    if kind in _LITERALS:
        return True
    if kind == _SK.IdentifierName:
        return str(node.identifier.valueText) in names
    if kind == _SK.ParenthesizedExpression:
        return _constant(node.expression, names)
    if kind in _ARITHMETIC:
        parts = [node.operand] if hasattr(node, "operand") else [node.left, node.right]
        return all(_constant(n, names) for n in parts)
    return False


def _wiring(node: Any, names: frozenset[str], known: frozenset[str] | None) -> bool:
    kind = node.kind
    if kind in _LITERALS:
        return True
    if kind == _SK.IdentifierName:
        return known is None or str(node.identifier.valueText) in known
    if kind == _SK.ParenthesizedExpression:
        return _wiring(node.expression, names, known)
    if kind == _SK.ConcatenationExpression:
        return all(_wiring(e, names, known) for e in _items(node.expressions))
    if kind == _SK.MultipleConcatenationExpression:
        return _constant(node.expression, names) and _wiring(node.concatenation, names, known)
    if kind == _SK.IdentifierSelectName:
        if known is not None and str(node.identifier.valueText) not in known:
            return False
        for select in node.selectors:
            part = select.selector
            if part is None:
                return False
            if part.kind == _SK.BitSelect:
                bounds = [part.expr]
            elif part.kind in _RANGES:
                bounds = [part.left, part.right]
            else:
                return False
            if not all(_constant(b, names) for b in bounds):
                return False
        return True
    return False  # anything the reader cannot sort is logic


def is_wiring(text: str, constants: Collection[str] = (), known: Collection[str] | None = None) -> bool:
    """True when the expression `text` is wiring only: names, literals, selects, concatenations, replications.

    A select bound and a replication count may be built of literals and `constants` (the parameters of the
    module). A select with any other index is a mux, so it is logic. False for all else, and for a text that
    is not one expression. Read from the syntax tree. With `known` (the nets, variables, ports and parameters
    that the module resolves), a name outside it is logic: it may be a `let`, which is a call.
    """
    tree = pyslang.syntax.SyntaxTree.fromText(f"module _p;\nassign _x = {text};\nendmodule\n")
    if list(tree.diagnostics):
        return False
    root: Any = tree.root
    members = list(root.members)
    assigns = list(members[0].assignments) if len(members) == 1 and hasattr(members[0], "assignments") else []
    if len(assigns) != 1 or str(assigns[0].right).strip() != text.strip():
        return False
    return _wiring(assigns[0].right, frozenset(constants), None if known is None else frozenset(known))


def value_identifiers(text: str) -> frozenset[str]:
    """Every name that the expression `text` writes, each name of a select or a path included.

    `top.u_o.t` gives `t`, `top` and `u_o`. Read from the syntax tree, not from the text.
    An escaped name is given without its backslash.
    """
    tree = pyslang.syntax.SyntaxTree.fromText(f"module _p;\nassign _x = _e ? {text} : _k;\nendmodule\n")
    kinds = (pyslang.syntax.SyntaxKind.IdentifierName, pyslang.syntax.SyntaxKind.IdentifierSelectName)
    found: set[str] = set()

    def visit(node: Any) -> None:
        if getattr(node, "kind", None) in kinds:
            found.add(str(node.identifier.valueText))

    tree.root.visit(visit)
    return frozenset(found - {"_x", "_e", "_k"})


def value_head_identifiers(text: str) -> frozenset[str]:
    """The names that the expression `text` reads in this scope: the first name of each path, not the rest.

    `top.u_o.t` gives `top`; `t[i]` gives `t` and `i`. A name on the right of a `.` belongs to
    another scope. Its own select indexes are still read. Same syntax tree as `value_identifiers`.
    """
    tree = pyslang.syntax.SyntaxTree.fromText(f"module _p;\nassign _x = _e ? {text} : _k;\nendmodule\n")
    kinds = (pyslang.syntax.SyntaxKind.IdentifierName, pyslang.syntax.SyntaxKind.IdentifierSelectName)
    nodes: list[Any] = []
    tree.root.visit(
        lambda n: (
            nodes.append(n) if getattr(n, "kind", None) in (*kinds, pyslang.syntax.SyntaxKind.ScopedName) else None
        )
    )
    tails = {n.right.sourceRange.start.offset for n in nodes if n.kind == pyslang.syntax.SyntaxKind.ScopedName}
    found = {str(n.identifier.valueText) for n in nodes if n.kind in kinds and n.sourceRange.start.offset not in tails}
    return frozenset(found - {"_x", "_e", "_k"})


def value_member_paths(text: str) -> dict[str, frozenset[str] | None]:
    """For each head of `value_head_identifiers`: the members that `text` reads through it.

    None for a head that is written any other way than `<head>.<member>`, with selects after the member: a bare
    name, a select on the head, a second `.`, `::`.
    """
    tree = pyslang.syntax.SyntaxTree.fromText(f"module _p;\nassign _x = _e ? {text} : _k;\nendmodule\n")
    kind = pyslang.syntax.SyntaxKind
    names = (kind.IdentifierName, kind.IdentifierSelectName)
    nodes: list[Any] = []
    tree.root.visit(lambda n: nodes.append(n) if getattr(n, "kind", None) in (*names, kind.ScopedName) else None)
    tails = {n.right.sourceRange.start.offset for n in nodes if n.kind == kind.ScopedName}
    found: dict[str, set[str] | None] = {}
    for node in nodes:
        if node.kind not in names or node.sourceRange.start.offset in tails:
            continue
        head, path = str(node.identifier.valueText), node.parent
        members = found.setdefault(head, set())
        if (
            members is not None
            and node.kind == kind.IdentifierName
            and path.kind == kind.ScopedName
            and path.separator.kind == pyslang.parsing.TokenKind.Dot
            and path.right.kind in names
            and path.parent.kind not in (kind.ScopedName, kind.MemberAccessExpression)
        ):
            members.add(str(path.right.identifier.valueText))
        else:
            found[head] = None
    return {h: None if m is None else frozenset(m) for h, m in found.items() if h not in ("_x", "_e", "_k")}


def has_unrooted_path(text: str) -> bool:
    """True when a path of the expression `text` does not start at a plain identifier: `$root.a`, `$unit::a`, `p::a`.

    `value_head_identifiers` has no name of this scope for such a path, so the loop walk would not see what it reads.
    """
    tree = pyslang.syntax.SyntaxTree.fromText(f"module _p;\nassign _x = _e ? {text} : _k;\nendmodule\n")
    kind = pyslang.syntax.SyntaxKind
    starts = (kind.IdentifierName, kind.IdentifierSelectName, kind.ScopedName)
    roots = (kind.RootScope, kind.UnitScope, kind.LocalScope, kind.ThisHandle, kind.SuperHandle, kind.ClassName)
    found: list[bool] = []

    def visit(n: Any) -> None:
        what = getattr(n, "kind", None)
        if what in roots or (
            what == kind.ScopedName and (n.separator.kind != pyslang.parsing.TokenKind.Dot or n.left.kind not in starts)
        ):
            found.append(True)

    tree.root.visit(visit)
    return bool(found)


def parameter_names(
    files: Sequence[Path | str],
    incdirs: Sequence[Path | str],
    defines: Mapping[str, str | None],
    module: str,
) -> frozenset[str]:
    """Names of the parameters of `module` that an instance (or a tool option) can override.

    A `localparam` and a type parameter are not in the answer. Raises AdapterError when the
    design cannot be loaded or has no such module.
    """
    paths = [Path(f).resolve() for f in files]
    root = paths[0].parent if paths else Path.cwd()
    listing = Filelist(paths, [Path(d).resolve() for d in incdirs], dict(defines), root)
    design = load(listing, module)
    found = design._comp.tryGetDefinition(module, design._comp.getRoot()).definition
    if found is None or found.syntax is None:
        raise AdapterError(f"module {module!r} not found")
    # The syntax is read as it is, also where an `include` brought a declaration in: only the names count here.
    header = found.syntax.header
    declarations = []
    if header.parameters is not None:
        declarations = list(_items(header.parameters.declarations))
    else:  # without a parameter port list, the parameters of the body can be overridden
        declarations = [
            m.parameter
            for m in _items(found.syntax.members)
            if m.kind == pyslang.syntax.SyntaxKind.ParameterDeclarationStatement
        ]
    return frozenset(
        d.name.valueText for decl in declarations if _param_kind(decl) == "value" for d in _items(decl.declarators)
    )


def instance_parameters(
    files: Sequence[Path | str],
    incdirs: Sequence[Path | str],
    defines: Mapping[str, str | None],
    module: str,
    params: Mapping[str, str],
    names: frozenset[str],
) -> dict[str, dict[str, str]]:
    """The parameter values of each instance of a module of `names` below `module`, by hierarchical path.

    `params` gives values to the parameters of `module`, as the tool option `-G` does. Raises AdapterError
    when the design cannot be loaded.
    """
    paths = [Path(f).resolve() for f in files]
    root = paths[0].parent if paths else Path.cwd()
    listing = Filelist(paths, [Path(d).resolve() for d in incdirs], dict(defines), root)
    return load(listing, module, param_overrides=params).parameters_of(names)


def interface_shapes(
    files: Sequence[Path | str],
    incdirs: Sequence[Path | str],
    defines: Mapping[str, str | None],
    top: str,
    module: str,
    synthesis: bool = False,
) -> list[Shape | str]:
    """The `Design.iface_shapes` of each instance of `module` when `top` is the top."""
    paths = [Path(f).resolve() for f in files]
    root = paths[0].parent if paths else Path.cwd()
    listing = Filelist(paths, [Path(d).resolve() for d in incdirs], dict(defines), root)
    return list(load(listing, top, synthesis=synthesis).iface_shapes(module).values())
