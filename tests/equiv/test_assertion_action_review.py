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
