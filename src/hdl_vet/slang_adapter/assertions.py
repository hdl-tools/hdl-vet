"""The assertions and covergroups of a design, for the equivalence check.

The reader of Yosys drops the action of an assertion, and the check does not see what a call in one writes
(#263). It refuses the concurrent ones, unless they are left out (#50).
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pyslang

from hdl_vet.slang_adapter.design import Design

# The only tasks that an action statement may call: they print or end a simulation and write no logic.
_PRINT = frozenset(
    f"${stem}{radix}"
    for stem in ("display", "write", "strobe", "monitor", "fdisplay", "fwrite", "fstrobe", "fmonitor")
    for radix in ("", "b", "o", "h")
) | {"$error", "$warning", "$info", "$fatal", "$finish", "$stop"}
# The system functions that only return a value, by their exact name. Any other one may write (`$sformat`,
# `$cast`, `$sscanf`, `$value$plusargs`, a tool's own), so it is not on this list.
_PURE_NAMES = """
    sformatf time stime realtime clog2 bits size left right low high increment dimensions unpacked_dimensions
    signed unsigned countones countbits onehot onehot0 isunknown sampled past rose fell stable changed itor rtoi
    realtobits bitstoreal shortrealtobits bitstoshortreal typename ln log10 exp sqrt pow floor ceil sin cos tan
    asin acos atan atan2 hypot sinh cosh tanh asinh acosh atanh
    test$plusargs
