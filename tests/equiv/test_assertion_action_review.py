"""Findings of the review of #263, as rules.

AA3 A call counts as a system task only when its name is one system name (`$display`), not a scoped name that
    starts with `$` (`$unit::f`, `$root.top.f`): those call user functions, which can write their arguments.
    Found in the review: `$display("%0d", $unit::bump(s))` in an `else` action, with `bump` writing its output
    argument, was answered "proved" when the call was edited away.
AA4 The system functions that only return a value are harmless inside an action, by their exact name:
    `$sformatf` (which writes nothing) does not stop the comparison, while `$sformat` (which writes its first
    argument) does. Found in the review: a prefix test refused `$sformatf`.
AA5 An assertion inside a module counts only for that module and the modules above it: an edit in another
    module, not above it, is compared as the logic says. Found while #50 was reviewed: nodes were told apart by
    `id()` of pyslang wrappers, which are made anew on each visit, so assertions inside modules were taken for
    assertions outside every module.
AA7 The condition and every expression of an assertion (immediate or concurrent, a property or a sequence, a
    `let` and a `default disable iff`) count as the action does: a call of a user function or task, or of a
    system function not on the list of AA4, and any write (an assignment, an increment or a compound
    assignment) give "error". The engine does not see what the call writes. Found in the review of #50:
    `assert property (@(posedge clk) bump(d))`, with `bump` writing a module variable, was "proved" on main
    when `bump` was edited.
AA8 A call that only returns a value does not stop the comparison: a user function that writes nothing but its
    own automatic variables and its result, and calls only such functions, and the system functions that only
    read, `$test$plusargs` among them. Found in the full run of AA7: the assertions of real designs call
    `axi_pkg::beat_addr` and `$test$plusargs`, and their proofs answered "error". A function with a static
    variable, or one that writes anything else, still counts as a write (AA7).
AA9 A covergroup counts as an assertion: a call or a write in its `iff`, its coverpoints, its crosses or its
    `sample` function gives "error" as AA7 says. A call written as a member access (`a.first(k)`) is never taken
    for a sequence, property or `let` of the same name. Found in the review of AA7: a covergroup
    `coverpoint d iff (bump(d))`, with `bump` writing a module variable, was "proved" when `bump` was edited.
AA10 The default value of an argument is part of what a function does: a function whose argument has a default
     that writes or calls a function that writes counts as AA7 says. Found in the review of AA8: `g()` with
     `logic b = bump(d)` was taken as a function that only returns a value.
"""

from __future__ import annotations

import pytest

from override_design import Design, records

pytestmark = pytest.mark.equiv

BUMP = "function automatic int bump(output logic o);\n  o = 1'b1;\n  return 0;\nendfunction\n"


def leaf(action: str) -> str:
    return (
        BUMP + "module leaf (input logic clk, input logic d, output logic hit);\n"
        "  logic s;\n"
        f"  always @(posedge clk) begin s = d; assert (d) else {action} end\n"
        "  assign hit = s;\n"
        "endmodule\n"
    )


TOP = (
    "module top (input logic clk, input logic d, output logic hit);\n"
    "  leaf u (.clk(clk), .d(d), .hit(hit));\n"
    "endmodule\n"
)


@pytest.mark.parametrize("task", ["$display", "$error"])
def test_a_scoped_call_in_a_system_task_is_a_user_call(tmp_path, task):
    """AA3: the case of the review."""
    d = Design(tmp_path / "d", {"leaf": leaf(f'{task}("%0d", $unit::bump(s));'), "top": TOP})
    v = d.vet()
    d.replace(v, "leaf", b"$unit::bump(s)", b"d")
    result = v.finish()
    assert records(result) == [("leaf", "error")], result.report()


def test_sformatf_does_not_stop_the_comparison(tmp_path):
    """AA4: a change of the logic beside it is refuted."""
    d = Design(tmp_path / "d", {"leaf": leaf('$error("%s", $sformatf("%0d", d));'), "top": TOP})
    v = d.vet()
    d.replace(v, "leaf", b"s = d;", b"s = ~d;")
    result = v.finish()
    assert records(result) == [("leaf", "refuted")], result.report()


def test_sformat_writes_its_first_argument(tmp_path):
    """AA4."""
    d = Design(tmp_path / "d", {"leaf": leaf('$sformat(s, "%0d", d);'), "top": TOP})
    v = d.vet()
    d.replace(v, "leaf", b"s = d;", b"s = ~d;")
    result = v.finish()
    assert records(result) == [("leaf", "error")], result.report()


PLAIN = "module plain (input logic a, output logic y);\n  assign y = a;\nendmodule\n"
BOTH_TOP = (
    "module top (input logic clk, input logic d, input logic a, output logic hit, output logic y);\n"
    "  leaf u (.clk(clk), .d(d), .hit(hit));\n"
    "  plain p (.a(a), .y(y));\n"
    "endmodule\n"
)


def test_an_assertion_in_another_module_does_not_stop_the_proof(tmp_path):
    """AA5."""
    files = {"leaf": leaf('$error("%0d", $unit::bump(s));'), "plain": PLAIN, "top": BOTH_TOP}
    d = Design(tmp_path / "d", files)
    v = d.vet()
    d.replace(v, "plain", b"assign y = a;", b"assign y = ~a;")
    result = v.finish()
    assert records(result) == [("plain", "refuted")], result.report()


