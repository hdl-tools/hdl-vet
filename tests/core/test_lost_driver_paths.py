"""A driver lost in one instance of a module, found by the path of the instance (#180, #186).

The scans of #58 and #117 join every instance of a module under the name of the module: a signal
counts as driven when one instance drives it. A run that changes one of two instances can take the
driver of a signal in that instance only, and the other instance hides the loss:

    module gm #(parameter int MODE = 0) (input logic a, output logic y);
      if (MODE != 1) begin : g0
        assign y = a;
      end
    endmodule
    module top (input logic a, output logic [1:0] y);
      gm #(.MODE(0)) u0 (.a(a), .y(y[0]));
      gm #(.MODE(0)) u1 (.a(a), .y(y[1]));
    endmodule

`set_param("MODE", 1, was=0)` on `u0`: `u0.y` has no driver, `top.y[0]` reads it, and the compiler
reports nothing. Issue #180 closed this with one count for each signal: the instances that leave
it without a driver, before and after. Its review showed what one number cannot see: a driver
that moves from one instance to another, an instance without a driver that goes while another
loses its driver, and a driver that reaches one instance from outside (#186). The owner decided
on 2026-12-03 to compare by the path of the instance. This file replaces the rules K1 to K8 of
#180, and their two test files are gone.

WHAT THE COMPILER HOLDS, measured with pyslang 12.1.0

Instances with the same parameter values share one analysed body, the canonical one. The drivers
inside the module are on that body only. A driver that reaches one instance from outside, through
the port of an interface or by a hierarchical name, is on the body of that instance: on the
canonical body when it aims at the canonical instance, and on the instance's own body otherwise.
So a driver from outside on the canonical body is the driver of the canonical instance alone.
The children of the second of two like parents have no analysed body at all. They are as their
likes under the analysed parent.

RULES

U1  For each instance, by its hierarchical path (`top.u0`), the sign-off knows the signals of its
    module body and of its generate blocks that have no driver in that instance, before the run
    and after it. A signal that has no driver after the run in an instance, and that had one in
    the instance of that path before, fails the sign-off when something reads it.
U2  The same holds for a signal of a generate block, under its scoped name (`g.mid`). A signal of
    the module body and a signal of a block stay two signals (rule H7).
U3  The report has one line for each such signal and instance:
    `driver lost: signal 'SIG' of instance PATH (module MODULE) has no driver`.
    The result holds them in `undriven_instances` as `(path, module, signal)`, sorted. A signal
    that no instance drives after the run and that one drove before is reported as before, in
    `lost_drivers` and with the line `last driver removed`. It is not in `undriven_instances` too.
U4  An instance that the design did not have before the run, by its path, is new. A signal that
    it leaves without a driver is reported when something reads it, with the same line.
U5  A signal that nothing reads is not reported. What counts as read is what the scans of #58
    and #117 take, for the module: the same judgement, not a second one.
U6  A signal that had no driver in the instance of that path before the run is not reported. A
    run that gives an instance its driver back is not reported.
U7  The other instances do not matter. A driver that moves from one instance to another is
    reported for the instance that lost it. An instance without a driver that the run removes
    hides nothing.
U8  A driver from outside the body counts for the instance that it reaches, and for no other.
    A signal of an interface that a module drives through a port is a signal of that instance
    of the interface. An assignment by a hierarchical name drives the instance that it names.
U9  An instance under the second of two like parents is judged as its like under the analysed
    parent (rule K8 of #180): never from its own body, which has no drivers at all.
U10 The cost is one walk of the instances. Nothing is walked for each signal
    (`tests/perf/test_driver_scan_cost.py`), and rule H8 holds as it is.

STATED LIMITS

- Whether something reads a signal is judged for the module, not for the instance. A run that
  adds an instance with an open output that has no driver is reported when another instance
  connects that output. This is a wrong failure, not a wrong ok.
- An instance is known by its path. A run that moves an instance into another scope, or gives
  it another name, makes a new instance of it: a signal that it left without a driver before
  the run is then reported (U4).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from hdl_vet.ops import Vet
from hdl_vet.session import Session
from hdl_vet.slang_adapter import Design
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
MID = (
    "module mid #(parameter int P = 0) (input logic a, output logic y);\n"
    "  gm #(.MODE(P)) u (.a(a), .y(y));\n"
    "endmodule\n"
)
BUS = (
    "interface bus_if;\n"
    "  logic x;\n"
    "  modport p (output x);\n"
    "  modport c (input x);\n"
    "endinterface\n"
    "module prod #(parameter int MODE = 0) (input logic a, bus_if.p b);\n"
    "  if (MODE != 1) begin : g0\n"
    "    assign b.x = a;\n"
    "  end\n"
    "endmodule\n"
    "module cons (bus_if.c b, output logic y);\n"
    "  assign y = b.x;\n"
    "endmodule\n"
)
BUS_TOP = (
    "  bus_if b0 ();\n  bus_if b1 ();\n"
    "  prod #(.MODE(0)) p0 (.a(a), .b(b0));\n  prod #(.MODE(0)) p1 (.a(a), .b(b1));\n"
    "  cons c0 (.b(b0), .y(y[0]));\n  cons c1 (.b(b1), .y(y[1]));\n"
)
WIRE = "module gm (input logic a, output logic y);\n  wire u;\n  assign u = a;\n  assign y = u;\nendmodule\n"


def line(path: str, signal: str, module: str = "gm") -> str:
    return f"driver lost: signal '{signal}' of instance {path} (module {module}) has no driver"


def body(text: str, width: int = 2) -> str:
    return f"module top (input logic a, output logic [{width - 1}:0] y);\n{text}endmodule\n"


def top(*modes: int, extra: str = "") -> str:
    insts = "".join(f"  gm #(.MODE({mode})) u{i} (.a(a), .y(y[{i}]));\n" for i, mode in enumerate(modes))
    return body(extra + insts, len(modes))


def build(root: Path, top_text: str, *others: str) -> Vet:
    (root / "rtl").mkdir(parents=True)
    files = {f"m{i}": text for i, text in enumerate(others)} | {"top": top_text}
    for name, text in files.items():
        (root / "rtl" / f"{name}.sv").write_bytes(text.encode())
    filelist = root / "design.f"
    filelist.write_bytes("".join(f"rtl/{name}.sv\n" for name in files).encode())
    return Vet(Session(filelist, top="top"))


def switch(vet: Vet, instance: str, value: int, was: int, param: str = "MODE") -> None:
    vet.module("top").instance(instance).set_param(param, value, was=was)


both = pytest.mark.parametrize("gm", [BODY, BLOCK], ids=["module-body", "generate-block"])

# --- U1, U2, U3 -------------------------------------------------------------------------------------


@both
@pytest.mark.parametrize("other", [0, 3], ids=["the-same-values", "other-values"])
def test_a_driver_lost_in_one_of_two_instances_is_reported(tmp_path, gm, other):
    """Before #180 the sign-off said ok: the other instance still drives the signal."""
    vet = build(tmp_path / "d", top(0, other), gm)
    switch(vet, "u0", 1, was=0)
    result = vet.finish()
    assert not result.ok, result.report()
    assert line("top.u0", SIGNAL[gm]) in result.report(), result.report()
    assert result.undriven_instances == [("top.u0", "gm", SIGNAL[gm])]
    assert result.lost_drivers == []