"""
_PURE = frozenset(f"${name}" for name in _PURE_NAMES.split())
# what `blank_assertions` takes out, with how its text starts and ends (else the offsets are not those of the file)
_BLANK = {
    "ConcurrentAssertionStatementSyntax": rb"(?s)(\w+\s*:\s*)?(assert|assume|cover|restrict)\b[^`]*(;|\bend)",
    "PropertyDeclarationSyntax": rb"(?s)property\b[^`]*\bendproperty(\s*:\s*\w+)?",
    "SequenceDeclarationSyntax": rb"(?s)sequence\b[^`]*\bendsequence(\s*:\s*\w+)?",
}
_PLAIN = frozenset({"EmptyStatementSyntax", "BlockStatementSyntax", "ExpressionStatementSyntax"})
_STATEMENTS = frozenset({"ConcurrentAssertionStatementSyntax", "ImmediateAssertionStatementSyntax"})
# the other declarations that are read as an assertion is
_DECLARED = frozenset({"DefaultDisableDeclarationSyntax", "CovergroupDeclarationSyntax"})
# the declarations that an assertion reads by name
_NAMED = frozenset({"PropertyDeclarationSyntax", "SequenceDeclarationSyntax", "LetDeclarationSyntax"})


@dataclass
class Assertions:
    keep: bool = False  # something in or around an assertion can write, or gets no note: leave nothing out
    concurrent: bool = False  # there is something that the reader of Yosys refuses
    # file -> where it declares sequences: the reader refuses one in a module also when told to ignore it
    sequences: dict[Path, set[int]] = field(default_factory=dict)
    # module -> the text of each assertion of it, and of what they use by name (SA7)
    texts: dict[str, list[str]] = field(default_factory=dict)


def _nodes(root: Any) -> list[Any]:
    found: list[Any] = []
    root.visit(lambda n: None if isinstance(n, pyslang.parsing.Token) else found.append(n))
    return found


def _text(node: Any) -> str:
    words: list[str] = []
    node.visit(lambda n: words.append(n.rawText) if isinstance(n, pyslang.parsing.Token) else None)
    return " ".join(words)


def _callee(node: Any) -> str:
    """The name that `node` calls, or "". A system call is one system name: `$unit::f` and `$root.top.f` call
    user functions, and are given a name that is in no list here (AA3)."""
    if type(node).__name__ != "InvocationExpressionSyntax":
        return ""
    name = _text(node.left)
    return name if type(node.left).__name__ == "SystemNameSyntax" or not name.startswith("$") else f"user {name}"


def _action_writes(action: Any) -> bool:
    """True when an action block does anything but call the tasks of `_PRINT`."""
    for node in _nodes(action):
        name, kind = type(node).__name__, str(node.kind)
        if name.endswith("StatementSyntax"):
            if name not in _PLAIN:
                return True
            if name == "ExpressionStatementSyntax" and (_callee(node.expr) or _text(node.expr)) not in _PRINT:
                return True
        elif "Assignment" in kind or "crement" in kind:
            return True
        else:
            call = _callee(node)
            if call and call not in _PRINT | _PURE:
                return True
    return False


def _is_module(node: Any) -> bool:
    return str(node.kind).endswith(".ModuleDeclaration")


def _outside(root: Any) -> list[Any]:
    """The nodes of `root` that are in no module. By a walk of its own: a set of `id`s of nodes would not hold,
    as the wrapper of a node is made anew by each visit and an `id` is free again when it dies."""
    found: list[Any] = []
    todo = [root]
    while todo:
        node = todo.pop()
        if not isinstance(node, pyslang.syntax.SyntaxNode) or _is_module(node):
            continue
        found.append(node)
        todo.extend(reversed(list(node)))
    return found


# what a function that only returns a value does not hold: events, timing, `force`, objects, broken code
_EFFECTS = frozenset(
    {"EventTrigger", "ProceduralAssign", "ProceduralDeassign", "Wait", "WaitFork", "WaitOrder", "Timed", "Disable"}
    | {"DisableFork", "NewClass", "NewCovergroup", "Invalid"}
)


def _at(prototype: Any) -> tuple[int, int]:
    start = prototype.name.sourceRange.start
    return start.buffer.id, start.offset


def _calls_of_pure(function: Any) -> set[tuple[int, int]] | None:
    """The user functions that `function` calls, when it writes only its own automatic variables and its result
    (AA8). None when it does anything else, the calls aside.

    A function that is not `automatic` keeps its arguments and result from call to call: it may write neither.
    So one that only reads them and returns counts as writing nothing."""
    syntax = function.syntax
    if type(syntax).__name__ != "FunctionDeclarationSyntax" or int(getattr(function.flags, "value", function.flags)):
        return None  # DPI, a built-in, a class method with qualifiers
    if function.subroutineKind.name != "Function":
        return None
    if any(a.direction.name != "In" for a in function.arguments):
        return None
    span = syntax.sourceRange
    calls: set[tuple[int, int]] = set()
    pure = True

    def own(target: Any) -> bool:
        kind = target.kind.name
        if kind in ("ElementSelect", "RangeSelect", "MemberAccess"):
            return own(target.value)
        if kind == "Concatenation":
            return all(own(part) for part in target.operands)
        if kind != "NamedValue":
            return False
        symbol = target.symbol
        static = symbol.lifetime.name != "Automatic"
        if static or (function.defaultLifetime.name != "Automatic" and symbol.name == function.name):
            return False
        at = symbol.location
        return bool(at.buffer == span.start.buffer and span.start.offset <= at.offset < span.end.offset)

    def see(node: Any) -> None:
        nonlocal pure
        kind = getattr(getattr(node, "kind", None), "name", "")
        if kind in _EFFECTS:
            pure = False
        elif kind == "VariableDeclaration":
            pure &= node.symbol.lifetime.name == "Automatic"
            if node.symbol.initializer is not None:
                node.symbol.initializer.visit(see)
        elif kind == "Assignment":
            pure &= own(node.left)
        elif kind == "UnaryOp" and node.op.name.endswith("crement"):
            pure &= own(node.operand)
        elif kind == "Call":
            if node.isSystemCall:
                pure &= node.subroutineName in _PRINT | _PURE
            elif node.subroutine.syntax is None or type(node.subroutine.syntax).__name__ != "FunctionDeclarationSyntax":
                pure = False
            else:
                calls.add(_at(node.subroutine.syntax.prototype))

    function.body.visit(see)
    for argument in function.arguments:  # a default is evaluated at each call that leaves it out (AA10)
        if argument.defaultValue is not None:
            argument.defaultValue.visit(see)
    return calls if pure else None


def _pure_functions(design: Design) -> set[tuple[int, int]]:
    """Where the functions are declared that only return a value, as every elaboration of them reads (AA8)."""
    found: list[Any] = []
    comp = design._comp
    for scope in (comp.getRoot(), *comp.getPackages(), *comp.getCompilationUnits()):
        scope.visit(lambda s: found.append(s) if type(s).__name__ == "SubroutineSymbol" else None)
    calls: dict[tuple[int, int], set[tuple[int, int]]] = {}
    impure = set()
    for function in found:
        if type(function.syntax).__name__ != "FunctionDeclarationSyntax":
            continue
        key, called = _at(function.syntax.prototype), _calls_of_pure(function)
        if called is None:
            impure.add(key)
        else:
            calls.setdefault(key, set()).update(called)
    pure = set(calls) - impure
    while unsure := {key for key in pure if not calls[key] <= pure}:
        pure -= unsure
    return pure


# the built-in methods that only return a value, and those that change their object or write an argument
_VALUE_METHODS = frozenset(
    {"size", "num", "exists", "sum", "product", "and", "or", "xor", "min", "max", "len", "substr", "toupper"}
    | {"tolower", "name", "atoi", "atohex", "atooct", "atobin", "atoreal", "getc", "compare", "icompare"}
    | {"find", "find_index", "find_first", "find_first_index", "find_last", "find_last_index"}
    | {"unique", "unique_index"}
)
_WRITING_METHODS = frozenset(
    {"delete", "insert", "pop_front", "pop_back", "push_front", "push_back", "shuffle", "sort", "rsort"}
    | {"reverse", "randomize"}
)


def _dotted(node: Any) -> bool:
    """True for `a.b`: a member or a hierarchical name, not `p::b`."""
    name = type(node).__name__
    return name == "MemberAccessExpressionSyntax" or (name == "ScopedNameSyntax" and node.separator.valueText == ".")


def _expression_writes(node: Any, functions: set[str], instances: set[str]) -> bool:
    """True when `node` writes, or may call a subroutine that writes or a system function not in `_PRINT | _PURE`
    (AA7, AA8). `functions` are the names of the functions and tasks that may write.

    Such a name is a call, also without parentheses and also when a sequence has the name too. Any other called
    name must be in `instances`: a sequence, a property, a `let`, or a function that only returns a value.
    A call of `a.b` is none of these: only a method of `_VALUE_METHODS` does not count (AA9).
    """
    options: set[tuple[int, int, int]] = set()  # `option.weight = 2` sets the covergroup, not the design
    for part in _nodes(node):
        name, kind = type(part).__name__, str(part.kind)
        if name == "CoverageOptionSyntax" and _text(part).split()[0] in ("option", "type_option"):
            options.update(
                (n.sourceRange.start.buffer.id, n.sourceRange.start.offset, n.sourceRange.end.offset)
                for n in _nodes(part)
                if str(n.kind).endswith("AssignmentExpression") and _text(n).split()[0] in ("option", "type_option")
            )
        if _dotted(part) and _last_name(part) in _WRITING_METHODS:  # with or without parentheses
            return True
        if kind.endswith("AssignmentExpression") and (
            (part.sourceRange.start.buffer.id, part.sourceRange.start.offset, part.sourceRange.end.offset) in options
        ):
            continue
        if kind.endswith("AssignmentExpression") or kind.endswith("crementExpression"):
            return True
        if name == "SystemNameSyntax" and _text(part) not in _PRINT | _PURE:
            return True
        if name in ("IdentifierNameSyntax", "IdentifierSelectNameSyntax") and part.identifier.valueText in functions:
            return True
        if name == "MemberAccessExpressionSyntax" and part.name.valueText in functions:
            return True
        called = name == "InvocationExpressionSyntax" and type(part.left).__name__ != "SystemNameSyntax"
        if called and _last_name(part.left) not in (_VALUE_METHODS if _dotted(part.left) else instances):
            return True
    return False


def _last_name(node: Any) -> str:
    """The last identifier of `node`: `f` of `$unit::f`, `a.f` and `f`."""
    words: list[str] = []
    node.visit(lambda n: words.append(n.valueText) if isinstance(n, pyslang.parsing.Token) else None)
    return words[-1] if words else ""


def _declared(node: Any) -> str:
    """The name of a property, a sequence or a `let`."""
    return str((node.identifier if type(node).__name__ == "LetDeclarationSyntax" else node.name).valueText)


def _units(design: Design) -> Iterator[tuple[str, list[Any]]]:
    """The nodes of each module of each tree; "" for what is outside every module (a package, an interface, a file)."""
    for tree in design._trees.values():
        yield from ((u.header.name.valueText, _nodes(u)) for u in _nodes(tree.root) if _is_module(u))
        yield "", _outside(tree.root)


def acting_assertions(design: Design) -> dict[str, tuple[Path, int]]:
    """For each module with an assertion (`expect` too) or a covergroup that may write: the file and line of the
    first one.

    The key "" is for one outside a module (a package, an interface, a file), which any module can use.
    Read from the syntax, the included files and the text of macros too.
    """
    found: dict[str, tuple[Path, int]] = {}
    every = [node for tree in design._trees.values() for node in _nodes(tree.root)]
    pure = _pure_functions(design)
    prototypes = [n for n in every if type(n).__name__ == "FunctionPrototypeSyntax"]
    functions = {_last_name(n.name) for n in prototypes if _at(n) not in pure}  # DPI and class methods too
    instances = {_declared(n) for n in every if type(n).__name__ in _NAMED}
    instances |= {_last_name(n.name) for n in prototypes} - functions
    groups = {n.name.valueText for n in every if type(n).__name__ == "CovergroupDeclarationSyntax"}
    for tree in design._trees.values():
        units = [n for n in _nodes(tree.root) if _is_module(n)]
        for module, nodes in [*((u.header.name.valueText, _nodes(u)) for u in units), ("", _outside(tree.root))]:
            for node in nodes:
                name = type(node).__name__
                if module in found:
                    continue
                # `cg i = new(...)`: the arguments of a covergroup are read as its body is
                made = name == "DataDeclarationSyntax" and _last_name(node.type) in groups
                if made or name in _STATEMENTS | _NAMED | _DECLARED:
                    read = node
                elif name == "InvocationExpressionSyntax" and _dotted(node.left) and _last_name(node.left) == "sample":
                    read = node.arguments  # what a covergroup samples
                else:
                    continue
                if read is None:
                    continue
                if (name in _STATEMENTS and _action_writes(node.action)) or _expression_writes(
                    read, functions, instances
                ):
                    at = design._original(node.sourceRange.start)
                    path = design._buffer_path(at.buffer) or Path("?")
                    found[module] = (path, design._sm.getLineNumber(at))
    return found


def assertions(design: Design) -> Assertions:
    """What the trees of `design` hold, the included files too. Read from the syntax, not from the elaboration."""
    # `acting_assertions` alone says what writes (SA3, SA5, AA7): a write anywhere keeps everything in
    found = Assertions(keep=bool(acting_assertions(design)))
    declared: dict[str, list[Any]] = {}  # the lets, functions, properties and sequences by name
    reads: dict[str, set[str]] = {}  # module -> the names that its assertions read
    defaults: dict[str, list[str]] = {}
    params: dict[tuple[str, str], list[Any]] = {}  # (module, name) -> its parameter declaration (SA10)
    for module, nodes in _units(design):
        for node in nodes:
            name, kind = type(node).__name__, str(node.kind).rpartition(".")[2]
            if name in ("ParameterDeclarationSyntax", "TypeParameterDeclarationSyntax"):
                for declarator in node.declarators:
                    params.setdefault((module, declarator.name.valueText), []).append(node)
            if name in _NAMED:
                declared.setdefault(_declared(node), []).append(node)
            elif name == "FunctionDeclarationSyntax":
                declared.setdefault(_last_name(node.prototype.name), []).append(node)
            elif name in ("DefaultDisableDeclarationSyntax", "DefaultClockingReferenceSyntax") or (
                name == "ClockingDeclarationSyntax" and _text(node).startswith("default ")
            ):
                defaults.setdefault(module, []).append(_text(node))
                reads.setdefault(module, set()).update(_words(node))
            if name == "CheckerDeclarationSyntax" or kind == "ExpectPropertyStatement":
                found.keep = True  # not blanked, and a checker's arguments are not read
            if name not in _STATEMENTS | {"PropertyDeclarationSyntax", "SequenceDeclarationSyntax"}:
                continue
            found.concurrent |= name != "ImmediateAssertionStatementSyntax"
            if name == "SequenceDeclarationSyntax":
                at = design._original(node.sourceRange.start)
                path = design._buffer_path(at.buffer) or Path("?")
                found.sequences.setdefault(path, set()).add(at.offset)
            found.texts.setdefault(module, []).append(_text(node))
            reads.setdefault(module, set()).update(_words(node))
            found.keep |= not module  # SA6: outside every module a change would get no note
    for module, texts in found.texts.items():
        seen: set[str] = set()
        todo = list(reads[module])
        used: list[str] = defaults.get(module, [])
        while todo:
            word = todo.pop()
            if word not in seen:
                seen.add(word)
                for node in declared.get(word, []) + params.get((module, word), []):
                    used.append(_text(node))
                    todo.extend(_words(node))
        texts.extend(sorted(used))
    return found


def _words(node: Any) -> set[str]:
    """The identifiers that `node` holds."""
    words: set[str] = set()
    node.visit(lambda n: words.add(n.valueText) if isinstance(n, pyslang.parsing.Token) else None)
    return words


def blank_assertions(data: bytes) -> tuple[bytes, int]:
    """`data` with its concurrent assertions, properties and sequences as blanks, the lines as they were, and the
    number of sequence declarations that are blank now.

    For a copy that only Yosys reads, after `assertions` said that none of them writes. A file that does not parse
    by itself stays as it is, and so does text from a macro or with a directive inside: Yosys then refuses it.
    """
    # one character for one byte, so that the offsets of the tree are those of `data`
    text = data.decode("latin-1")
    if data.startswith(b"\xef\xbb\xbf"):  # a byte order mark is three blanks to the parser (SA11)
        text = "   " + text[3:]
    tree = pyslang.syntax.SyntaxTree.fromText(re.sub(r"[^\x00-\x7f]", "x", text))
    if list(tree.diagnostics):
        return data, 0
    out = bytearray(data)
    sequences = 0
    for node in _nodes(tree.root):
        name = type(node).__name__
        if name not in _BLANK:
            continue
        start, end = node.sourceRange.start.offset, node.sourceRange.end.offset
        if re.fullmatch(_BLANK[name], data[start:end]):
            out[start:end] = re.sub(rb"[^\r\n]", b" ", data[start:end])
            if name == "ConcurrentAssertionStatementSyntax":
                out[start] = ord(";")  # an empty statement, where one is needed
            sequences += name == "SequenceDeclarationSyntax"
    return bytes(out), sequences
