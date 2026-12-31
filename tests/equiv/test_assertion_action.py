"""The action of an assertion is logic the engine does not see (#263).

The slang front end of Yosys turns an immediate assertion into a `$check` cell and drops its action, on both
sides. A raw splice that changed `hit <= 1'b1` to `hit <= 1'b0` in the `else` action of
`assert (d) else hit <= 1'b1;` was answered "proved", although `hit` differs when `d` is 0.

AA1 A compared module that holds an assertion (immediate or concurrent, or `expect`) whose pass or `else`
    action does anything but call the display, severity or finish system tasks (`$display`, `$error`,
    `$fatal`, `$finish`, ...) answers "error", never "proved" or "refuted". The detail names the assertion's
    file and line. This holds whichever side holds such an assertion.
AA2 An assertion whose action only calls those tasks, or that has no action, changes nothing: the answer is as
    the logic says.
"""

from __future__ import annotations

import pytest

from override_design import Design, records

pytestmark = pytest.mark.equiv

TOP = (
    "module top (input logic clk, input logic d, output logic hit);\n"
    "  leaf u (.clk(clk), .d(d), .hit(hit));\nendmodule\n"
)


def leaf(action: str) -> str:
    return (
        "module leaf (input logic clk, input logic d, output logic hit);\n"
        f"  always_ff @(posedge clk) begin hit <= d; assert (d) {action} end\n"
        "endmodule\n"
    )


def judge(tmp_path, action: str, old: bytes, new: bytes):
    d = Design(tmp_path / "d", {"leaf": leaf(action), "top": TOP})
    v = d.vet()
    d.replace(v, "leaf", old, new)
    return v.finish()


def test_a_changed_action_is_not_proved(tmp_path):
    """AA1: the case of the issue."""
    result = judge(tmp_path, "else hit <= 1'b1;", b"hit <= 1'b1;", b"hit <= 1'b0;")
    assert records(result) == [("leaf", "error")], result.report()
    assert not result.ok
    assert "leaf.sv:2" in result.report(), result.report()


def test_an_action_on_one_side_only_is_not_proved(tmp_path):
    """AA1: the edit adds the action."""
    result = judge(tmp_path, 'else $error("x");', b'$error("x");', b"hit <= 1'b1;")
    assert records(result) == [("leaf", "error")], result.report()


def test_a_pass_action_is_logic_too(tmp_path):
    """AA1."""
    result = judge(tmp_path, 'hit <= 1\'b0; else $error("x");', b"hit <= d;", b"hit <= ~d;")
    assert records(result) == [("leaf", "error")], result.report()


@pytest.mark.parametrize("action", ['else $error("x");', 'else begin $display("a"); $fatal(1, "b"); end', ""])
def test_a_reporting_action_changes_nothing(tmp_path, action):
    """AA2."""
    result = judge(tmp_path, action + ";" if action == "" else action, b"hit <= d;", b"hit <= ~d;")
    assert records(result) == [("leaf", "refuted")], result.report()
