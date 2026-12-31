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
# System calls that write an argument.
_WRITES: tuple[str, ...] = (
    "$cast",
    "$sformat",
    "$swrite",
    "$value$",
    "$fscanf",
    "$sscanf",
    "$fgets",
    "$fread",
    "$ferror",
)
_WRITES += ("$readmem", "$random", "$urandom", "$dist_")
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
    return _text(node.left) if type(node).__name__ == "InvocationExpressionSyntax" else ""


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
            if call and (not call.startswith("$") or call.startswith(_WRITES)):
                return True
    return False


def acting_assertions(design: Design) -> dict[str, tuple[Path, int]]:
    """For each module with an assertion (`expect` too) whose action writes: the file and line of the first one.

    The key "" is for one outside a module (a package, an interface, a file), which any module can use.
    Read from the syntax, the included files and the text of macros too.
    """
    found: dict[str, tuple[Path, int]] = {}
    for tree in design._trees.values():
        units = [n for n in _nodes(tree.root) if str(n.kind).endswith(".ModuleDeclaration")]
        inside = {id(n) for unit in units for n in _nodes(unit)}
        outer = [n for n in _nodes(tree.root) if id(n) not in inside]
        for module, nodes in [*((u.header.name.valueText, _nodes(u)) for u in units), ("", outer)]:
            for node in nodes:
                if module not in found and type(node).__name__ in _STATEMENTS and _action_writes(node.action):
                    at = design._original(node.sourceRange.start)
                    path = design._buffer_path(at.buffer) or Path("?")
                    found[module] = (path, design._sm.getLineNumber(at))
    return found
