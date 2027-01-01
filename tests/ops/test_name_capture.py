"""An added name must not take over a name that the module reads from outside (#267).

`add_port`, `add_wire`, `add_param` and `punch_port` checked a new name only against what the
module declares. A name that the module reads and that resolves outside it, through a package
import, through `$unit`, or upward to an instance above, was free. The new declaration then took
the reference over. Measured on `main` at b166196, without Yosys:

    package p; localparam logic bus = 1'b1; endpackage
    module leaf import p::*; (input logic a, output logic y); assign y = bus; endmodule

    vet.module("leaf").add_port("bus", "input")
    vet.module("top").instance("u").connect("bus", "a")   -> ok; y was 1 and is now a

The connection is wiring, so nothing was compared. Found by the review of #60, part 2.

RULES

NC1 `add_port`, `add_wire` and `add_param` refuse, with a drift error, a name that the module reads
    and that resolves outside the module: a name of a package through a wildcard import in the
    header or in the body, a name of `$unit`, and the first part of a hierarchical name that
    resolves upward.
NC2 They also refuse a name that a module elaborated below the module reads, when the name resolves
    outside that lower module: upward lookup would find the new name first.
NC3 `punch_port` refuses such a name in each module where it adds the port.
NC4 A name that cannot be taken over is not refused: a member after a dot (`s.bus`), a qualified
    name (`p::bus`), the name of a named port connection (`.bus(...)`), and a name that a lower
    module declares itself.
NC5 The message starts with the operation and the module, names the name, and says where it is
    read. The refusal comes before anything changes: no record, and no change at the sign-off.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from hdl_vet import equiv
from hdl_vet.ops import DriftError, Vet
from hdl_vet.session import Session

PKG = "package p;\n  localparam logic bus = 1'b1;\nendpackage\n"
TOP = "module top (input logic a, output logic y);\n  leaf u (.a(a), .y(y));\nendmodule\n"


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


def refused(vet: Vet, call, op: str, module: str) -> str:
    with pytest.raises(DriftError) as caught:
        call()
    message = str(caught.value)
    assert message.startswith(f"{op} {module}: "), message
    assert "'bus'" in message, message
    assert vet.log == []
    result = vet.finish()
    assert result.files == {}
    assert result.changes == []
    return message


ADDS = {
    "add_port": lambda m: m.add_port("bus", "input"),
    "add_wire": lambda m: m.add_wire("bus"),
    "add_param": lambda m: m.add_param("bus", 0),
}

# --- NC1 -------------------------------------------------------------------------------------------

HEADER_IMPORT = "module leaf import p::*; (input logic a, output logic y);\n  assign y = bus;\nendmodule\n"
BODY_IMPORT = "module leaf (input logic a, output logic y);\n  import p::*;\n  assign y = bus;\nendmodule\n"


@pytest.mark.parametrize("op", sorted(ADDS))
@pytest.mark.parametrize("leaf", [HEADER_IMPORT, BODY_IMPORT], ids=["header", "body"])
def test_a_name_read_from_a_package_is_refused(tmp_path, op, leaf):
    vet = build(tmp_path, {"pkg.sv": PKG, "leaf.sv": leaf, "top.sv": TOP})
    refused(vet, lambda: ADDS[op](vet.module("leaf")), op, "leaf")


@pytest.mark.parametrize("op", sorted(ADDS))
def test_a_name_read_from_unit_is_refused(tmp_path, op):
    leaf = "localparam logic bus = 1'b1;\nmodule leaf (input logic a, output logic y);\n  assign y = bus;\nendmodule\n"
    vet = build(tmp_path, {"leaf.sv": leaf, "top.sv": TOP})
    refused(vet, lambda: ADDS[op](vet.module("leaf")), op, "leaf")


SRC = "module src_m (output logic v);\n  assign v = 1'b1;\nendmodule\n"
UP_TOP = (
    "module top (input logic a, output logic y);\n"
    "  logic unused;\n"
    "  src_m bus (.v(unused));\n"
    "  leaf u (.a(a), .y(y));\n"
    "endmodule\n"
)


@pytest.mark.parametrize("op", sorted(ADDS))
def test_the_first_part_of_an_upward_name_is_refused(tmp_path, op):
    leaf = "module leaf (input logic a, output logic y);\n  assign y = bus.v;\nendmodule\n"
    vet = build(tmp_path, {"src.sv": SRC, "leaf.sv": leaf, "top.sv": UP_TOP})
    refused(vet, lambda: ADDS[op](vet.module("leaf")), op, "leaf")


# --- NC2 -------------------------------------------------------------------------------------------

MID = "module mid (input logic a, output logic y);\n  leaf l (.a(a), .y(y));\nendmodule\n"
MID_TOP = (
    "module top (input logic a, output logic y);\n"
    "  logic unused;\n"
    "  src_m bus (.v(unused));\n"
    "  mid u (.a(a), .y(y));\n"
    "endmodule\n"
)


@pytest.mark.parametrize("op", sorted(ADDS))
def test_a_name_that_a_lower_module_reads_upward_is_refused(tmp_path, op):
    leaf = "module leaf (input logic a, output logic y);\n  assign y = bus.v;\nendmodule\n"
    vet = build(tmp_path, {"src.sv": SRC, "leaf.sv": leaf, "mid.sv": MID, "top.sv": MID_TOP})
    message = refused(vet, lambda: ADDS[op](vet.module("mid")), op, "mid")
    assert "leaf" in message, message


# --- NC3 -------------------------------------------------------------------------------------------


def test_punch_port_refuses_a_name_read_from_a_package(tmp_path):
    vet = build(tmp_path, {"pkg.sv": PKG, "leaf.sv": HEADER_IMPORT, "top.sv": TOP})
    with pytest.raises(DriftError) as caught:
        vet.punch_port("bus", "input", to="top.u")
    message = str(caught.value)
    assert message.startswith("punch_port"), message
    assert "'bus'" in message and "leaf" in message, message
    assert vet.finish().files == {}


# --- NC4 -------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "leaf",
    [
        # a member after a dot
        "module leaf (input logic a, output logic y);\n"
        "  typedef struct packed { logic bus; } s_t;\n  s_t s;\n  assign s.bus = a;\n  assign y = s.bus;\nendmodule\n",
        # a qualified name
        "module leaf (input logic a, output logic y);\n  assign y = p::bus;\nendmodule\n",
    ],
    ids=["member", "qualified"],
)
@pytest.mark.parametrize("op", sorted(ADDS))
def test_a_name_that_cannot_be_taken_over_is_not_refused(tmp_path, op, leaf):
    vet = build(tmp_path, {"pkg.sv": PKG, "leaf.sv": leaf, "top.sv": TOP})
    ADDS[op](vet.module("leaf"))
    assert [r.status for r in vet.log] == ["applied"]


@pytest.mark.parametrize("op", sorted(ADDS))
def test_a_named_port_connection_is_not_refused(tmp_path, op):
    child = "module child (input logic bus, output logic y);\n  assign y = bus;\nendmodule\n"
    leaf = "module leaf (input logic a, output logic y);\n  child c (.bus(a), .y(y));\nendmodule\n"
    vet = build(tmp_path, {"child.sv": child, "leaf.sv": leaf, "top.sv": TOP})
    ADDS[op](vet.module("leaf"))
    assert [r.status for r in vet.log] == ["applied"]


@pytest.mark.parametrize("op", sorted(ADDS))
def test_a_name_a_lower_module_declares_itself_is_not_refused(tmp_path, op):
    child = (
        "module child (input logic a, output logic y);\n  logic bus;\n  assign bus = a;\n  assign y = bus;\nendmodule\n"
    )
    leaf = "module leaf (input logic a, output logic y);\n  child c (.a(a), .y(y));\nendmodule\n"
    vet = build(tmp_path, {"child.sv": child, "leaf.sv": leaf, "top.sv": TOP})
    ADDS[op](vet.module("leaf"))
    assert [r.status for r in vet.log] == ["applied"]
