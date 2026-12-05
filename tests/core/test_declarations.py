"""The declarations inside a module at sign-off (#123).

The structural snapshot records an instance's module, parameters, ports and connections. The
nets and variables declared inside the module were not part of it, so a raw edit that widened
an internal signal passed the sign-off with no change reported (reproduced on `main` at
`f218b6a`):

    module top (input logic a, output logic y);
      logic [3:0] mid;              // -> logic [7:0] mid
      assign mid = {3'b0, a};
      assign y = mid[0];
    endmodule

    sign-off ok = True    changes = []

OWNER DECISIONS

2026-11-29: compare the resolved type of each net and variable of each module body (kind, width,
signedness), in one pass over the elaborated design, with a cost test. New change kind
`declaration-changed`. A change needs an expectation, as a port change does; `add_wire` and
`remove_wire` register their own.

2026-12-05: an operation that changes a parameter value permits, and does not require,
`declaration-changed` in each instance whose parameter it changes and in every instance below
it. The declarations of the body and of its generate blocks are compared; ports are not.

Measured by the planner (pyslang 12.1.0): the members of an instance body give each `Net` and
`Variable` with its type; a generate block that is built gives its own; a port also has a member
of its name. On `p3-bridges_inhouse-flat` (1064 instances, 15667 declarations) reading them took
0.04 s, against 0.18 s for the snapshot itself.

RULES

V1  The snapshot of an instance (`InstanceSnap.decls`) maps the name of each net and variable of
    its body to a text: `variable TYPE` or `net NETTYPE TYPE` (`net wire logic[3:0]`). TYPE is
    the resolved type as for a port (`port_resolved`): the canonical type, with no counter of an
    unnamed struct, and `(two-state)` after a two-state type. So the width, the signedness, the
    unpacked dimensions, a struct and the kind are all in the text.
V2  A declaration inside a generate block that is built is recorded with the names of its blocks
    in front: `gb[0].v`, `gi.w`. A block that is not built records nothing. A port is not
    recorded (it is compared as a port). An interface instance records its own declarations.
    An implicit net (a name that a connection uses and nothing declares) is recorded as
    `implicit net <kind> <type>` and compared only when it is there on both sides (#197, K4 and
    K5 in `tests/core/test_port_netkind.py`): it comes and goes with its use, which the
    connections already compare.
V3  A declaration whose text differs, one that is added and one that is removed, is a change of
    the kind `declaration-changed` with the name of the declaration in `name`; `before` and
    `after` are the texts (None for the side that has none). The sign-off fails without an
    expectation.
V4  An instance whose module changed (`module-changed`) reports no `declaration-changed`.
V5  `Vet.expect("declaration-changed", ...)` covers such a change.
V6  `add_wire` expects `declaration-changed` of the new name in every instance of the module, and
    `remove_wire` the same for the name it removes. `override_net` and `insert_cell_on_net` do the
    same for the signal `keep` that they declare. An operation that writes no declaration
    registers none.
V7  `set_param`, `propagate_param` and `replace_module` permit `declaration-changed` in each
    instance whose parameter they change and in every instance below it, for every name. The
    permit is not required, and it covers no other instance.
V8  The snapshot reads the declarations in the same walk over the instances: the number of walks
    does not grow with the number of declarations (tests/perf/test_driver_scan_cost.py, X3).

STATED LIMITS

- A declaration in a block of a statement (`begin ... end` in an `always`, a function, a task) is
  not compared.
- A parameter, a `typedef` and a `genvar` are not declarations here (a parameter is compared as a
  parameter).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from hdl_vet import equiv
from hdl_vet.ops import Vet
from hdl_vet.session import Session
from override_design import Design, statuses

WHY = "covered by the test tb_top"

MID = (
    "module top (input logic a, output logic y);\n"
    "  logic [3:0] mid;\n"
    "  assign mid = {3'b0, a};\n"
    "  assign y = mid[0];\n"
    "endmodule\n"
)
IFC = "interface ifc;\n  logic l;\n  assign l = 1'b0;\nendinterface\n"
SUB = (
    "module sub #(parameter int W = 2) (input logic [W-1:0] a, output logic y);\n"
    "  logic [W-1:0] q;\n"
    "  wire signed [3:0] n;\n"
    "  logic [3:0] arr [2];\n"
    "  bit [1:0] b2;\n"
    "  for (genvar g = 0; g < 2; g++) begin : gb\n    logic [g:0] v;\n  end\n"
    "  if (W > 1) begin : gi\n    logic w;\n  end else begin : ge\n    logic x;\n  end\n"
    "  assign q = a;\n"
    "  assign n = '0;\n"
    "  assign y = q[0];\n"
    "endmodule\n"
)
TOP_SUB = (
    "module top (input logic a, output logic y);\n"
    "  ifc i_c ();\n"
    "  sub #(.W(3)) u_s (.a({a, a, a}), .y(y));\n"
    "endmodule\n"
)


@pytest.fixture(autouse=True)
def no_yosys(monkeypatch):
    monkeypatch.setattr(equiv, "available", lambda: False)


def build(root: Path, files: dict[str, str]) -> tuple[Vet, Path]:
    (root / "rtl").mkdir(parents=True)
    for name, text in files.items():
        (root / "rtl" / f"{name}.sv").write_bytes(text.encode())
    fl = root / "design.f"
    fl.write_bytes("".join(f"rtl/{n}.sv\n" for n in files).encode())
    return Vet(Session(fl, top="top")), root / "rtl"


def replace(vet: Vet, path: Path, old: bytes, new: bytes) -> None:
    data = vet.text(path)
    at = data.index(old)
    vet.splice(path, at, at + len(old), new, old=old, waiver=WHY)


def declared(result) -> list[tuple[str, str, str | None, str | None]]:
    return [(c.path, c.name, c.before, c.after) for c in result.changes if c.kind == "declaration-changed"]


# --- V1, V2: what is recorded -----------------------------------------------------------------------


def test_the_declarations_of_a_body_are_recorded(tmp_path):
    vet, _ = build(tmp_path, {"ifc": IFC, "sub": SUB, "top": TOP_SUB})
    decls = vet.session.loaded.snapshot()["top.u_s"].decls
    assert decls["q"] == "variable logic[2:0]", decls
    assert decls["n"] == "net wire logic signed[3:0]", decls
    assert decls["arr"] == "variable logic[3:0]$[0:1]", decls
    assert decls["b2"] == "variable bit[1:0] (two-state)", decls


def test_a_declaration_of_a_built_generate_block_is_recorded_with_its_blocks(tmp_path):
    vet, _ = build(tmp_path, {"ifc": IFC, "sub": SUB, "top": TOP_SUB})
    decls = vet.session.loaded.snapshot()["top.u_s"].decls
    assert decls["gb[0].v"] == "variable logic[0:0]", decls
    assert decls["gb[1].v"] == "variable logic[1:0]", decls
    assert decls["gi.w"] == "variable logic", decls
    assert not any(name.startswith("ge.") for name in decls), decls


def test_a_port_is_not_recorded_as_a_declaration(tmp_path):
    vet, _ = build(tmp_path, {"ifc": IFC, "sub": SUB, "top": TOP_SUB})
    snap = vet.session.loaded.snapshot()
    assert "a" not in snap["top.u_s"].decls and "y" not in snap["top.u_s"].decls, snap["top.u_s"].decls
    assert "a" not in snap["top"].decls and "y" not in snap["top"].decls, snap["top"].decls


def test_an_implicit_net_is_recorded_as_implicit(tmp_path):
    top = TOP_SUB.replace(".y(y)", ".y(loose)").replace("endmodule", "  assign y = 1'b0;\nendmodule")
    vet, _ = build(tmp_path, {"ifc": IFC, "sub": SUB, "top": top})
    assert vet.session.loaded.snapshot()["top"].decls == {"loose": "implicit net wire logic"}


def test_an_interface_instance_records_its_declarations(tmp_path):
    vet, _ = build(tmp_path, {"ifc": IFC, "sub": SUB, "top": TOP_SUB})
    assert vet.session.loaded.snapshot()["top.i_c"].decls == {"l": "variable logic"}


# --- V3: a change is reported -----------------------------------------------------------------------


def test_widening_an_internal_signal_is_reported(tmp_path):
    """The reproduction of the issue."""
    vet, rtl = build(tmp_path, {"top": MID})
    replace(vet, rtl / "top.sv", b"logic [3:0] mid", b"logic [7:0] mid")
    result = vet.finish()
    assert not result.ok, result.report()
    assert declared(result) == [("top", "mid", "variable logic[3:0]", "variable logic[7:0]")], result.report()
    assert [c.kind for c in result.unexpected_changes] == ["declaration-changed"], result.report()


@pytest.mark.parametrize(
    ("new", "after"),
    [
        (b"logic signed [3:0] mid", "variable logic signed[3:0]"),
        (b"wire [3:0] mid", "net wire logic[3:0]"),
        (b"bit [3:0] mid", "variable bit[3:0] (two-state)"),
        (b"logic [3:0] mid [1]", "variable logic[3:0]$[0:0]"),
    ],
)
def test_a_change_of_signedness_kind_state_or_dimension_is_reported(tmp_path, new, after):
    vet, rtl = build(tmp_path, {"top": MID})
    replace(vet, rtl / "top.sv", b"logic [3:0] mid", new)
    result = vet.finish()
    assert ("top", "mid", "variable logic[3:0]", after) in declared(result), result.report()


def test_an_added_and_a_removed_declaration_are_reported(tmp_path):
    vet, rtl = build(tmp_path, {"top": MID})
    replace(vet, rtl / "top.sv", b"  logic [3:0] mid;\n", b"  logic [3:0] mid;\n  logic extra;\n")
    replace(vet, rtl / "top.sv", b"  assign y = mid[0];\n", b"  logic other;\n  assign y = mid[0];\n")
    result = vet.finish()
    assert ("top", "extra", None, "variable logic") in declared(result), result.report()
    assert ("top", "other", None, "variable logic") in declared(result), result.report()
    assert not result.ok


def test_a_removed_declaration_is_reported(tmp_path):
    vet, rtl = build(tmp_path, {"sub": SUB, "ifc": IFC, "top": TOP_SUB})
    replace(vet, rtl / "sub.sv", b"  bit [1:0] b2;\n", b"")
    result = vet.finish()
    assert ("top.u_s", "b2", "variable bit[1:0] (two-state)", None) in declared(result), result.report()
    assert not result.ok


def test_a_run_that_changes_no_declaration_reports_none(tmp_path):
    vet, rtl = build(tmp_path, {"top": MID})
    replace(vet, rtl / "top.sv", b"assign y = mid[0];", b"assign y = mid[0] ;")
    result = vet.finish()
    assert declared(result) == [], result.report()


# --- V4 ---------------------------------------------------------------------------------------------

OTHER = (
    "module other #(parameter int W = 2) (input logic [W-1:0] a, output logic y);\n"
    "  logic z;\n  assign z = a[0];\n  assign y = z;\nendmodule\n"
)


def test_an_instance_whose_module_changed_reports_no_declaration(tmp_path):
    vet, rtl = build(tmp_path, {"ifc": IFC, "sub": SUB, "other": OTHER, "top": TOP_SUB})
    replace(vet, rtl / "top.sv", b"sub #(.W(3)) u_s", b"other #(.W(3)) u_s")
    vet.expect("module-changed", "top.u_s", exact=True)
    result = vet.finish()
    assert declared(result) == [], result.report()
    assert result.ok, result.report()


# --- V5 ---------------------------------------------------------------------------------------------


def test_an_expectation_covers_the_change(tmp_path):
    vet, rtl = build(tmp_path, {"top": MID})
    replace(vet, rtl / "top.sv", b"logic [3:0] mid", b"logic [7:0] mid")
    vet.expect("declaration-changed", "top", "mid", exact=True)
    result = vet.finish()
    assert result.ok, result.report()


# --- V6 ---------------------------------------------------------------------------------------------


def test_add_wire_expects_its_declaration(tmp_path):
    vet, _ = build(tmp_path, {"top": MID})
    vet.module("top").add_wire("probe_w", 2)
    result = vet.finish()
    assert result.ok, result.report()
    assert declared(result) == [("top", "probe_w", None, "variable logic[1:0]")], result.report()


def test_add_wire_expects_its_declaration_in_every_instance(tmp_path):
    made = Design(tmp_path / "design")
    vet = Vet(Session(made.filelist, top="top"))
    vet.module("rst_sync", instances=2).add_wire("probe_w")
    result = vet.finish()
    assert result.ok, result.report()
    assert {(p, n) for p, n, _, _ in declared(result)} == {
        ("top.u_core.u_sync", "probe_w"),
        ("top.u_core.u_slow", "probe_w"),
    }, result.report()


def test_remove_wire_expects_its_declaration(tmp_path):
    two = MID.replace("  logic [3:0] mid;\n", "  logic [3:0] mid;\n  logic spare;\n")
    vet, _ = build(tmp_path, {"top": two})
    vet.module("top").remove_wire("spare")
    result = vet.finish()
    assert result.ok, result.report()
    assert declared(result) == [("top", "spare", "variable logic", None)], result.report()


def test_add_wire_then_remove_wire_leaves_nothing_expected(tmp_path):
    vet, _ = build(tmp_path, {"top": MID})
    vet.module("top").add_wire("probe_w")
    vet.module("top").remove_wire("probe_w")
    result = vet.finish()
    assert result.ok, result.report()
    assert declared(result) == []


def test_override_net_expects_the_signal_it_declares(tmp_path):
    made = Design(tmp_path / "design")
    vet = Vet(Session(made.filelist, top="top"))
    vet.punch_port("test_en_i", "input", to="top.u_core")
    vet.module("core").override_net("rst_o", "1'b0", enable="test_en_i", waiver=WHY)
    result = vet.finish()
    assert result.ok, result.report()
    assert ("top.u_core", "rst_o_pre") in {(p, n) for p, n, _, _ in declared(result)}, result.report()


def test_an_operation_that_declares_nothing_expects_no_declaration(tmp_path):
    made = Design(tmp_path / "design")
    vet = Vet(Session(made.filelist, top="top"))
    vet.module("core").add_assign("floating", "seen", waiver=WHY)
    vet.module("core").add_wire("probe_w")
    replace(vet, made.path("core"), b"  logic       seen;\n", b"  logic [1:0] seen;\n")
    result = vet.finish()
    assert not result.ok, result.report()
    assert [(c.path, c.name) for c in result.unexpected_changes] == [("top.u_core", "seen")], result.report()


# --- V7 ---------------------------------------------------------------------------------------------


def test_set_param_permits_the_declarations_that_follow_the_parameter(tmp_path):
    """`q` of `rst_sync` is `logic [STAGES-1:0]`: it widens with the parameter."""
    made = Design(tmp_path / "design")
    vet = Vet(Session(made.filelist, top="top"))
    vet.module("core").instance("u_sync").set_param("STAGES", 4, was=2, waiver=WHY)
    result = vet.finish()
    assert result.ok, result.report()
    assert ("top.u_core.u_sync", "q", "variable logic[1:0]", "variable logic[3:0]") in declared(result)
    assert [s for _, _, s in statuses(vet)] == ["applied"]


def test_set_param_permits_the_instances_below(tmp_path):
    """`u_m.u_s` follows the parameter of `u_m`: its `q` narrows. Only the declarations are judged here."""
    mid = (
        "module mid #(parameter int W = 3) (input logic a, output logic y);\n"
        "  sub #(.W(W)) u_s (.a({W{a}}), .y(y));\nendmodule\n"
    )
    top = "module top (input logic a, output logic y);\n  mid #(.W(3)) u_m (.a(a), .y(y));\nendmodule\n"
    vet, _ = build(tmp_path, {"ifc": IFC, "sub": SUB, "mid": mid, "top": top})
    vet.module("top").instance("u_m").set_param("W", 2, was=3, waiver=WHY)
    result = vet.finish()
    assert ("top.u_m.u_s", "q", "variable logic[2:0]", "variable logic[1:0]") in declared(result), result.report()
    assert not any(c.kind == "declaration-changed" for c in result.unexpected_changes), result.report()


def test_the_permit_of_set_param_covers_no_other_instance(tmp_path):
    made = Design(tmp_path / "design")
    vet = Vet(Session(made.filelist, top="top"))
    vet.module("core").instance("u_sync").set_param("STAGES", 4, was=2, waiver=WHY)
    replace(vet, made.path("core"), b"  logic       seen;\n", b"  logic [1:0] seen;\n")
    result = vet.finish()
    assert not result.ok, result.report()
    assert [(c.path, c.name) for c in result.unexpected_changes] == [("top.u_core", "seen")], result.report()
