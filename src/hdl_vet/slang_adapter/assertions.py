"""The assertions of a design whose action writes logic, which the reader of Yosys drops (#263)."""

from __future__ import annotations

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
"""
_PURE = frozenset(f"${name}" for name in _PURE_NAMES.split())
_PLAIN = frozenset({"EmptyStatementSyntax", "BlockStatementSyntax", "ExpressionStatementSyntax"})
_STATEMENTS = frozenset({"ConcurrentAssertionStatementSyntax", "ImmediateAssertionStatementSyntax"})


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


def acting_assertions(design: Design) -> dict[str, tuple[Path, int]]:
    """For each module with an assertion (`expect` too) whose action writes: the file and line of the first one.

    The key "" is for one outside a module (a package, an interface, a file), which any module can use.
    Read from the syntax, the included files and the text of macros too.
    """
    found: dict[str, tuple[Path, int]] = {}
    for tree in design._trees.values():
        units = [n for n in _nodes(tree.root) if _is_module(n)]
        for module, nodes in [*((u.header.name.valueText, _nodes(u)) for u in units), ("", _outside(tree.root))]:
            for node in nodes:
                if module not in found and type(node).__name__ in _STATEMENTS and _action_writes(node.action):
                    at = design._original(node.sourceRange.start)
                    path = design._buffer_path(at.buffer) or Path("?")
                    found[module] = (path, design._sm.getLineNumber(at))
    return found
