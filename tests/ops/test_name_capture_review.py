"""The review of #267 (tests/ops/test_name_capture.py): more names that an added name can take over.

The review took the fix of NC1 to NC5, without Yosys. It found three more wrong "ok", all on `main`
before the fix as well, and one over-refusal.

RULES

NC6  An implicit net of the module (a name that a port connection uses and nothing declares) is
     taken over by a new port, wire or parameter of that name. `add_port`, `add_wire`, `add_param`
     and `punch_port` refuse such a name.
NC7  A `bind` into the module reads its connection expressions in the scope of the module. A name
     that it reads counts as read by the module: from above, and as an implicit net that the bind
     makes.
NC8  The check judges the design with the operations that the script queued before it: after a
     `set_param` that turns on a generate branch, a name that the new instances read upward is
     refused.
NC9  In a module below, only a dotted hierarchical name and a call resolve upward. A plain name that
     a lower module reads through its own import stays with that import, so an ancestor may add it.

STATED LIMIT (in the manual): a read that the script itself wrote since the last load (for example a
`connect` to a package name under a waiver) is taken to mean the new name.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from hdl_vet import equiv
from hdl_vet.ops import DriftError, Vet
from hdl_vet.session import Session

SRC = "module src_m (output logic v);\n  assign v = 1'b1;\nendmodule\n"
CHK = "module chk (input logic c, output logic o);\n  assign o = c;\nendmodule\n"
TOP = "module top (input logic a, output logic y);\n  leaf u (.a(a), .y(y));\nendmodule\n"
TOP_SRC = (
    "module top (input logic a, output logic y);\n"
    "  logic unused;\n"
    "  src_m src (.v(unused));\n"
    "  leaf u (.a(a), .y(y));\n"
    "endmodule\n"
)


@pytest.fixture(autouse=True)
def no_yosys(monkeypatch):
    monkeypatch.setattr(equiv, "available", lambda: False)


def build(tmp_path: Path, files: dict[str, str]) -> Vet:
    root = tmp_path / "design"
    (root / "rtl").mkdir(parents=True)
    for name, text in files.items():
        (root / "rtl" / name).write_bytes(text.encode())
    (root / "design.f").write_bytes("".join(f"rtl/{name}\n" for name in files).encode())
    return Vet(Session(root / "design.f", top="top"))


def refused(call, start: str, name: str) -> str:
    with pytest.raises(DriftError) as caught:
        call()
    message = str(caught.value)
    assert message.startswith(start), message
    assert f"'{name}'" in message, message
    return message


ADDS = {
    "add_port": lambda m, n: m.add_port(n, "input"),
    "add_wire": lambda m, n: m.add_wire(n),
    "add_param": lambda m, n: m.add_param(n, 1, type="logic"),
}

# --- NC6 -------------------------------------------------------------------------------------------

IMPLICIT = "module leaf (input logic a, output logic y);\n  chk k (.c(bus), .o(y));\nendmodule\n"


@pytest.mark.parametrize("op", sorted(ADDS))
def test_an_implicit_net_of_the_module_is_refused(tmp_path, op):
    vet = build(tmp_path, {"chk.sv": CHK, "leaf.sv": IMPLICIT, "top.sv": TOP})
    refused(lambda: ADDS[op](vet.module("leaf"), "bus"), f"{op} leaf: ", "bus")
    assert vet.log == []


def test_punch_port_refuses_an_implicit_net(tmp_path):
    vet = build(tmp_path, {"chk.sv": CHK, "leaf.sv": IMPLICIT, "top.sv": TOP})
    refused(lambda: vet.punch_port("bus", "input", to="top.u"), "punch_port", "bus")


# --- NC7 -------------------------------------------------------------------------------------------

BOUND_LEAF = "module leaf (input logic a, output logic y);\n  logic z;\n  assign y = z;\nendmodule\n"


@pytest.mark.parametrize("op", sorted(ADDS))
def test_a_name_that_a_bind_reads_upward_is_refused(tmp_path, op):
    bind = "bind leaf chk k (.c(src.v), .o(z));\n"
    files = {"src.sv": SRC, "chk.sv": CHK, "leaf.sv": BOUND_LEAF, "bind.sv": bind, "top.sv": TOP_SRC}
    vet = build(tmp_path, files)
    refused(lambda: ADDS[op](vet.module("leaf"), "src"), f"{op} leaf: ", "src")


@pytest.mark.parametrize("op", sorted(ADDS))
def test_an_implicit_net_that_a_bind_makes_is_refused(tmp_path, op):
    bind = "bind leaf chk k (.c(bus), .o(z));\n"
    vet = build(tmp_path, {"chk.sv": CHK, "leaf.sv": BOUND_LEAF, "bind.sv": bind, "top.sv": TOP})
    refused(lambda: ADDS[op](vet.module("leaf"), "bus"), f"{op} leaf: ", "bus")


# --- NC8 -------------------------------------------------------------------------------------------


def test_a_generate_branch_that_a_queued_set_param_turns_on_is_judged(tmp_path):
    leaf = "module leaf (input logic a, output logic y);\n  assign y = bus.v;\nendmodule\n"
    mid = (
        "module mid #(parameter int G = 0) (input logic a, output logic y);\n"
        "  if (G) begin : g\n    leaf l (.a(a), .y(y));\n  end else begin : h\n    assign y = a;\n  end\n"
        "endmodule\n"
    )
    top = (
        "module top (input logic a, output logic y);\n"
        "  logic unused;\n"
        "  src_m bus (.v(unused));\n"
        "  mid u (.a(a), .y(y));\n"
        "endmodule\n"
    )
    vet = build(tmp_path, {"src.sv": SRC, "leaf.sv": leaf, "mid.sv": mid, "top.sv": top})
    vet.module("top").instance("u").set_param("G", 1, waiver="turn on g")
    vet.module("top").instance("u").allow_changes_below()
    refused(lambda: vet.module("mid").add_wire("bus"), "add_wire mid: ", "bus")


# --- NC9 -------------------------------------------------------------------------------------------


@pytest.mark.parametrize("op", sorted(ADDS))
def test_a_plain_name_a_lower_module_imports_itself_is_not_refused(tmp_path, op):
    pkg = "package p;\n  localparam logic bus = 1'b1;\nendpackage\n"
    leaf = "module leaf import p::*; (input logic a, output logic y);\n  assign y = a & bus;\nendmodule\n"
    vet = build(tmp_path, {"pkg.sv": pkg, "leaf.sv": leaf, "top.sv": TOP})
    ADDS[op](vet.module("top"), "bus")
    assert [r.status for r in vet.log] == ["applied"]
