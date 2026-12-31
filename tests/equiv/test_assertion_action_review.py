"""Findings of the review of #263, as rules.

AA3 A call counts as a system task only when its name is one system name (`$display`), not a scoped name that
    starts with `$` (`$unit::f`, `$root.top.f`): those call user functions, which can write their arguments.
    Found in the review: `$display("%0d", $unit::bump(s))` in an `else` action, with `bump` writing its output
    argument, was answered "proved" when the call was edited away.
AA4 The system functions that only return a value are harmless inside an action, by their exact name:
    `$sformatf` (which writes nothing) does not stop the comparison, while `$sformat` (which writes its first
    argument) does. Found in the review: a prefix test refused `$sformatf`.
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