def test_one_changed_instance_of_twenty_is_reported(tmp_path):
    vet = build(tmp_path / "d", top(*[0] * 20), BODY)
    switch(vet, "u7", 1, was=0)
    result = vet.finish()
    assert not result.ok, result.report()
    assert result.undriven_instances == [("top.u7", "gm", "y")]


def test_two_instances_that_lose_the_driver_have_a_line_each(tmp_path):
    vet = build(tmp_path / "d", top(0, 0, 3), BODY)
    switch(vet, "u1", 1, was=0)
    switch(vet, "u0", 1, was=0)
    result = vet.finish()
    assert result.undriven_instances == [("top.u0", "gm", "y"), ("top.u1", "gm", "y")]
    assert line("top.u0", "y") in result.report() and line("top.u1", "y") in result.report(), result.report()


@both
def test_a_signal_that_no_instance_drives_now_is_reported_as_before(tmp_path, gm):
    vet = build(tmp_path / "d", top(0), gm)
    switch(vet, "u0", 1, was=0)
    result = vet.finish()
    assert not result.ok, result.report()
    assert result.lost_drivers == [("gm", SIGNAL[gm])]
    assert result.undriven_instances == []
    assert "last driver removed" in result.report(), result.report()
    assert "driver lost:" not in result.report(), result.report()


