"""The stated limit of test_loop_fallbacks.py, and the calls that it must not follow (phase 9, item f).

Each design of the first part has no loop, and hdl-vet refuses it as one. The second part holds functions that read
more than their arguments in ways that a plain read of the body can miss. Each makes a real loop.
"""

from __future__ import annotations

import pytest

from hdl_vet.ops.common import VetError
from override_design import Design

M = (
    "module m (input logic [7:0] x, input logic [7:0] z, output logic [7:0] y);\n"
    "  logic [7:0] t;\n  assign t = x;\n  assign y = t;\nendmodule\n"
)


def top_with(body):
    return f"module top (input logic [7:0] x, input logic [7:0] q, output logic [7:0] y);\n{body}endmodule\n"


def vet_of(tmp_path, top, *, files=None):
    v = Design(tmp_path / "d", {"m": M, "top": top, **(files or {})}).vet()
    v.punch_port("test_en", "input", to="top.u0", all_instances=True)
    return v, v.module("m")


def refused_as_loop(call):
    with pytest.raises(VetError) as e:
        call()
    text = str(e.value)
    assert text.startswith("override_net m: ") and "loop" in text, text


def test_a_child_that_is_not_entered_makes_a_loop(tmp_path):
    """The output of `r` is a register, but every input of a child drives every output."""
    reg = (
        "module r (input logic clk, input logic [7:0] d, output logic [7:0] s);\n"
        "  always_ff @(posedge clk) s <= d;\nendmodule\n"
    )
    top = top_with("  logic [7:0] w;\n  r c0 (.clk(x[0]), .d(y), .s(w));\n  m u0 (.x(x), .z(w), .y(y));\n")
    _, m = vet_of(tmp_path, top, files={"r": reg})
    refused_as_loop(lambda: m.override_net("t", "z", enable="test_en"))


@pytest.mark.parametrize(
    "body",
    [
        "  struct packed { logic [7:0] a; logic [7:0] b; } s;\n  assign s.a = y;\n  assign s.b = q;\n"
        "  m u0 (.x(x), .z(s.b), .y(y));\n",
    ],
)
def test_a_struct_is_one_name(tmp_path, body):
    """`s.a` reads `y`, and `z` reads only `s.b`."""
    _, m = vet_of(tmp_path, top_with(body))
    refused_as_loop(lambda: m.override_net("t", "z", enable="test_en"))


def test_a_generate_block_is_one_name(tmp_path):
    """`g.a` reads `y`, and `z` reads only `g.b`."""
    body = (
        "  if (1) begin : g\n    logic [7:0] a, b;\n    assign a = y;\n    assign b = q;\n  end\n"
        "  m u0 (.x(x), .z(g.b), .y(y));\n"
    )
    _, m = vet_of(tmp_path, top_with(body))
    refused_as_loop(lambda: m.override_net("t", "z", enable="test_en"))


def test_a_whole_always_comb_drives_each_name(tmp_path):
    """`w` reads only `q`, in the same block as `a`, which reads `y`."""
    body = "  logic [7:0] a, w;\n  always_comb begin\n    a = y;\n    w = q;\n  end\n  m u0 (.x(x), .z(w), .y(y));\n"
    _, m = vet_of(tmp_path, top_with(body))
    refused_as_loop(lambda: m.override_net("t", "z", enable="test_en"))


# --- calls that are not followed -------------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        "automatic logic [7:0] v = y;\n    return v ^ i;",
        "begin : b\n      automatic logic [7:0] v = y;\n      return v;\n    end",
        "static logic [7:0] v;\n    v = v ^ i;\n    return v;",
        "case (i)\n      y: return 8'd1;\n      default: return i;\n    endcase",
        "repeat (y[1:0]) i++;\n    return i;",
    ],
    ids=["initialiser", "nested initialiser", "static local", "case item", "repeat count"],
)
def test_a_function_that_reads_more_is_not_followed(tmp_path, body):
    """LF1: `f(q)` reads `y`, or keeps a value between calls."""
    fn = f"  function automatic logic [7:0] f(input logic [7:0] i);\n    {body}\n  endfunction\n"
    _, m = vet_of(tmp_path, top_with(fn + "  logic [7:0] w;\n  assign w = f(q);\n  m u0 (.x(x), .z(w), .y(y));\n"))
    refused_as_loop(lambda: m.override_net("t", "z", enable="test_en"))


def test_a_default_argument_is_not_followed(tmp_path):
    """LF1: the default of `j` reads `y`."""
    fn = "  function automatic logic [7:0] f(input logic [7:0] i, input logic [7:0] j = y);\n    return j;\n"
    body = "  endfunction\n  logic [7:0] w;\n  assign w = f(q);\n  m u0 (.x(x), .z(w), .y(y));\n"
    _, m = vet_of(tmp_path, top_with(fn + body))
    refused_as_loop(lambda: m.override_net("t", "z", enable="test_en"))


def test_a_dotted_call_in_a_sibling_that_reads_a_signal_counts(tmp_path):
    """LF3: `peek` reads `t` of `m`, past its ports; only the hierarchical name shows it."""
    peek = M.replace("endmodule", "  function automatic logic [7:0] peek();\n    return t;\n  endfunction\nendmodule")
    sib = "module s (output logic [7:0] o);\n  assign o = top.u0.peek();\nendmodule\n"
    top = top_with("  logic [7:0] w;\n  s c0 (.o(w));\n  m u0 (.x(x), .z(w), .y(y));\n")
    v = Design(tmp_path / "d", {"m": peek, "s": sib, "top": top}).vet()
    v.punch_port("test_en", "input", to="top.u0", all_instances=True)
    refused_as_loop(lambda: v.module("m").override_net("t", "z", enable="test_en"))