CALLS = (
    "module leaf (input logic clk, input logic d, output logic hit);\n"
    "  logic c;\n"
    "  always @* c = d;\n"
    "  always_ff @(posedge clk) hit <= c;\n"
    "  function logic bump(logic a);\n    c = a;\n    return 1'b1;\n  endfunction\n"
    "{use}"
    "endmodule\n"
)


@pytest.mark.parametrize(
    "use",
    [
        "  a9: assert property (@(posedge clk) bump(d));\n",
        "  always @(posedge clk) assert (bump(d));\n",
        "  let l = bump(d);\n  a9: assert property (@(posedge clk) d |-> l);\n",
        "  default disable iff (bump(d));\n  a9: assert property (@(posedge clk) d);\n",
    ],
)
def test_a_call_in_an_assertion_is_not_dropped(tmp_path, use):
    """AA7: the worst result would be "proved"."""
    d = Design(tmp_path / "d", {"leaf": CALLS.replace("{use}", use), "top": TOP})
    v = d.vet()
    d.replace(v, "leaf", b"c = a;", b"c = ~a;")
    result = v.finish()
    assert records(result) == [("leaf", "error")], result.report()


PURE = (
    "package pk;\n"
    "  function automatic logic [3:0] inc(logic [3:0] a);\n"
    "    logic [3:0] t;\n    t = a + 4'd1;\n    return t;\n  endfunction\n"
    "  function automatic logic twice(logic [3:0] a);\n    return inc(inc(a)) != 4'd0;\n  endfunction\n"
    "endpackage\n"
)
PURE_LEAF = (
    "module leaf (input logic clk, input logic d, output logic hit);\n"
    "  logic [3:0] n;\n"
    "  always_ff @(posedge clk) begin n <= n + 4'd1; hit <= d; end\n"
    "{use}"
    "endmodule\n"
)


@pytest.mark.parametrize(
    "use",
    [
        "  a9: assert property (@(posedge clk) pk::twice(n));\n",
        "  always_comb assert (pk::inc(n) != 4'd0);\n",
        '  final assert ($onehot0(n) || $test$plusargs("off"));\n',
    ],
)
def test_a_call_that_only_returns_a_value_keeps_the_proof(tmp_path, use):
    """AA8: a logic change is still refuted, so the comparison ran."""
    d = Design(tmp_path / "d", {"pk": PURE, "leaf": PURE_LEAF.replace("{use}", use), "top": TOP})
    v = d.vet()
    d.replace(v, "leaf", b"hit <= d;", b"hit <= ~d;")
    result = v.finish()
    assert records(result) == [("leaf", "refuted")], result.report()


@pytest.mark.parametrize(
    "function",
    [
        "  function logic f(logic a);\n    static logic s;\n    s = a;\n    return s;\n  endfunction\n",
        "  function automatic logic f(logic a);\n    return pk::g(a);\n  endfunction\n",
    ],
)
def test_a_function_with_state_or_an_impure_callee_still_counts(tmp_path, function):
    """AA8 and AA7: a static variable, or a call of a function that writes, gives "error"."""
    impure = (
        "package pk;\n  logic seen;\n"
        "  function logic g(logic a);\n    seen = a;\n    return a;\n  endfunction\nendpackage\n"
    )
    body = (
        "module leaf (input logic clk, input logic d, output logic hit);\n"
        f"{function}"
        "  always_ff @(posedge clk) hit <= d;\n"
        "  a9: assert property (@(posedge clk) f(d));\n"
        "endmodule\n"
    )
    d = Design(tmp_path / "d", {"pk": impure, "leaf": body, "top": TOP})
    v = d.vet()
    d.replace(v, "leaf", b"hit <= d;", b"hit <= ~d;")
    result = v.finish()
    assert records(result) == [("leaf", "error")], result.report()


COVER = (
    "module leaf (input logic clk, input logic d, output logic hit);\n"
    "  logic c = 1'b0;\n"
    "  always_ff @(posedge clk) hit <= c;\n"
    "  function automatic logic bump(logic a);\n    c = a;\n    return 1'b1;\n  endfunction\n"
    "  covergroup cg @(posedge clk);\n    coverpoint d iff (bump(d));\n  endgroup\n"
    "  cg i = new;\n"
    "endmodule\n"
)


def test_a_call_in_a_covergroup_is_not_dropped(tmp_path):
    """AA9: the worst result would be "proved"."""
    d = Design(tmp_path / "d", {"leaf": COVER, "top": TOP})
    v = d.vet()
    d.replace(v, "leaf", b"c = a;", b"c = ~a;")
    result = v.finish()
    assert records(result) == [("leaf", "error")], result.report()


DEFAULT = (
    "module leaf (input logic clk, input logic d, output logic hit);\n"
    "  logic c = 1'b0;\n"
    "  always_ff @(posedge clk) hit <= c;\n"
    "  function automatic logic bump(logic a);\n    c = a;\n    return 1'b1;\n  endfunction\n"
    "  function automatic logic g(logic b = bump(d));\n    return b;\n  endfunction\n"
    "  a9: assert property (@(posedge clk) g());\n"
    "endmodule\n"
)


def test_a_default_argument_that_writes_is_read(tmp_path):
    """AA10: the worst result would be "proved"."""
    d = Design(tmp_path / "d", {"leaf": DEFAULT, "top": TOP})
    v = d.vet()
    d.replace(v, "leaf", b"c = a;", b"c = ~a;")
    result = v.finish()
    assert records(result) == [("leaf", "error")], result.report()