# --- U4 ---------------------------------------------------------------------------------------------


def test_a_new_instance_that_leaves_a_read_signal_without_a_driver_is_reported(tmp_path):
    vet = build(tmp_path / "d", top(0, extra="  logic t;\n"), BODY)
    vet.module("top").insert_text("  gm #(.MODE(1)) u_n (.a(a), .y(t));", after="u0", waiver="a test of the paths")
    result = vet.finish()
    assert not result.ok, result.report()
    assert result.undriven_instances == [("top.u_n", "gm", "y")]


# --- U5, U6 -----------------------------------------------------------------------------------------


def test_a_signal_that_nothing_reads_is_not_reported(tmp_path):
    vet = build(tmp_path / "d", top(0, 0), UNREAD)
    switch(vet, "u0", 1, was=0)
    result = vet.finish()
    assert "spare" not in result.report(), result.report()
    assert result.undriven_instances == []


@both
def test_an_instance_without_a_driver_in_the_input_design_is_not_reported(tmp_path, gm):
    vet = build(tmp_path / "d", top(0, 1), gm)
    vet.module("top").add_wire("spare")
    result = vet.finish()
    assert result.ok, result.report()
    assert result.undriven_instances == []


@both
def test_a_run_that_gives_an_instance_its_driver_back_is_not_reported(tmp_path, gm):
    vet = build(tmp_path / "d", top(0, 1), gm)
    switch(vet, "u1", 0, was=1)
    result = vet.finish()
    assert "driver" not in result.report(), result.report()
    assert result.undriven_instances == []


# --- U7 ---------------------------------------------------------------------------------------------


def test_a_driver_that_moves_from_one_instance_to_another_is_reported(tmp_path):
    """One count for each signal was 1 before and 1 after (#186)."""
    vet = build(tmp_path / "d", top(0, 1), BODY)
    switch(vet, "u0", 1, was=0)
    switch(vet, "u1", 0, was=1)
    result = vet.finish()
    assert not result.ok, result.report()
    assert result.undriven_instances == [("top.u0", "gm", "y")]


def test_an_instance_without_a_driver_that_goes_hides_nothing(tmp_path):
    """One count for each signal was 1 before and 1 after (#186)."""
    insts = (
        "  gm #(.MODE(0)) u0 (.a(a), .y(y[0]));\n"
        "  gm #(.MODE(1)) u1 (.a(a), .y());\n"
        "  gm #(.MODE(0)) u2 (.a(a), .y(y[1]));\n"
    )
    vet = build(tmp_path / "d", body(insts), BODY)
    vet.module("top").remove_instance("u1")
    switch(vet, "u0", 1, was=0)
    result = vet.finish()
    assert not result.ok, result.report()
    assert result.undriven_instances == [("top.u0", "gm", "y")]


# --- U8 ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("which", ["0", "1"])
def test_a_signal_of_an_interface_is_a_signal_of_that_instance(tmp_path, which):
    """`b0` and `b1` share one body. The driver comes through the port of `prod` (#186)."""
    vet = build(tmp_path / "d", body(BUS_TOP), BUS)
    switch(vet, f"p{which}", 1, was=0)
    result = vet.finish()
    assert not result.ok, result.report()
    assert result.undriven_instances == [(f"top.b{which}", "bus_if", "x")]
    assert result.lost_drivers == []


