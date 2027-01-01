"""The loop check follows a call that reads only its arguments, and a call in a parameter value (phase 9, item f).

The loop check of `override_net`, `replace_expr` and the `connect` of `insert_cell_on_net` (#241) walks the parents
of the module. Where it cannot follow a parent, it counts every port of the module as reached (PL5 of
test_override_loop_parent.py). A measuring spike on the corpus found five refusals of `replace_expr` with "would
make a loop" where the input design has no loop. Two of the causes are those fallbacks. The owner chose on
2027-01-01 to narrow the two fallbacks, and nothing else.

LF1 A call of a function that reads only its arguments is followed: its result reads what its arguments read. Such a
    function is `automatic`. Its body reads no name outside it other than a parameter or a constant of a package, it
    calls only such functions, it has no output, inout or `ref` argument, and it has no hierarchical name. Any other
    call still counts as reaching every port (PL5).
LF2 A real loop through such a call is still refused.
LF3 A hierarchical name that names a parameter or an enum value carries no signal, so it does not count as a dotted
    name that goes past a port. Nor does a call of a function through a dotted name inside a parameter value (a
    parameter, a parameter override of an instance). Elsewhere such a call still counts, because the function can
    return a net of the module. A dotted name that reads or writes a signal still counts.
LF4 The corpus: `usage_o` of `fifo_v3` is driven by a register only. `replace_expr` of it, with the value in
    parentheses, was refused because of the call in a parameter override of `bag_axi_xbar`. It is now taken.

STATED LIMIT
- The other four refusals of the spike stay. The walk does not enter a child, it counts a struct or a generate block
  as one name, and it reads a whole `always_comb` as the driver of each name that the block writes. So a value that
  reads such a name can still be refused as a loop that the design does not have
  (tests/ops/test_loop_fallbacks_limits.py).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from hdl_vet.ops import Vet
from hdl_vet.ops.common import VetError
from hdl_vet.session import Session
from override_design import Design

M = (
    "module m (input logic [7:0] x, input logic [7:0] z, output logic [7:0] y);\n"
    "  logic [7:0] t;\n  assign t = x;\n  assign y = t;\nendmodule\n"
)
WHY = "a test"


def top_with(body: str) -> str:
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


PURE = "  function automatic logic [7:0] f(input logic [7:0] i);\n    return i + 8'd1;\n  endfunction\n"


# --- LF1 -------------------------------------------------------------------------------------------


def test_a_call_that_reads_only_its_argument_is_followed(tmp_path):
    """LF1: `f(q)` reads the top port `q`, so no loop reaches `z`."""
    v, m = vet_of(tmp_path, top_with(PURE + "  logic [7:0] w;\n  assign w = f(q);\n  m u0 (.x(x), .z(w), .y(y));\n"))
    m.override_net("t", "z", enable="test_en")
    assert v.finish().ok


def test_a_package_function_is_followed(tmp_path):
    """LF1: a package function that reads a package parameter."""
    pkg = (
        "package p;\n  localparam logic [7:0] K = 8'd3;\n"
        "  function automatic logic [7:0] g(input logic [7:0] i);\n    return i ^ K;\n  endfunction\nendpackage\n"
    )
    top = top_with("  logic [7:0] w;\n  assign w = p::g(q);\n  m u0 (.x(x), .z(w), .y(y));\n")
    v, m = vet_of(tmp_path, top, files={"p": pkg})
    m.override_net("t", "z", enable="test_en")
    assert v.finish().ok


@pytest.mark.parametrize(
    ("function", "why"),
    [
        (
            "  function automatic logic [7:0] f(input logic [7:0] i);\n    return i ^ y;\n  endfunction\n",
            "reads a net of the module",
        ),
        ("  function logic [7:0] f(input logic [7:0] i);\n    return i ^ y;\n  endfunction\n", "not automatic"),
        (
            "  function automatic logic [7:0] f(input logic [7:0] i);\n    return h(i);\n  endfunction\n"
            "  function automatic logic [7:0] h(input logic [7:0] i);\n    return i ^ y;\n  endfunction\n",
            "calls a function that reads a net",
        ),
        (
            "  function automatic logic [7:0] f(input logic [7:0] i);\n    return i ^ top.y;\n  endfunction\n",
            "a hierarchical name",
        ),
    ],
)
def test_a_call_that_reads_more_than_its_arguments_still_reaches_every_port(tmp_path, function, why):
    """LF1, PL5: `f(q)` reads `y`, and `y` is driven by `t`, so a value over `z` makes a loop."""
    _, m = vet_of(
        tmp_path, top_with(function + "  logic [7:0] w;\n  assign w = f(q);\n  m u0 (.x(x), .z(w), .y(y));\n")
    )
    refused_as_loop(lambda: m.override_net("t", "z", enable="test_en"))


def test_a_call_with_an_output_argument_still_reaches_every_port(tmp_path):
    """LF1: an output argument writes a name of the parent."""
    fn = (
        "  function automatic logic [7:0] f(input logic [7:0] i, output logic [7:0] o);\n"
        "    o = i;\n    return i;\n  endfunction\n"
    )
    body = "  logic [7:0] w, u;\n  always_comb w = f(y, u);\n  m u0 (.x(x), .z(w), .y(y));\n"
    _, m = vet_of(tmp_path, top_with(fn + body))
    refused_as_loop(lambda: m.override_net("t", "z", enable="test_en"))


# --- LF2 -------------------------------------------------------------------------------------------


def test_a_real_loop_through_a_followed_call_is_refused(tmp_path):
    """LF2: `f(y)` reads `y`, which `t` drives."""
    _, m = vet_of(tmp_path, top_with(PURE + "  logic [7:0] w;\n  assign w = f(y);\n  m u0 (.x(x), .z(w), .y(y));\n"))
    refused_as_loop(lambda: m.override_net("t", "z", enable="test_en"))


def test_a_real_loop_through_a_nested_pure_call_is_refused(tmp_path):
    """LF1, LF2: `f` calls `h`, and both read only their arguments."""
    fn = (
        "  function automatic logic [7:0] h(input logic [7:0] i);\n    return ~i;\n  endfunction\n"
        "  function automatic logic [7:0] f(input logic [7:0] i, input logic [7:0] j);\n    return h(i) & j;\n"
        "  endfunction\n"
    )
    _, m = vet_of(tmp_path, top_with(fn + "  logic [7:0] w;\n  assign w = f(q, y);\n  m u0 (.x(x), .z(w), .y(y));\n"))
    refused_as_loop(lambda: m.override_net("t", "z", enable="test_en"))


# --- LF3 -------------------------------------------------------------------------------------------

MID = (
    "module mid #(parameter int P = 0) (input logic [7:0] x, input logic [7:0] z, output logic [7:0] y);\n"
    "  m u0 (.x(x), .z(z), .y(y));\nendmodule\n"
)


def mid_vet(tmp_path, top):
    v = Design(tmp_path / "d", {"m": M, "mid": MID, "top": top}).vet()
    v.punch_port("test_en", "input", to="top.k0.u0", all_instances=True)
    return v, v.module("m")


def test_a_call_in_a_parameter_override_is_not_a_dotted_name(tmp_path):
    """LF3: `cfg()` in the override of `k0` names a function of `top`; `z` is driven by the port `q`."""
    fn = "  function automatic int cfg();\n    return 2;\n  endfunction\n"
    v, m = mid_vet(tmp_path, top_with(fn + "  mid #(.P(cfg())) k0 (.x(x), .z(q), .y(y));\n"))
    m.override_net("t", "z", enable="test_en")
    assert v.finish().ok


def test_a_dotted_name_that_reads_a_signal_still_counts(tmp_path):
    """LF3: `k0.u0.t` reads a signal past the ports of `m`."""
    body = "  logic [7:0] w;\n  assign w = k0.u0.t;\n  mid k0 (.x(x), .z(q), .y(y));\n"
    _, m = mid_vet(tmp_path, top_with(body))
    refused_as_loop(lambda: m.override_net("t", "z", enable="test_en"))


# --- LF4 -------------------------------------------------------------------------------------------


@pytest.mark.corpus
def test_usage_o_of_fifo_v3_in_the_corpus():
    """LF4."""
    import corpus  # tests/support

    (d,) = [d for d in corpus.designs() if d.id == "demo_ss-flat"]
    built = d.build(Path(__file__).resolve().parents[2] / ".corpus")
    vet = Vet(Session(built.filelist, top=built.top))
    fifo = vet.module("fifo_v3", instances=len(vet.module_paths("fifo_v3")))
    fifo.replace_expr("usage_o", "(status_cnt_q[ADDR_DEPTH-1:0])", waiver=WHY)
