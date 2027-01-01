"""Which function calls read only their arguments, so the loop walk can follow them (phase 9, item f)."""

from __future__ import annotations

from typing import Any

import pyslang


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


def _passes(t: Any) -> bool:
    """Whether a value of the type `t` is a plain value, not a handle to something else."""
    return not (t.isEvent or t.isCHandle or _hides(t))


def _reads_arguments_only(sub: Any, seen: list[Any] | None = None) -> bool:
    """Whether the result of the function `sub` reads only what its arguments read. False when in doubt (LF1).

    The function is automatic, with inputs only and no default, and no static local. Its body names only its
    own variables, parameters and enum values, and calls only such functions, of its own scope or a package.
    """
    sk, ek, st = pyslang.ast.SymbolKind, pyslang.ast.ExpressionKind, pyslang.ast.StatementKind
    seen = [] if seen is None else seen
    if sub in seen:  # a recursion: the first visit decides
        return True
    seen.append(sub)
    if (
        sub.subroutineKind != pyslang.ast.SubroutineKind.Function
        or sub.defaultLifetime != pyslang.ast.VariableLifetime.Automatic
        or int(sub.flags) != 0  # DPI, extern, modport, virtual and the like
        or not _passes(sub.returnType)
        or any(a.direction != pyslang.ast.ArgumentDirection.In or a.defaultValue is not None for a in sub.arguments)
    ):
        return False
    own = [m for m in sub if m.kind in (sk.FormalArgument, sk.Variable)]
    bad: list[Any] = []
    scope = str(sub.hierarchicalPath).rpartition(".")[0]

    def look(n: Any) -> None:
        kind = getattr(n, "kind", None)
        if kind == st.VariableDeclaration:
            own.append(n.symbol)
            if n.symbol.initializer is not None:  # the visit of the statement does not go there
                n.symbol.initializer.visit(look)
        elif kind in (
            ek.HierarchicalValue,
            ek.ArbitrarySymbol,
            ek.AssertionInstance,
            ek.Invalid,
            st.RandSequence,
            st.Invalid,
        ):
            bad.append(n)
        elif kind == ek.NamedValue:
            if n.symbol.kind not in (sk.Parameter, sk.EnumValue) and n.symbol not in own:
                bad.append(n)
        elif kind == ek.Call and not n.isSystemCall:
            path = str(n.subroutine.hierarchicalPath)
            near = "::" in path or path.rpartition(".")[0] == scope
            if not near or not _reads_arguments_only(n.subroutine, seen):
                bad.append(n)

    sub.body.visit(look)
    return not bad and all(v.lifetime == pyslang.ast.VariableLifetime.Automatic and _passes(v.type) for v in own)


def _unfollowed_call(node: Any) -> bool:
    """Whether the expression `node` is a call of the design that may read more than its arguments."""
    is_call = getattr(node, "kind", None) == pyslang.ast.ExpressionKind.Call
    return is_call and not node.isSystemCall and not _reads_arguments_only(node.subroutine)