def test_an_interface_that_keeps_its_drivers_is_not_reported(tmp_path):
    vet = build(tmp_path / "d", body(BUS_TOP), BUS)
    vet.module("top").add_wire("spare")
    result = vet.finish()
    assert result.ok, result.report()


@pytest.mark.parametrize("named", ["k0", "k1"])
def test_a_driver_by_a_hierarchical_name_drives_the_instance_that_it_names(tmp_path, named):
    """The run takes the driver inside `gm`. The other instance has no driver left (#186)."""
    other = {"k0": "k1", "k1": "k0"}[named]
    text = f"  gm k0 (.a(a), .y(y[0]));\n  gm k1 (.a(a), .y(y[1]));\n  assign {named}.u = a;\n"
    vet = build(tmp_path / "d", body(text), WIRE)
    vet.module("gm", instances=2).remove_assign("u")
    result = vet.finish()
    assert not result.ok, result.report()
    assert result.undriven_instances == [(f"top.{other}", "gm", "u")]


# --- U9 ---------------------------------------------------------------------------------------------


def test_a_driver_lost_under_one_of_two_like_parents_is_reported(tmp_path):
    text = "  mid #(.P(0)) m0 (.a(a), .y(y[0]));\n  mid #(.P(0)) m1 (.a(a), .y(y[1]));\n"
    vet = build(tmp_path / "d", body(text), BODY, MID)
    switch(vet, "m1", 1, was=0, param="P")
    result = vet.finish()
    assert not result.ok, result.report()
    assert result.undriven_instances == [("top.m1.u", "gm", "y")]


def test_a_second_like_parent_that_a_run_adds_is_not_reported(tmp_path):
    """The child of the new parent has no analysed body: every net of it looked undriven."""
    vet = build(tmp_path / "d", body("  mid m0 (.a(a), .y(y[0]));\n  assign y[1] = a;\n"), BODY, MID)
    vet.module("top").insert_text("  logic t;\n  mid m1 (.a(a), .y(t));", after="m0", waiver="a test of the paths")
    result = vet.finish()
    assert "driver lost" not in result.report(), result.report()
    assert result.undriven_instances == []


def test_a_design_with_two_like_parents_is_ok_when_nothing_is_lost(tmp_path):
    text = "  mid m0 (.a(a), .y(y[0]));\n  mid m1 (.a(a), .y(y[1]));\n"
    vet = build(tmp_path / "d", body(text), BODY, MID)
    vet.module("top").add_wire("spare")
    assert vet.finish().ok


# --- U10 --------------------------------------------------------------------------------------------


def test_a_run_that_loses_no_driver_does_not_list_the_declared_signals(tmp_path, monkeypatch):
    def never(self):
        raise AssertionError("the declared signals of the generate blocks were listed")

    vet = build(tmp_path / "d", top(0, 0), BLOCK)
    vet.module("top").add_wire("spare")
    monkeypatch.setattr(Design, "generated_declared", never)
    assert vet.finish().ok


# --- the stated limits ------------------------------------------------------------------------------


def test_a_new_instance_with_an_open_output_without_a_driver_is_reported(tmp_path):
    """Stated limit: nothing reads `u9.y`, and the run is reported, because `u0` connects `y`."""
    vet = build(tmp_path / "d", body("  gm #(.MODE(0)) u0 (.a(a), .y(y[0]));\n  assign y[1] = a;\n"), BODY)
    vet.module("top").insert_text("  gm #(.MODE(1)) u9 (.a(a), .y());", after="u0", waiver="a test of the paths")
    result = vet.finish()
    assert result.undriven_instances == [("top.u9", "gm", "y")]


def test_an_instance_that_gets_another_name_is_a_new_instance(tmp_path):
    """Stated limit: `u1` had no driver for `y` before the run, and `u1b` is the same instance."""
    vet = build(tmp_path / "d", top(0, 1, extra="  logic t;\n"), BODY)
    vet.module("top").insert_text("  gm #(.MODE(1)) u1b (.a(a), .y(t));", after="u0", waiver="a test of the paths")
    result = vet.finish()
    assert result.undriven_instances == [("top.u1b", "gm", "y")]
