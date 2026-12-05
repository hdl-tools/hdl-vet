"""A text that is nested too deep (#193): what the review found.

The review took the build of rules N1 to N4 (test_expression_depth.py), without Yosys, each case in
its own process. It found texts that the measure did not see and that ended the process, a parse
that throws, and messages that hold the whole text.

RULES

N5 The parser of pyslang throws a bare `RuntimeError` when the nesting reaches its own limit (about
   1022 levels for `?:`, `()`, `{}`; about 341 nested calls). Such a text is refused as too deep,
   with the message of N1. No other exception leaves the operation.
N6 A type text is judged like an expression: `type=` of `add_wire`, `add_param`, `add_port` and
   `punch_port`. The depth check comes before any other walk of the text (the check of the names
   of one configuration walked it first and ended the process at 10000 terms).
N7 Every part of the parsed text is measured, not only the node of the text. A text that leaves its
   wrapper (`1, P_X = <deep>` as a default; `[0:0] w_q; wire [<deep>:0]` as a width) is judged on
   all that it holds.
N8 A refusal message never holds more than 200 characters of a text that the caller gave. Before,
   the drift messages of `connect` and `set_param`, the value refusal of `override_net`, the type
   message of `punch_port` and the messages of `propagate_param` and `replace_module` held up to
   200000.
N9  (second review) A text that an operation writes holds no compiler directive (`` `define ``,
    `` `undef ``, `` `include ``, `` `ifdef `` and the others); the use of a macro stays allowed.
    The body of a `` `define `` is no syntax node, so `1 `` `define DEEPM <10000 terms> `` measured
    as `1`, and a later value `` `DEEPM `` ended the process at the sign-off.
N10 (second review) N8 holds for names too: a name, a port, a path or a key of a mapping that the
    caller gave is cut at 200 characters in a message.
N11 (second review) When the design cannot be parsed because a text is nested past the limit of
    the parser (a raw text), the check gives a `VetError` that says so, not a bare `RuntimeError`.
N12 (third review) N9 holds inside the argument of a macro use: `` `W(`define Z 1 ...) `` is
    refused. The define sat among the argument tokens of the macro use, not in the trivia of the
    tree, and a later value `` `DEEPM `` ended the process.
N13 (third review) N11 holds for every operation that loads the design again: after a raw deep
    text, `add_wire` and `add_assign` give a `VetError` that starts with the operation and the
    module, not a `ParseLimitError`.

STATED LIMITS

- A macro use inside the argument of another macro use (`` `W(`B) ``) is refused as a directive.

- A raw splice and `insert_text` are not judged, and no depth is safe for them: the review ended
  the process with a raw `assign` of a `?:` chain of 950 levels and an `|` chain of 1500 terms.
- In brackets, the levels are counted from the declaration that wraps the text, so a width in
  brackets is refused 3 to 4 levels earlier than the same text as a plain expression.
- A long text that is not deep is taken and is slow: a concatenation of 1000000 names took 740 s in
  `add_assign` and 4245 s in the check after it. The length of a text is not bounded.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from hdl_vet import equiv
from hdl_vet.ops import Vet, VetError
from hdl_vet.session import Session
from override_design import Design

WHY = "covered by the test tb_core"
DEEP = "nested deeper than 200 levels"


@pytest.fixture(autouse=True)
def no_yosys(monkeypatch):
    monkeypatch.setattr(equiv, "available", lambda: False)


def chain(levels: int) -> str:
    return " | ".join(["seen"] * levels)


def ccond(levels: int) -> str:
    return "0 ? 1 : " * levels + "0"


def refused(tmp_path: Path, call, label: str, deep: bool = True) -> str:
    made = Design(tmp_path / "design")
    vet = Vet(Session(made.filelist, top="top"))
    with pytest.raises(VetError) as caught:
        call(vet)
    message = str(caught.value)
    assert message.startswith(label), message[:300]
    if deep:
        assert DEEP in message, message[:300]
    assert made.changed(vet) == set()
    return message


def core(vet: Vet):
    return vet.module("core")


# --- N5 ---------------------------------------------------------------------------------------------

PARSE_LIMIT = {
    "cond": ccond(1500),
    "paren": "(" * 1500 + "seen" + ")" * 1500,
    "concat": "{" * 1500 + "seen" + "}" * 1500,
    "calls": "$clog2(" * 400 + "seen" + ")" * 400,
}


@pytest.mark.parametrize("shape", sorted(PARSE_LIMIT))
def test_a_text_past_the_limit_of_the_parser_is_refused(tmp_path, shape):
    text = PARSE_LIMIT[shape]
    refused(tmp_path, lambda vet: core(vet).add_assign("floating", text, waiver=WHY), "add_assign core")


def test_a_value_past_the_limit_of_the_parser_is_refused(tmp_path):
    refused(
        tmp_path,
        lambda vet: core(vet).instance("u_sync").set_param("STAGES", ccond(1500), waiver=WHY),
        "set_param ",
    )


def test_a_width_past_the_limit_of_the_parser_is_refused(tmp_path):
    refused(
        tmp_path,
        lambda vet: core(vet).add_port("p_new", "input", width=f"[{ccond(1500)}:0]"),
        "add_port core",
    )


# --- N6 ---------------------------------------------------------------------------------------------

DEEP_TYPE = f"logic [{chain(201)}:0]"
TYPES = {
    "add_wire": (lambda vet: core(vet).add_wire("w_new", type=DEEP_TYPE), "add_wire core"),
    "add_param": (lambda vet: core(vet).add_param("P_NEW", "0", type=DEEP_TYPE), "add_param core"),
    "add_port": (lambda vet: core(vet).add_port("p_new", "input", type=DEEP_TYPE), "add_port core"),
    "punch_port": (
        lambda vet: vet.punch_port("p_new", "input", to="top.u_core", type=DEEP_TYPE),
        "punch_port",
    ),
}


@pytest.mark.parametrize("op", sorted(TYPES))
def test_a_type_text_is_judged(tmp_path, op):
    run, label = TYPES[op]
    refused(tmp_path, run, label)


# --- N7 ---------------------------------------------------------------------------------------------

ESCAPES = {
    "add_param default": (lambda vet: core(vet).add_param("P_NEW", "1, P_X = " + chain(201)), "add_param core"),
    "add_wire width": (
        lambda vet: core(vet).add_wire("w_new", width=f"[0:0] w_q; wire [{chain(201)}:0]"),
        "add_wire core",
    ),
    "add_port width": (
        lambda vet: core(vet).add_port("p_new", "input", width=f"[0:0] p_q, input logic [{chain(201)}:0]"),
        "add_port core",
    ),
}


@pytest.mark.parametrize("op", sorted(ESCAPES))
def test_a_text_that_leaves_its_wrapper_is_judged_on_all_it_holds(tmp_path, op):
    """The part outside the wrapper is deep; a refusal for another reason is also safe, but not wanted:
    the text must be judged for its depth."""
    run, label = ESCAPES[op]
    refused(tmp_path, run, label)


# --- N8 ---------------------------------------------------------------------------------------------

LONG = chain(3000)
MESSAGES = {
    "connect was": (
        lambda vet: core(vet).instance("u_timer").connect("en_i", "seen", was=LONG, waiver=WHY),
        "connect ",
    ),
    "set_param was": (
        lambda vet: core(vet).instance("u_sync").set_param("STAGES", "3", was=LONG, waiver=WHY),
        "set_param ",
    ),
    "set_param long value": (
        lambda vet: core(vet).instance("u_sync").set_param("STAGES", "! " * 100000 + "1", waiver=WHY),
        "set_param ",
    ),
}


@pytest.mark.parametrize("case", sorted(MESSAGES))
def test_a_refusal_holds_a_short_part_of_the_text(tmp_path, case):
    run, label = MESSAGES[case]
    message = refused(tmp_path, run, label, deep=False)
    assert len(message) < 1000, len(message)


# --- N9 ---------------------------------------------------------------------------------------------

DIRECTIVES = {
    "add_param define": (
        lambda vet: core(vet).add_param("P_ONE", "1\n`define DEEPM " + chain(300) + "\n"),
        "add_param core",
    ),
    "set_param define": (
        lambda vet: core(vet).instance("u_sync").set_param("STAGES", "2\n`define DEEPM 1\n", waiver=WHY),
        "set_param ",
    ),
    "add_assign undef": (
        lambda vet: core(vet).add_assign("floating", "seen\n`undef FOO\n", waiver=WHY),
        "add_assign core",
    ),
    "add_wire width include": (
        lambda vet: core(vet).add_wire("w_new", width='[1:0]\n`include "x.svh"\n'),
        "add_wire core",
    ),
}


@pytest.mark.parametrize("case", sorted(DIRECTIVES))
def test_a_text_with_a_directive_is_refused(tmp_path, case):
    run, label = DIRECTIVES[case]
    refused(tmp_path, run, label, deep=False)


# --- N10 --------------------------------------------------------------------------------------------

LONG_NAME = "a" * 3000
NAMES = {
    "remove_wire": (lambda vet: core(vet).remove_wire(LONG_NAME + " x"), "remove_wire core"),
    "connect port": (
        lambda vet: core(vet).instance("u_timer").connect(LONG_NAME, "seen", waiver=WHY),
        "connect ",
    ),
    "propagate_param to": (lambda vet: vet.propagate_param("STAGES", to="top." + LONG_NAME), "propagate_param"),
}


@pytest.mark.parametrize("case", sorted(NAMES))
def test_a_refusal_holds_a_short_part_of_a_name(tmp_path, case):
    run, label = NAMES[case]
    message = refused(tmp_path, run, label, deep=False)
    assert len(message) < 1000, len(message)


# --- N11 --------------------------------------------------------------------------------------------


def test_a_directive_in_the_argument_of_a_macro_is_refused(tmp_path):
    made = Design(tmp_path / "design")
    vet = Vet(Session(made.filelist, top="top"))
    vet.splice(made.path("core"), 0, 0, b"`define W(x) (x)\n", old=b"", waiver=WHY)
    with pytest.raises(VetError) as caught:
        core(vet).add_param("P_TWO", "`W(`define Z 1\n 3)")
    assert str(caught.value).startswith("add_param core"), str(caught.value)[:300]
    assert "directive" in str(caught.value)


@pytest.mark.parametrize(
    ("op", "label"),
    [
        (lambda vet: core(vet).add_wire("w_two"), "add_wire core"),
        (lambda vet: core(vet).add_assign("seen2", "seen", waiver=WHY), "add_assign core"),
    ],
    ids=["add_wire", "add_assign"],
)
def test_an_operation_after_a_raw_text_past_the_limit_gives_a_vet_error(tmp_path, op, label):
    made = Design(tmp_path / "design")
    vet = Vet(Session(made.filelist, top="top"))
    deep = "(" * 1100 + "seen" + ")" * 1100
    core(vet).insert_text(f"assign floating = {deep};\n", before="endmodule", waiver=WHY)
    with pytest.raises(VetError) as caught:
        op(vet)
    assert str(caught.value).startswith(label), str(caught.value)[:300]
    assert "nested" in str(caught.value)


def test_a_raw_text_past_the_limit_of_the_parser_gives_a_vet_error(tmp_path):
    made = Design(tmp_path / "design")
    vet = Vet(Session(made.filelist, top="top"))
    deep = "(" * 1100 + "seen" + ")" * 1100
    core(vet).insert_text(f"assign floating = {deep};\n", before="endmodule", waiver=WHY)
    with pytest.raises(VetError) as caught:
        vet.check()
    assert "nested" in str(caught.value), str(caught.value)[:300]
