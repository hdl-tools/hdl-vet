"""A lost driver by the path of the instance: what the review found (issue #186).

The review took the build of rules U1 to U10 (test_lost_driver_paths.py), without Yosys. It found
three wrong ok, one wrong failure and one fault that made a run hang. No call raised.

RULES

U11 The facts of an instance are the facts of its own body, and every instance of the design has
    its facts. The build under review kept what it knew of a body under a number that the
    compiler binding gives to a short-lived object. Two bodies got one number, one after the
    other. An instance then had the signals of another module, its children were missing, and
    one run did not end. What is kept of a body is kept under a name that stays: its path.
U12 The children of a like parent are walked too. For `mid m0, m1` with a child `u` each, the
    facts hold `top.m1.u`, and they are those of `top.m0.u` (U9) with one difference: a driver
    from outside that reaches `top.m0.u` is the driver of `top.m0.u` alone (U8). `top.m1.u` has
    it only when it reaches `top.m1.u` itself.
U13 A module that the model of the design cannot describe is not passed over. A module declared
    inside another module is one. Nothing can say whether its signal is read, so a signal of it
    that lost its driver is reported.
U14 An inout port of a new instance is not reported. Its driver can stand on the other side of
    the connection, and the body of the instance does not show it. An inout port that had a
    driver inside the instance before the run and has none after it is reported as before.
U15 (second review) A driver that stands in a like parent and reaches a child of it is a driver
    of that child in each of the like parents: an assignment by a name that goes down
    (`assign c.q = a;`), or a sibling that drives an interface of the parent through a port.
    For the twin it comes from outside the child, and it comes from inside the part of the
    design that the like parents share. Only a driver from outside that part is the twin's alone.
U16 (third review) A twin can itself be the second of two like children (`s0`, `s1` in one
    parent). A driver from outside counts for an instance only when it reaches the twin of
    that instance: it stands on the twin's own body, never on the body that the twin shares
    with its like. From the shared body the instance takes the drivers inside the module only.
U17 (fourth review, which compared 1200 random designs with a copy in which no two instances
    are alike) The like of a child can stand outside the like parents: `mid c` in `top` is the
    analysed one, and `top.p0.k`, `top.p1.k` are likes of it. The children below such a child
    are paired with the children of that analysed body, and the shared part of U15 is from
    there on that body, not the like parents above.

STATED LIMITS

- The compiler analyses one body for the instances that are alike. An instance without an
  analysed body of its own that drives a signal of an interface through a port leaves no
  record of that driver when the analysed like of it is connected to another interface. The
  signal then counts as without a driver. A run that makes such an instance is reported (the
  last test pins that), and a driver that such a signal loses later is not seen. In the
  random designs of the fourth review 13 of 1200 differed, each of them a wrong failure.

- U13 reports a signal of such a module also when nothing reads it. The last test pins that.
- U14: an inout port of a new instance that nothing drives, inside or outside, is not reported.
  An inout port that lost its driver inside the instance is reported also when the other side
  of the connection still drives it, and also when nothing reads it. A wrong failure.
- Seen by the second review and not run through a sign-off: the compiler records no driver
  for a net that `alias` joins to a driven one, so a new instance with such a net is reported.
  An unnamed generate block that a run adds gives the blocks after it other names (`genblk2`),
  and their signals then count as new.
- Not attacked by the review: checkers, more than one top module, `punch_port`, `connect`,
  `add_port`, a signal of an interface that two modules drive.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from hdl_vet.ops import Vet
from hdl_vet.session import Session
from no_comparison import no_comparison  # noqa: F401

WIRE = "module gm (input logic a, output logic y);\n  wire x;\n  assign x = a;\n  assign y = x;\nendmodule\n"
MID = "module mid (input logic a, output logic y);\n  gm u (.a(a), .y(y));\nendmodule\n"
NESTED = (
    "module wrap #(parameter int P = 0) (input logic a, output logic y);\n"
    "  module inner #(parameter int MODE = 0) (input logic a, output logic y);\n"
    "    if (MODE != 1) begin : g0\n"
    "      assign y = a;\n"
    "    end\n"
    "  endmodule\n"
    "  inner #(.MODE(P)) u (.a(a), .y(y));\n"
    "endmodule\n"
)
IO = "module io (inout wire p, output logic y);\n  assign y = p;\nendmodule\n"


def body(text: str, width: int = 2) -> str:
    return f"module top (input logic a, output logic [{width - 1}:0] y);\n{text}endmodule\n"


def build(root: Path, top_text: str, *others: str) -> Vet:
    (root / "rtl").mkdir(parents=True)
    files = {f"m{i}": text for i, text in enumerate(others)} | {"top": top_text}
    for name, text in files.items():
        (root / "rtl" / f"{name}.sv").write_bytes(text.encode())
    filelist = root / "design.f"
    filelist.write_bytes("".join(f"rtl/{name}.sv\n" for name in files).encode())
    return Vet(Session(filelist, top="top"))


# --- U11 --------------------------------------------------------------------------------------------


def many() -> tuple[str, list[str], dict[str, tuple[str, set[str]]]]:
    """Six leaf modules with a signal of their own without a driver, four parents, 24 parents in `top`."""
    leaves = [
        f"module leaf{i} (input logic a, output logic y);\n  logic s{i};\n  logic t{i};\n"
        f"  assign y = a ^ s{i} ^ t{i};\nendmodule\n"
        for i in range(6)
    ]
    mids = [
        f"module mid{j} (input logic a, output logic [2:0] y);\n"
        + "".join(f"  leaf{(j + k) % 6} c{k} (.a(a), .y(y[{k}]));\n" for k in range(3))
        + "endmodule\n"
        for j in range(4)
    ]
    insts = "".join(f"  mid{n % 4} m{n} (.a(a), .y(w{n}));\n" for n in range(24))
    wires = "".join(f"  logic [2:0] w{n};\n" for n in range(24))
    xor = ", ".join(f"w{n}" for n in range(24))
    top = f"module top (input logic a, output logic y);\n{wires}{insts}  assign y = ^{{{xor}}};\nendmodule\n"
    want: dict[str, tuple[str, set[str]]] = {}
    for n in range(24):
        want[f"top.m{n}"] = (f"mid{n % 4}", set())
        for k in range(3):
            leaf = (n % 4 + k) % 6
            want[f"top.m{n}.c{k}"] = (f"leaf{leaf}", {f"s{leaf}", f"t{leaf}"})
    return top, [*leaves, *mids], want


def test_every_instance_has_the_facts_of_its_own_module(tmp_path):
    top, others, want = many()
    vet = build(tmp_path / "d", top, *others)
    for _ in range(3):  # the fault came and went with the memory that the run before had left
        vet.session.refresh()
        facts = vet.session.design.instance_facts()
        got = {path: (f.module, set(f.undriven)) for path, f in facts.items() if path != "top"}
        assert got == want
        vet.module("top").add_wire(f"spare{_}")


def test_a_tree_of_like_parents_ends(tmp_path):
    """2955 instances in three levels of like parents. One run of the build under review did not end."""
    leaf = "module leaf (input logic a, output logic y);\n  assign y = a;\nendmodule\n"
    level = "module l{n} (input logic a, output logic y);\n  logic [13:0] w;\n{insts}  assign y = ^w;\nendmodule\n"
    mods = [leaf]
    for n, child in ((1, "leaf"), (2, "l1"), (3, "l2")):
        insts = "".join(f"  {child} c{k} (.a(a), .y(w[{k}]));\n" for k in range(14))
        mods.append(level.format(n=n, insts=insts))
    vet = build(tmp_path / "d", body("  l3 u (.a(a), .y(y[0]));\n  assign y[1] = a;\n"), *mods)
    facts = vet.session.design.instance_facts()
    assert len(facts) == 2 + 14 + 14 * 14 + 14 * 14 * 14
    assert all(not f.undriven for path, f in facts.items() if path != "top")


# --- U12 --------------------------------------------------------------------------------------------


def test_the_child_of_a_like_parent_has_its_facts(tmp_path):
    text = "  mid m0 (.a(a), .y(y[0]));\n  mid m1 (.a(a), .y(y[1]));\n"
    vet = build(tmp_path / "d", body(text), WIRE, MID)
    facts = vet.session.design.instance_facts()
    assert set(facts) == {"top", "top.m0", "top.m0.u", "top.m1", "top.m1.u"}
    assert facts["top.m1.u"].module == "gm" and not facts["top.m1.u"].undriven


def test_a_driver_from_outside_into_one_like_parent_does_not_drive_the_other(tmp_path):
    """The review saw ok: `top.m1.u.x` has no driver after the run, and `y` reads it."""
    text = "  mid m0 (.a(a), .y(y[0]));\n  mid m1 (.a(a), .y(y[1]));\n  assign m0.u.x = a;\n"
    vet = build(tmp_path / "d", body(text), WIRE, MID)
    vet.module("gm", instances=2).remove_assign("x")
    result = vet.finish()
    assert not result.ok, result.report()
    assert result.undriven_instances == [("top.m1.u", "gm", "x")]


# --- U13 --------------------------------------------------------------------------------------------


def test_a_module_inside_a_module_is_not_passed_over(tmp_path):
    """The review saw ok: `top.w0.u.y` has no driver after the run, and `wrap.y` reads it."""
    text = "  wrap #(.P(0)) w0 (.a(a), .y(y[0]));\n  wrap #(.P(0)) w1 (.a(a), .y(y[1]));\n"
    vet = build(tmp_path / "d", body(text), NESTED)
    vet.module("top").instance("w0").set_param("P", 1, was=0)
    result = vet.finish()
    assert not result.ok, result.report()
    assert ("top.w0.u", "inner", "y") in result.undriven_instances, result.report()


def test_the_last_driver_of_a_module_inside_a_module_is_reported(tmp_path):
    vet = build(tmp_path / "d", body("  wrap #(.P(0)) w0 (.a(a), .y(y[0]));\n  assign y[1] = a;\n"), NESTED)
    vet.module("top").instance("w0").set_param("P", 1, was=0)
    result = vet.finish()
    assert not result.ok, result.report()
    assert "driver" in result.report() and "inner" in result.report(), result.report()


# --- U14 --------------------------------------------------------------------------------------------


def test_an_inout_port_of_a_new_instance_is_not_reported(tmp_path):
    """The review saw `driver lost` for `p` of `top.i1`, and `w` has its driver."""
    text = "  wire w;\n  logic t;\n  assign w = a;\n  io i0 (.p(w), .y(y[0]));\n  assign y[1] = t;\n"
    vet = build(tmp_path / "d", body(text), IO)
    vet.module("top").insert_text("  io i1 (.p(w), .y(t));", after="i0", waiver="a test of the paths")
    result = vet.finish()
    assert "driver lost" not in result.report(), result.report()
    assert result.undriven_instances == []


def test_an_inout_port_that_loses_its_driver_inside_one_instance_is_reported(tmp_path):
    drv = (
        "module drv #(parameter int MODE = 0) (input logic a, inout wire p);\n"
        "  if (MODE != 1) begin : g0\n"
        "    assign p = a;\n"
        "  end\n"
        "endmodule\n"
    )
    text = (
        "  wire w0;\n  wire w1;\n"
        "  drv #(.MODE(0)) d0 (.a(a), .p(w0));\n  drv #(.MODE(0)) d1 (.a(a), .p(w1));\n"
        "  assign y = {w1, w0};\n"
    )
    vet = build(tmp_path / "d", body(text), drv)
    vet.module("top").instance("d0").set_param("MODE", 1, was=0)
    result = vet.finish()
    assert not result.ok, result.report()
    assert result.undriven_instances == [("top.d0", "drv", "p")]


# --- the stated limit of U13 ------------------------------------------------------------------------


def test_a_signal_of_a_module_inside_a_module_is_reported_also_when_nothing_reads_it(tmp_path):
    nested = NESTED.replace("      assign y = a;\n", "      assign spare = a;\n").replace(
        "    if (MODE != 1)", "    logic spare;\n    assign y = a;\n    if (MODE != 1)"
    )
    text = "  wrap #(.P(0)) w0 (.a(a), .y(y[0]));\n  wrap #(.P(0)) w1 (.a(a), .y(y[1]));\n"
    vet = build(tmp_path / "d", body(text), nested)
    vet.module("top").instance("w0").set_param("P", 1, was=0)
    assert ("top.w0.u", "inner", "spare") in vet.finish().undriven_instances


# --- U15: what the second review found --------------------------------------------------------------

CH = "module ch (output logic y);\n  logic q;\n  assign y = q;\nendmodule\n"
DOWN = (
    "module gm #(parameter int P = 0) (input logic a, output logic y);\n"
    "  ch c (.y(y));\n"
    "  if (P == 0) begin : g\n"
    "    assign c.q = a;\n"
    "  end\n"
    "endmodule\n"
)
DOWN_ALWAYS = (
    "module gm #(parameter int P = 0) (input logic a, output logic y);\n  ch c (.y(y));\n  assign c.q = a;\nendmodule\n"
)
BUS = (
    "interface bus_if;\n  logic x;\n  modport p (output x);\n  modport c (input x);\nendinterface\n"
    "module prod #(parameter int MODE = 0) (input logic a, bus_if.p b);\n"
    "  if (MODE == 0) begin : g\n"
    "    assign b.x = a;\n"
    "  end\n"
    "endmodule\n"
    "module cons (bus_if.c b, output logic y);\n  assign y = b.x;\nendmodule\n"
    "module mid #(parameter int P = 0) (input logic a, output logic y);\n"
    "  bus_if b ();\n  prod #(.MODE(P)) p (.a(a), .b(b));\n  cons c (.b(b), .y(y));\n"
    "endmodule\n"
)
BUS_FIXED = BUS.replace("prod #(.MODE(P)) p", "prod p")


def pair(module: str, first: int, second: int, names: str = "u") -> str:
    insts = [f"  {module} #(.P({p})) {names}{i} (.a(a), .y(y[{i}]));\n" for i, p in enumerate((first, second))]
    return body("".join(insts))


def test_a_driver_in_a_like_parent_that_reaches_down_into_its_child_is_seen(tmp_path):
    """The review saw ok: `top.u1.c.q` counted as without a driver before the run already."""
    vet = build(tmp_path / "d", pair("gm", 0, 0), CH, DOWN)
    assert not vet.session.design.instance_facts()["top.u1.c"].undriven
    vet.module("top").instance("u1").set_param("P", 1, was=0)
    result = vet.finish()
    assert not result.ok, result.report()
    assert result.undriven_instances == [("top.u1.c", "ch", "q")]


def test_an_interface_in_a_like_parent_that_a_sibling_drives_is_seen(tmp_path):
    """The review saw ok: `top.m1.b.x` counted as without a driver before the run already."""
    vet = build(tmp_path / "d", pair("mid", 0, 0, "m"), BUS)
    assert not vet.session.design.instance_facts()["top.m1.b"].undriven
    vet.module("top").instance("m1").set_param("P", 1, was=0)
    result = vet.finish()
    assert ("top.m1.b", "bus_if", "x") in result.undriven_instances, result.report()


@pytest.mark.parametrize(
    ("others", "module", "names"), [((CH, DOWN_ALWAYS), "gm", "u"), ((BUS_FIXED,), "mid", "m")], ids=["down", "bus"]
)
def test_a_run_that_makes_two_parents_alike_loses_no_driver(tmp_path, others, module, names):
    """The review saw `driver lost` for the child of the parent that the run made a like one."""
    vet = build(tmp_path / "d", pair(module, 0, 1, names), *others)
    vet.module("top").instance(f"{names}1").set_param("P", 0, was=1)
    result = vet.finish()
    assert "driver" not in result.report(), result.report()
    assert result.undriven_instances == []


def test_a_new_like_parent_with_an_interface_loses_no_driver(tmp_path):
    text = "  logic t;\n  mid m0 (.a(a), .y(y[0]));\n  assign y[1] = t;\n"
    vet = build(tmp_path / "d", body(text), BUS_FIXED)
    vet.module("top").insert_text("  mid m1 (.a(a), .y(t));", after="m0", waiver="a test of the paths")
    result = vet.finish()
    assert "driver lost" not in result.report(), result.report()


# --- U16: what the third review found ---------------------------------------------------------------

SUB = "module sub (output logic y);\n  logic q;\n  assign y = q;\nendmodule\n"
TWO = (
    "module mid #(parameter int P = 0) (input logic a, output logic [1:0] y);\n"
    "  sub s0 (.y(y[0]));\n  sub s1 (.y(y[1]));\n"
    "  assign s0.q = a;\n"
    "  if (P == 1) begin : g\n"
    "    assign s1.q = a;\n"
    "  end\n"
    "endmodule\n"
)
KID = (
    "module kid (input logic a);\n  assign mid.c0.q = a;\nendmodule\n"
    "module mid (input logic a, output logic y);\n"
    "  logic [1:0] w;\n  sub c0 (.y(w[0]));\n  sub c1 (.y(w[1]));\n  kid k (.a(a));\n  assign y = ^w;\n"
    "endmodule\n"
)


def wide(text: str) -> str:
    return f"module top (input logic a, output logic [3:0] y);\n{text}endmodule\n"


def test_a_driver_into_the_first_of_two_like_children_does_not_drive_the_second(tmp_path):
    """The review saw ok: under the like parent `m1`, `s1` took the driver that aims at `s0`."""
    text = "  mid #(.P(0)) m0 (.a(a), .y(y[1:0]));\n  mid #(.P(1)) m1 (.a(a), .y(y[3:2]));\n"
    vet = build(tmp_path / "d", wide(text), SUB, TWO)
    vet.module("top").instance("m1").set_param("P", 0, was=1)
    result = vet.finish()
    assert not result.ok, result.report()
    assert result.undriven_instances == [("top.m1.s1", "sub", "q")]


def test_the_second_of_two_like_children_has_its_own_facts_under_each_like_parent(tmp_path):
    text = "  mid #(.P(0)) m0 (.a(a), .y(y[1:0]));\n  mid #(.P(0)) m1 (.a(a), .y(y[3:2]));\n"
    facts = build(tmp_path / "d", wide(text), SUB, TWO).session.design.instance_facts()
    assert {path: set(f.undriven) for path, f in facts.items() if f.module == "sub"} == {
        "top.m0.s0": set(),
        "top.m0.s1": {"q"},
        "top.m1.s0": set(),
        "top.m1.s1": {"q"},
    }


def test_a_like_parent_that_becomes_the_analysed_one_loses_no_driver(tmp_path):
    """The review saw `driver lost` for `top.m1.c1`, which had no driver before the run either."""
    text = "  mid m0 (.a(a), .y());\n  mid m1 (.a(a), .y(y[0]));\n  assign y[1] = a;\n"
    vet = build(tmp_path / "d", body(text), SUB, KID)
    assert vet.session.design.instance_facts()["top.m1.c1"].undriven == {"q"}
    vet.module("top").remove_instance("m0")
    result = vet.finish()
    assert "driver lost" not in result.report(), result.report()


# --- U17: what the fourth review found --------------------------------------------------------------

IFC = "interface ifc ();\n  wire w;\nendinterface\n"


def three(text: str) -> str:
    return f"module top (input logic a, output logic [2:0] y);\n{text}endmodule\n"


def test_a_driver_into_the_like_of_a_child_from_the_shared_part_does_not_drive_the_child(tmp_path):
    """The review saw ok: `top.p1.k.i0` took the driver that `top.p0` gives to `top.c.i0`."""
    mid = "module mid (input logic a, output logic y);\n  ifc i0 ();\n  assign y = i0.w;\nendmodule\n"
    par = (
        "module par #(parameter int M = 1) (input logic a, output logic y, ifc p);\n"
        "  mid k (.a(a), .y(y));\n"
        "  assign p.w = a;\n"
        "  if (M == 0) begin : g\n"
        "    assign k.i0.w = a;\n"
        "  end\n"
        "endmodule\n"
    )
    text = (
        "  ifc z ();\n  mid c (.a(a), .y(y[0]));\n"
        "  par p0 (.a(a), .y(y[1]), .p(c.i0));\n  par #(.M(0)) p1 (.a(a), .y(y[2]), .p(z));\n"
    )
    vet = build(tmp_path / "d", three(text), IFC, mid, par)
    vet.module("top").instance("p1").set_param("M", 1, was=0)
    result = vet.finish()
    assert not result.ok, result.report()
    assert result.undriven_instances == [("top.p1.k.i0", "ifc", "w")]


def test_a_child_whose_like_stands_outside_the_like_parents_keeps_its_drivers(tmp_path):
    """The review saw `driver lost` for `top.p1.k.i0`, which `top.p1.k.d` drives before and after."""
    drv = "module drv (input logic a, ifc p);\n  assign p.w = a;\nendmodule\n"
    mid = (
        "module mid (input logic a, output logic y);\n"
        "  ifc i0 ();\n  drv d (.a(a), .p(i0));\n  assign y = i0.w;\n"
        "endmodule\n"
    )
    par = "module par #(parameter int M = 0) (input logic a, output logic y);\n  mid k (.a(a), .y(y));\nendmodule\n"
    text = "  mid c (.a(a), .y(y[0]));\n  par p0 (.a(a), .y(y[1]));\n  par #(.M(1)) p1 (.a(a), .y(y[2]));\n"
    vet = build(tmp_path / "d", three(text), IFC, drv, mid, par)
    vet.module("top").instance("p1").set_param("M", 0, was=1)
    result = vet.finish()
    assert "driver" not in result.report(), result.report()


# --- the stated limit of the fourth review ----------------------------------------------------------


def test_a_driver_through_a_port_of_an_instance_without_a_body_of_its_own_is_not_seen(tmp_path):
    """Stated limit: `top.c1.c5` drives `top.i0.w` before and after, and the run is reported."""
    mods = (
        "module M0 #(parameter int K = 0) (input logic a, ifc p);\n  assign p.w = a;\nendmodule\n"
        "module M1 (input logic a, ifc p);\n  M0 c5 (.a(a), .p(p));\nendmodule\n"
        "module M2 (input logic a, ifc p);\n"
        "  ifc i0 ();\n  M0 #(.K(1)) c0 (.a(a), .p(i0));\n  M1 c (.a(a), .p(i0));\n"
        "endmodule\n"
    )
    top = (
        "module top (input logic a, output logic y);\n"
        "  ifc i0 ();\n  M2 c0 (.a(a), .p(i0));\n  M1 c1 (.a(a), .p(i0));\n  assign y = i0.w;\n"
        "endmodule\n"
    )
    vet = build(tmp_path / "d", top, IFC, mods)
    vet.module("M2").instance("c0").set_param("K", 0, was=1)
    assert ("top.i0", "ifc", "w") in vet.finish().undriven_instances
