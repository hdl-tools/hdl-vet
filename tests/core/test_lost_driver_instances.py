"""A driver lost in one instance of a module that another instance still drives (issue #180).

The scans of #58 and #117 join every instance of a module under the name of the module: a signal
counts as driven when one instance drives it. A run that changes one of two instances can take the
driver of a signal in that instance only. The other instance hid the loss, and the sign-off said ok:

    module gm #(parameter int MODE = 0) (input logic a, output logic y);
      if (MODE != 1) begin : g0
        assign y = a;
      end
    endmodule
    module top (input logic a, output logic [1:0] y);
      gm #(.MODE(0)) u_g (.a(a), .y(y[0]));
      gm #(.MODE(0)) u_h (.a(a), .y(y[1]));
    endmodule

`set_param("MODE", 1, was=0)` on `u_g`: `u_g.y` has no driver, `top.y[0]` reads it, and the
compiler reports nothing. The owner decided on 2026-11-29 to count the instances.

RULES

K1  For each signal of a module the sign-off counts the instances whose body declares the signal
    and leaves it without a driver, before the run and after it. When the count rises and
    something reads the signal, the sign-off is not ok. The parameter values of the other
    instances do not matter.
K2  The same holds for a signal of a generate block, under its scoped name (`g.mid`). A signal of
    the module body and a signal of a block stay two signals (rule H7).
K3  The report has one line for such a signal:
    `driver lost: signal 'SIG' of module MODULE, instances with no driver:N -> M`.
    The result holds it in `undriven_rise` as `(module, signal, before, after)`. A signal that no
    instance drives after the run and that one drove before is reported as before this part, in
    `lost_drivers` and with the line `last driver removed`. It is not in `undriven_rise` too.
K4  A run that adds an instance is counted like any other run. When the parameters of the new
    instance leave a read signal without a driver, the count rises and the run is reported.
K5  A signal that nothing reads is not reported. What counts as read is what the scans of #58
    and #117 take: the same judgement, not a second one.
K6  A run that does not raise a count adds nothing to the report. A design can have an instance
    without a driver for the signal before the run. A run can give an instance its driver back.
K7  The count costs no walk of the instances for each signal. `tests/perf/test_driver_scan_cost.py`
    and rule H8 hold as they are.

STATED LIMITS

- The count is one number for each signal. A run that takes the driver in one instance and gives
  one to another instance leaves the count as it was, and the sign-off does not see it. The last
  test of this file pins that.
- The instances that share parameter values share one body in the compiler. A driver that
  reaches one of them from outside, by a hierarchical assignment, counts for each of them.
  test_lost_driver_instances_review.py pins that.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from hdl_vet.ops import Vet
from hdl_vet.session import Session
from no_comparison import no_comparison  # noqa: F401

BODY = (
    "module gm #(parameter int MODE = 0) (input logic a, output logic y);\n"
    "  if (MODE != 1) begin : g0\n"
    "    assign y = a;\n"
    "  end\n"
    "endmodule\n"
)
BLOCK = (
    "module gm #(parameter int MODE = 0) (input logic a, output logic y);\n"
    "  if (1) begin : g\n"
    "    logic mid;\n"
    "    if (MODE != 1) begin : h\n"
    "      assign mid = a;\n"
    "    end\n"
    "  end\n"
    "  assign y = g.mid;\n"
    "endmodule\n"
)
UNREAD = (
    "module gm #(parameter int MODE = 0) (input logic a, output logic y);\n"
    "  logic spare;\n"
    "  if (MODE != 1) begin : g0\n"
    "    assign spare = a;\n"
    "  end\n"
    "  assign y = a;\n"
    "endmodule\n"
)
SIGNAL = {BODY: "y", BLOCK: "g.mid"}


def line(signal: str, before: int, after: int) -> str:
    return f"driver lost: signal '{signal}' of module gm, instances with no driver:{before} -> {after}"


def top(*modes: int, extra: str = "") -> str:
    insts = "".join(f"  gm #(.MODE({mode})) u{i} (.a(a), .y(y[{i}]));\n" for i, mode in enumerate(modes))
    return f"module top (input logic a, output logic [{len(modes) - 1}:0] y);\n{extra}{insts}endmodule\n"


def build(root: Path, gm: str, top_text: str) -> Vet:
    (root / "rtl").mkdir(parents=True)
    files = {"gm": gm, "top": top_text}
    for name, text in files.items():
        (root / "rtl" / f"{name}.sv").write_bytes(text.encode())
    filelist = root / "design.f"
    filelist.write_bytes("".join(f"rtl/{name}.sv\n" for name in files).encode())
    return Vet(Session(filelist, top="top"))


def switch(vet: Vet, instance: str, value: int, was: int) -> None:
    vet.module("top").instance(instance).set_param("MODE", value, was=was)


# --- K1, K2, K3 -------------------------------------------------------------------------------------


@pytest.mark.parametrize("gm", [BODY, BLOCK], ids=["module-body", "generate-block"])
@pytest.mark.parametrize("other", [0, 3], ids=["the-same-values", "other-values"])
def test_a_driver_lost_in_one_of_two_instances_is_reported(tmp_path, gm, other):
    """Before this part the sign-off said ok: the other instance still drives the signal."""
    vet = build(tmp_path / "d", gm, top(0, other))
    switch(vet, "u0", 1, was=0)
    result = vet.finish()
    assert not result.ok, result.report()
    assert line(SIGNAL[gm], 0, 1) in result.report(), result.report()
    assert result.undriven_rise == [("gm", SIGNAL[gm], 0, 1)]
    assert result.lost_drivers == []


def test_one_changed_instance_of_twenty_is_reported(tmp_path):
    vet = build(tmp_path / "d", BODY, top(*[0] * 20))
    switch(vet, "u7", 1, was=0)
    result = vet.finish()
    assert not result.ok, result.report()
    assert line("y", 0, 1) in result.report(), result.report()


def test_the_count_before_the_run_is_in_the_line(tmp_path):
    vet = build(tmp_path / "d", BODY, top(0, 1, 0))
    switch(vet, "u2", 1, was=0)
    result = vet.finish()
    assert not result.ok, result.report()
    assert line("y", 1, 2) in result.report(), result.report()


@pytest.mark.parametrize("gm", [BODY, BLOCK], ids=["module-body", "generate-block"])
def test_a_signal_that_no_instance_drives_now_is_reported_as_before(tmp_path, gm):
    vet = build(tmp_path / "d", gm, top(0))
    switch(vet, "u0", 1, was=0)
    result = vet.finish()
    assert not result.ok, result.report()
    assert result.lost_drivers == [("gm", SIGNAL[gm])]
    assert result.undriven_rise == []
    assert "last driver removed" in result.report(), result.report()
    assert "driver lost:" not in result.report(), result.report()


# --- K4 ---------------------------------------------------------------------------------------------


def test_an_added_instance_that_leaves_a_read_signal_without_a_driver_is_reported(tmp_path):
    vet = build(tmp_path / "d", BODY, top(0, extra="  logic t;\n"))
    vet.module("top").insert_text("  gm #(.MODE(1)) u_n (.a(a), .y(t));", after="u0", waiver="a test of the count")
    result = vet.finish()
    assert not result.ok, result.report()
    assert line("y", 0, 1) in result.report(), result.report()


# --- K5 ---------------------------------------------------------------------------------------------


def test_a_signal_that_nothing_reads_is_not_reported(tmp_path):
    vet = build(tmp_path / "d", UNREAD, top(0, 0))
    switch(vet, "u0", 1, was=0)
    result = vet.finish()
    assert "spare" not in result.report(), result.report()
    assert result.undriven_rise == []


# --- K6 ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("gm", [BODY, BLOCK], ids=["module-body", "generate-block"])
def test_an_instance_without_a_driver_in_the_input_design_is_not_reported(tmp_path, gm):
    vet = build(tmp_path / "d", gm, top(0, 1))
    vet.module("top").add_wire("spare")
    result = vet.finish()
    assert result.ok, result.report()
    assert result.undriven_rise == []


@pytest.mark.parametrize("gm", [BODY, BLOCK], ids=["module-body", "generate-block"])
def test_a_run_that_gives_an_instance_its_driver_back_is_not_reported(tmp_path, gm):
    vet = build(tmp_path / "d", gm, top(0, 1))
    switch(vet, "u1", 0, was=1)
    result = vet.finish()
    assert "driver" not in result.report(), result.report()
    assert result.undriven_rise == []


# --- the stated limit -------------------------------------------------------------------------------


def test_a_driver_that_moves_from_one_instance_to_another_is_not_seen(tmp_path):
    """Stated limit: the count is 1 before and 1 after, and `u0.y` has lost its driver."""
    vet = build(tmp_path / "d", BODY, top(0, 1))
    switch(vet, "u0", 1, was=0)
    switch(vet, "u1", 0, was=1)
    result = vet.finish()
    assert "driver" not in result.report(), result.report()
