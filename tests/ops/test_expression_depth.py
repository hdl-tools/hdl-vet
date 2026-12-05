"""A text that is nested too deep for the compiler (issue #193).

An operation took an expression of about 2000 terms joined by `|`. When the design was loaded again,
the compiler ran out of native stack and the process ended with no message. The owner chose a fixed
bound on the depth of a text, set safely below the smallest depth that fails.

Measured by the planner on Windows (pyslang 12.1.0, Python 3.13), with `add_assign` and the sign-off,
as levels of the syntax tree of the text:

| Shape | First failure | What happens |
| --- | --- | --- |
| `a | a | ... | a` | 1454 levels | the process ends (the analysis of the drivers) |
| `a ? 1'b0 : a ? ... : 1'b1` | 896 levels | the process ends |
| `((( a )))` | 995 levels | `RecursionError` in `is_wiring` |
| `{{{ a }}}` | 498 levels | `RecursionError` in `is_wiring` |
| `~~~ a` | - | refused already: the parser gives a diagnostic |

pyslang's own walk of a tree (`visit`) ends the process at about 10000 levels and `str()` of a node at
about 20000. A parse alone is safe up to 1000000 terms.

RULES

N1 A text that an operation reads as an expression is refused when its syntax tree is deeper than 200
   levels. The levels are counted from the node of the text itself (a name alone is one level), through
   every syntax node below it; tokens do not count. The message starts with the operation and the
   module and says `nested deeper than 200 levels`. Nothing is changed.
N2 The depth is found by a walk in Python with no recursion, which stops at the first path that is too
   deep, and it comes before any other walk, `str()` or load of the text. A text of 100000 terms is
   refused, the process does not end.
N3 A text of 200 levels is taken. A text that is long but not deep is taken: a concatenation of 3000
   names is three levels.
N4 Every text that an operation parses as an expression is judged: `expr` of `add_assign`, `connect`
   and `replace_expr`; `value` of `override_net` and `set_param`; `default` of `add_param` and
   `propagate_param`; a `width` of `add_port`, also in brackets; `was` of `replace_expr`.

STATED LIMITS

- A raw splice and `insert_text` are not judged: their text is not an expression.
- The bound is a measure on Windows, which has the smallest stack. It holds for the shapes above; a
  shape that needs more native stack per level than `?:` is not known.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from hdl_vet import equiv
from hdl_vet.ops import Vet, VetError
from hdl_vet.session import Session
from override_design import Design, statuses

WHY = "covered by the test tb_core"
DEEP = "nested deeper than 200 levels"


@pytest.fixture(autouse=True)
def no_yosys(monkeypatch):
    monkeypatch.setattr(equiv, "available", lambda: False)


def chain(levels: int) -> str:
    """`seen | seen | ...`: one name is one level, each `|` adds one."""
    return " | ".join(["seen"] * levels)


SHAPES = {
    "or": chain(201),
    "cond": "seen ? 1'b0 : " * 200 + "1'b1",
    "paren": "(" * 200 + "seen" + ")" * 200,
    "concat": "{" * 200 + "seen" + "}" * 200,
}


def refused(tmp_path: Path, call, label: str) -> str:
    made = Design(tmp_path / "design")
    vet = Vet(Session(made.filelist, top="top"))
    with pytest.raises(VetError) as caught:
        call(vet)
    message = str(caught.value)
    assert message.startswith(label), message[:300]
    assert DEEP in message, message[:300]
    assert made.changed(vet) == set()
    return message


def taken(tmp_path: Path, call, op: str) -> None:
    made = Design(tmp_path / "design")
    vet = Vet(Session(made.filelist, top="top"))
    call(vet)
    assert [(done, status) for done, _, status in statuses(vet)] == [(op, "applied")]


def assign(expr: str):
    return lambda vet: vet.module("core").add_assign("floating", expr, waiver=WHY)


# --- N1, N2 -----------------------------------------------------------------------------------------


@pytest.mark.parametrize("shape", sorted(SHAPES))
def test_a_text_deeper_than_the_bound_is_refused(tmp_path, shape):
    refused(tmp_path, assign(SHAPES[shape]), "add_assign core")


@pytest.mark.parametrize("terms", [1454, 2000, 100000])
def test_a_text_that_ended_the_process_is_refused(tmp_path, terms):
    """The issue: about 2000 terms ended the process when the design was loaded again."""
    refused(tmp_path, assign(chain(terms)), "add_assign core")


# --- N3 ---------------------------------------------------------------------------------------------


def test_a_text_of_200_levels_is_taken(tmp_path):
    taken(tmp_path, assign(chain(200)), "add_assign")


def test_a_long_text_that_is_not_deep_is_taken(tmp_path):
    taken(tmp_path, assign("^{" + ", ".join(["seen"] * 3000) + "}"), "add_assign")


# --- N4 ---------------------------------------------------------------------------------------------

DEEP_TEXT = chain(201)
CALLS = {
    "connect": (
        lambda vet: vet.module("core").instance("u_timer").connect("en_i", DEEP_TEXT, waiver=WHY),
        "connect ",
    ),
    "replace_expr": (lambda vet: vet.module("core").replace_expr("rst_o", DEEP_TEXT, waiver=WHY), "replace_expr core"),
    "replace_expr was": (
        lambda vet: vet.module("core").replace_expr("rst_o", "rst_slow_n", was=DEEP_TEXT, waiver=WHY),
        "replace_expr core",
    ),
    "override_net": (
        lambda vet: vet.module("core").override_net("rst_o", DEEP_TEXT, enable="en_i", waiver=WHY),
        "override_net core",
    ),
    "set_param": (
        lambda vet: vet.module("core").instance("u_sync").set_param("STAGES", DEEP_TEXT, waiver=WHY),
        "set_param ",
    ),
    "add_param": (lambda vet: vet.module("core").add_param("P_NEW", DEEP_TEXT), "add_param core"),
    "propagate_param": (
        lambda vet: vet.propagate_param("STAGES", to="top.u_core.u_sync", default=DEEP_TEXT),
        "propagate_param",
    ),
    "add_port width": (lambda vet: vet.module("core").add_port("p_new", "input", width=DEEP_TEXT), "add_port core"),
    "add_port range": (
        lambda vet: vet.module("core").add_port("p_new", "input", width=f"[{DEEP_TEXT}:0]"),
        "add_port core",
    ),
}


@pytest.mark.parametrize("call", sorted(CALLS))
def test_every_text_read_as_an_expression_is_judged(tmp_path, call):
    run, label = CALLS[call]
    refused(tmp_path, run, label)
