"""The checks of the arguments that are not names (tests/ops/test_argument_checks.py, rules A1 to A11).

Each check takes the `label` (the operation and the module or instance, such as `add_port top`) and the name of the
argument as the signature spells it. A refusal is a `VetError` that starts with the label. An operation calls
these first, so nothing is queued when one refuses.
"""

from __future__ import annotations

import math
import os
import re
from collections.abc import Iterable, Mapping
from typing import Any

from hdl_vet.ops.common import VetError, short
from hdl_vet.slang_adapter import check_expression, tokens, tool_directive, unfit

_WHOLE = re.compile(r"[+-]?[0-9]+")


def depth(label: str, arg: str, v: object, *, in_range: bool = False, as_type: bool = False) -> None:
    """Refuse a text that is nested too deep or holds a compiler directive (rules N1 and N9 of the depth tests)."""
    why = unfit(str(v), in_range, as_type) if isinstance(v, (str, int, float)) else None
    if why is not None:
        raise VetError(f"{label}: {arg} {short(v)} is {why}")


def _no_directive(label: str, arg: str, v: str) -> None:
    """Refuse a text, which an operation writes into the source, that holds a tool directive comment (DC7 of
    tests/ops/test_directive_comment_review.py)."""
    if (found := tool_directive(v)) is not None:
        raise VetError(f"{label}: {arg} {short(v)} holds the tool directive comment {short(found)}")


def _no(label: str, arg: str, wanted: str, value: object) -> VetError:
    return VetError(f"{label}: {arg} must be {wanted}, not {short(value)}")


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def name(label: str, arg: str, value: object, *, none: bool = False) -> None:
    """A name is a text (what makes it a valid name is checked elsewhere)."""
    if not (isinstance(value, str) or (none and value is None)):
        raise _no(label, arg, "a text", value)


def text(label: str, arg: str, value: object, *, none: bool = False) -> None:
    """A text that is not blank (None too, when `none`)."""
    if none and value is None:
        return
    if not isinstance(value, str) or not value.strip():
        raise _no(label, arg, "a text that is not blank", value)


def type_text(label: str, arg: str, value: object, *, none: bool = False) -> None:
    """A type: a text that is not blank, and not nested deeper than the bound (rule N6)."""
    text(label, arg, value, none=none)
    depth(label, arg, value, as_type=True)
    if value is not None:
        _no_directive(label, arg, str(value))


def width(label: str, value: object) -> None:
    """None, an int of 1 or more, or a text that is not blank (a whole number as a text is judged as that number)."""
    if value is None:
        return
    if isinstance(value, str):
        stripped = value.strip()
        if stripped and not (_WHOLE.fullmatch(stripped) and int(stripped) < 1):
            # a text in brackets is the script's own range and is only measured (#56, #193); any other is one expression
            depth(label, "width", stripped, in_range=stripped.startswith("["))
            _no_directive(label, "width", stripped)
            if not stripped.startswith("[") and check_expression(stripped) is not None:
                raise _no(label, "width", "one expression with no comment, or a range in brackets", value)
            return
    elif _is_int(value) and value >= 1:  # type: ignore[operator]
        return
    raise _no(label, "width", "None, a number of 1 or more, or a text that is not blank", value)


def value(label: str, arg: str, v: object, *, none: bool = False, blank: bool = False) -> None:
    """A text, an int or a float. No bool, no None (unless `none`), no blank text (unless `blank`)."""
    if none and v is None:
        return
    if isinstance(v, str):
        if blank or v.strip():
            depth(label, arg, v)
            _no_directive(label, arg, v)
            return
    elif _is_int(v) or (isinstance(v, float) and math.isfinite(v)):
        return
    raise _no(label, arg, "a text that is not blank or a number" if not blank else "a text or a number", v)


def expression(label: str, arg: str, v: object, *, blank: bool = False) -> None:
    """A value that reads as one expression with no comment."""
    value(label, arg, v, blank=blank)
    if blank and not tokens(str(v)):  # a blank or a comment alone keeps the answer of the operation
        return
    reason = check_expression(str(v))
    if reason is not None:
        raise VetError(f"{label}: {arg} {short(str(v))} is not one expression: {reason}")


def count(label: str, arg: str, v: object, *, none: bool = False) -> None:
    if not (_is_int(v) or (none and v is None)):
        raise _no(label, arg, "an int" + (" or None" if none else ""), v)


def copies(label: str, v: object) -> tuple[int, ...]:
    """The numbers of copies of an instance: an int of 1 or more, or a tuple of different ints, smallest first."""
    if _is_int(v) and v >= 1:  # type: ignore[operator]
        return (v,)  # type: ignore[return-value]
    if isinstance(v, tuple) and all(_is_int(n) and n >= 0 for n in v) and list(v) == sorted(set(v)) and any(v):
        return v
    raise _no(
        label,
        "copies",
        "an int of 1 or more, or a tuple of different numbers of 0 or more, smallest first, not all 0",
        v,
    )


def flag(label: str, arg: str, v: object) -> None:
    if not isinstance(v, bool):
        raise _no(label, arg, "True or False", v)


def mapping(label: str, arg: str, v: object, *, texts: bool = False, values: bool = False) -> None:
    """None or a dict with text keys; its values are texts (`texts`) or values (`values`)."""
    if v is None:
        return
    if not isinstance(v, Mapping):
        raise _no(label, arg, "None or a mapping", v)
    for key, item in v.items():
        if not isinstance(key, str):
            raise _no(label, f"a key of {arg}", "a text", key)
        if texts and not isinstance(item, str):
            raise _no(label, f"{arg}[{short(key)}]", "a text", item)
        if values:
            value(label, f"{arg}[{short(key)}]", item)


def texts(label: str, arg: str, v: object) -> list[str]:
    """A collection of texts (not one text, bytes or a mapping), read once and returned as a list."""
    if not isinstance(v, (str, bytes, Mapping)) and isinstance(v, Iterable):
        found = list(v)
        if all(isinstance(i, str) for i in found):
            return found
    raise _no(label, arg, "a collection of texts", v)


def path(label: str, v: object, arg: str = "path") -> None:
    if not isinstance(v, (str, os.PathLike)):
        raise _no(label, arg, "a text or a Path", v)


def scripts(label: str, v: Iterable[Any]) -> list[tuple[str, str]]:
    """The scripts of `finish`, `check` and `save`: pairs of two texts without a line break."""
    if isinstance(v, (str, bytes)) or not isinstance(v, Iterable):
        raise _no(label, "scripts", "a list of (name, hash) pairs", v)
    v = list(v)
    for pair in v:
        if (
            not isinstance(pair, (list, tuple))
            or len(pair) != 2
            or not all(isinstance(t, str) and t.splitlines() in ([t], []) for t in pair)
        ):
            raise _no(label, "scripts", "pairs of two texts that are one line each", pair)
    return [(a, b) for a, b in v]
