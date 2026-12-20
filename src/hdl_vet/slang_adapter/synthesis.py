"""Whether a source reads differently for a synthesis tool (E16)."""

from __future__ import annotations

import re
from typing import Any

import pyslang

from hdl_vet.slang_adapter.host import _DesignHost

_NAMES = frozenset({"SYNTHESIS", "YOSYS"})  # and every name that starts with `__slang`
# the proof reads copies in a temporary folder, so the path is not the one of a simulation
_FILE = "`__FILE__"
_CONDITIONAL = frozenset({"IfDefDirective", "IfNDefDirective", "ElsIfDirective"})
_COMMENTS = (pyslang.parsing.TriviaKind.LineComment, pyslang.parsing.TriviaKind.BlockComment)
# shortcut: any comment with translate/synthesis and on/off counts (a prose one too); an error is acceptable
_PRAGMA = re.compile(r"(translate|synthesis)[\s_]*(off|on)\b", re.IGNORECASE)


def _names(expr: Any) -> bool:
    """True when any identifier token of the expression of a conditional directive is one of the names."""
    found: list[bool] = []

    def visit(n: Any) -> None:
        if isinstance(n, pyslang.parsing.Token) and (n.valueText in _NAMES or n.valueText.startswith("__slang")):
            found.append(True)

    expr.visit(visit)
    return bool(found)


def _file(node: Any) -> bool:
    found: list[bool] = []
    node.visit(lambda n: found.append(True) if isinstance(n, pyslang.parsing.Token) and n.rawText == _FILE else None)
    return bool(found)


def _define(node: Any) -> bool:
    """A define body that names a synthesis name or `__FILE__`, pastes tokens, or uses a formal argument as a macro."""
    formals = (
        {str(a.name.valueText) for a in node.formalArguments.args if hasattr(a, "name")}
        if node.formalArguments
        else set()
    )
    return any(
        k.rawText in _NAMES
        or k.rawText == _FILE
        or k.kind == pyslang.parsing.TokenKind.MacroPaste
        or (k.kind == pyslang.parsing.TokenKind.Directive and k.rawText[1:] in formals)
        for k in node.body
    )


def _x_case_item(item: Any) -> bool:
    """True when a case item has a literal with an x, z or ? digit (a simulator matches it bit for bit)."""
    found: list[bool] = []
    literal = (pyslang.parsing.TokenKind.IntegerLiteral, pyslang.parsing.TokenKind.UnbasedUnsizedLiteral)

    def visit(n: Any) -> None:
        if isinstance(n, pyslang.parsing.Token) and n.kind in literal and set(n.rawText) & set("xXzZ?"):
            found.append(True)

    item.visit(visit)
    return bool(found)


def _inside(node: Any) -> bool:
    found: list[bool] = []
    node.visit(lambda n: found.append(True) if isinstance(n, pyslang.parsing.Token) and _hit(n) else None)
    return bool(found)


def _hit(token: Any) -> bool:
    if token.rawText == _FILE:
        return True
    for t in token.trivia:
        if t.kind in _COMMENTS:
            if _PRAGMA.search(t.getRawText()):
                return True
        elif t.kind == pyslang.parsing.TriviaKind.Directive and (node := t.syntax()) is not None:
            name = str(node.kind).rpartition(".")[2]
            if name in _CONDITIONAL and _names(node.expr):  # a comment inside the directive is no part of the name
                return True
            if name == "DefineDirective" and _define(node):
                return True
            if _file(node):  # also as the argument of a macro
                return True
            if _inside(node):  # a comment before the directive is the trivia of its own first token
                return True
    return False


def _tree_hit(tree: Any) -> bool:
    found: list[bool] = []

    def visit(n: Any) -> None:
        if found:
            return
        if isinstance(n, pyslang.parsing.Token):
            if _hit(n):
                found.append(True)
        elif str(n.kind).endswith("CaseItem") and _x_case_item(n):
            found.append(True)

    tree.root.visit(visit)
    eof = getattr(tree.root, "endOfFile", None)  # the last trivia of a file hangs on this token
    return bool(found) or (eof is not None and _hit(eof))


def _unknown_item(comp: Any) -> bool:
    """True when a case item of an elaborated instance body has a constant value with an x or z bit (E19)."""
    found: list[bool] = []
    ctx: list[Any] = []

    def visit(o: Any) -> None:
        if found:
            return
        if isinstance(o, pyslang.ast.InstanceBodySymbol):
            ctx[:] = [pyslang.ast.EvalContext(o)]
        elif isinstance(o, pyslang.ast.CaseStatement) and ctx:
            for item in o.items:
                for e in item.expressions:
                    try:
                        value = e.eval(ctx[0])
                        if value and value.hasUnknown():
                            found.append(True)
                    except Exception:  # noqa: S110  no constant: not this case
                        pass

    comp.getRoot().visit(visit)
    return bool(found)


class _SynthesisOps(_DesignHost):
    def synthesis_dependent(self) -> bool:
        """True when a source of the design (an included file too) can read differently for a synthesis tool.

        That is a conditional directive (`ifdef`, `ifndef`, `elsif`) on `SYNTHESIS`, `YOSYS` or `__slang__`,
        a use of `__FILE__` or a macro that can build it, a case item with an x or z bit (E19; a constant of an
        elaborated body too), a macro whose text names one of them, or a comment that is a translate or
        synthesis off or on pragma (one before a directive too). Read from the trivia and the case items of every
        tree of the load, once.
        """
        if (hit := self.__dict__.get("_synthesis_dependent")) is None:
            hit = self.__dict__["_synthesis_dependent"] = any(
                _tree_hit(t) for t in self._trees.values()
            ) or _unknown_item(self._comp)
        return bool(hit)
