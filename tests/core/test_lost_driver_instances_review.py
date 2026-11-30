"""The count of instances without a driver: what the review found (issue #180).

The review of rules K1 to K7 (test_lost_driver_instances.py) ran without Yosys. It found three
wrong ok and two wrong failures, no crash and no cost of the kind that rule K7 excludes. One wrong
ok and one wrong failure had one cause, and rule K8 closes both. The others are stated limits.

RULES

K8  The count takes every instance from a body that the compiler analysed. When two parent
    instances are alike, the compiler analyses the children of one of them only. An instance
    under the other parent counts as its like under the analysed parent does: it is not judged
    from its own body, which has no drivers at all. So a driver lost under one of two like
    parents is reported, and a run that adds a second like parent is not.

STATED LIMITS

- The count is one number for each signal. A run that lowers it in one place and raises it in
  another place leaves it as it was. A driver can move between two instances (the test in
  test_lost_driver_instances.py). An instance without a driver can also go, by `remove_instance`
  or by a generate block that is switched off, while another instance loses its driver.
- A signal of an interface that a module drives through a port is not counted for each instance
  of the interface. Two instances of an interface with the same parameter values share one
  body, and the driver from outside is not seen on it.
- An assignment by a hierarchical name into one instance (`assign k0.u = b;`) counts as a driver
  for each instance that shares the body of that instance. The second, narrow review found it.
  A run that takes the other driver of the signal is then not seen for the other instances.
- Whether something reads a signal is judged for the module, not for the instance, as the scans
  of #58 and #117 do. A run that adds an instance with an open output that has no driver is
  reported when another instance connects that output.
"""

from __future__ import annotations

from pathlib import Path

from hdl_vet.ops import Vet
from hdl_vet.session import Session
from no_comparison import no_comparison  # noqa: F401

GM = (
    "module gm #(parameter int MODE = 0) (input logic a, output logic y);\n"
    "  if (MODE != 1) begin : g0\n"
    "    assign y = a;\n"
    "  end\n"
    "endmodule\n"
)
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


def build(root: Path, top: str, *others: str) -> Vet:
    (root / "rtl").mkdir(parents=True)
    files = {f"m{i}": text for i, text in enumerate(others)} | {"top": top}
    for name, text in files.items():
        (root / "rtl" / f"{name}.sv").write_bytes(text.encode())
    filelist = root / "design.f"
    filelist.write_bytes("".join(f"rtl/{name}.sv\n" for name in files).encode())
    return Vet(Session(filelist, top="top"))


def top(body: str, width: int = 2) -> str:
    return f"module top (input logic a, output logic [{width - 1}:0] y);\n{body}endmodule\n"


# --- K8 ---------------------------------------------------------------------------------------------


def test_a_driver_lost_under_one_of_two_like_parents_is_reported(tmp_path):
    """The review saw ok: the child of the second parent counted as without a driver before the run."""
    vet = build(
        tmp_path / "d",
        top("  mid #(.P(0)) m0 (.a(a), .y(y[0]));\n  mid #(.P(0)) m1 (.a(a), .y(y[1]));\n"),
        GM,
        MID,
    )
    vet.module("top").instance("m0").set_param("P", 1, was=0)
    result = vet.finish()
    assert not result.ok, result.report()
    assert result.undriven_rise == [("gm", "y", 0, 1)]


def test_a_second_like_parent_that_a_run_adds_is_not_reported(tmp_path):
    """The review saw `driver lost` for the input `a` and for `y` of the child of the new parent."""
    vet = build(tmp_path / "d", top("  mid m0 (.a(a), .y(y[0]));\n  assign y[1] = a;\n"), GM, MID)
    vet.module("top").insert_text("  logic t;\n  mid m1 (.a(a), .y(t));", after="m0", waiver="a test of the count")
    result = vet.finish()
    assert "driver lost" not in result.report(), result.report()
    assert result.undriven_rise == []


def test_the_input_design_with_two_like_parents_counts_nothing(tmp_path):
    vet = build(tmp_path / "d", top("  mid m0 (.a(a), .y(y[0]));\n  mid m1 (.a(a), .y(y[1]));\n"), GM, MID)
    plain, scoped = vet.session.design.undriven_counts()
    assert not scoped and {module for module, _ in plain} <= {"top"}, plain
    vet.module("top").add_wire("spare")
    assert vet.finish().ok


# --- the stated limits ------------------------------------------------------------------------------


def test_an_instance_without_a_driver_that_goes_hides_a_lost_driver(tmp_path):
    """Stated limit: the count is 1 before and 1 after, and `u0.y` has lost its driver."""
    insts = (
        "  gm #(.MODE(0)) u0 (.a(a), .y(y[0]));\n"
        "  gm #(.MODE(1)) u1 (.a(a), .y());\n"
        "  gm #(.MODE(0)) u2 (.a(a), .y(y[1]));\n"
    )
    vet = build(tmp_path / "d", top(insts), GM)
    vet.module("top").remove_instance("u1")
    vet.module("top").instance("u0").set_param("MODE", 1, was=0)
    result = vet.finish()
    assert "driver lost" not in result.report(), result.report()
    assert "last driver" not in result.report(), result.report()


def test_a_signal_of_an_interface_is_not_counted_for_each_instance(tmp_path):
    """Stated limit: `b1.x` has no driver after the run, `c1` reads it, and nothing is said."""
    body = (
        "  bus_if b0 ();\n  bus_if b1 ();\n"
        "  prod #(.MODE(0)) p0 (.a(a), .b(b0));\n  prod #(.MODE(0)) p1 (.a(a), .b(b1));\n"
        "  cons c0 (.b(b0), .y(y[0]));\n  cons c1 (.b(b1), .y(y[1]));\n"
    )
    vet = build(tmp_path / "d", top(body), BUS)
    vet.module("top").instance("p1").set_param("MODE", 1, was=0)
    result = vet.finish()
    assert "driver" not in result.report(), result.report()


def test_a_driver_by_a_hierarchical_name_counts_for_each_like_instance(tmp_path):
    """Stated limit: `k1.u` has no driver after the run, `top.y[1]` reads it, and nothing is said."""
    gm = "module gm (input logic a, output logic y);\n  wire u;\n  assign u = a;\n  assign y = u;\nendmodule\n"
    body = "  gm k0 (.a(a), .y(y[0]));\n  gm k1 (.a(a), .y(y[1]));\n  assign k0.u = a;\n"
    vet = build(tmp_path / "d", top(body), gm)
    vet.module("gm", instances=2).remove_assign("u")
    result = vet.finish()
    assert result.undriven_rise == [] and result.lost_drivers == [], result.report()


def test_an_added_instance_with_an_open_output_without_a_driver_is_reported(tmp_path):
    """Stated limit: nothing reads `u9.y`, and the run is reported, because `u0` connects `y`."""
    vet = build(tmp_path / "d", top("  gm #(.MODE(0)) u0 (.a(a), .y(y[0]));\n  assign y[1] = a;\n"), GM)
    vet.module("top").insert_text("  gm #(.MODE(1)) u9 (.a(a), .y());", after="u0", waiver="a test of the count")
    result = vet.finish()
    assert result.undriven_rise == [("gm", "y", 0, 1)]
