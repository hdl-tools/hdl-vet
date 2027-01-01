"""The drivers of a module under a parent that is a shared copy (#269).

slang elaborates one body for each set of parameter values and shares it: `top` with `mid m0` and
`mid m1` of the same values has one analysed `mid`, under `m0`. The bodies below `m1` exist, but
the analysis never looked at them. `Design.driver_details` and `Design.drivers_in` walked them too,
and found no driver there. Measured on `main` at a3bb115:

    module leaf (input logic a, output logic y); assign y = ~a; endmodule
    module mid (...); for (genvar i = 0; i < 3; i++) begin : g leaf u (...); end endmodule
    module top (...); mid m0 (...); mid m1 (...); endmodule

    driver_details("leaf", "y") -> [(1, ['assign']), (1, []), (1, []), (1, [])]

`override_net` then refused "'y' has no driver" on seven vendored modules of the corpus (the phase 9
spike). An empty list can also mean "no other driver" to a caller, so it can hide a driver.

RULES

SB1 `driver_details`, `drivers_in` and every other question to the driver analysis answer for the
    bodies that the analysis looked at. A body that is a copy below a shared parent is answered by
    the body it is a copy of, or left out: it never gives an empty list of drivers that its original
    does not give.
SB2 A body that the analysis did not look at, and that is no such copy, is an error (`AdapterError`),
    not an empty answer.
SB3 So `override_net` accepts a net with one assign in a module below a shared parent.
SB5 The interface shape that the wrapper of the check reads is the same for an instance below a
    shared parent as for its original (found by the audit: `q` of an output modport read as an
    input in one copy and as an output in the other).
SB6 `drivers_of` of a signal below a shared parent gives the driver of the original.
SB7 `driven_bits` gives no empty entry for a copy below a shared parent.
SB4 The check holds in the corpus: `sync` of `demo_ss-flat`, below the shared `cdc_fifo_gray`
    copies, has its assign in every answer.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from hdl_vet import equiv
from hdl_vet.ops import Vet
from hdl_vet.session import Session

LEAF = "module leaf (input logic a, output logic y);\n  assign y = ~a;\nendmodule\n"
MID = (
    "module mid (input logic a, output logic [2:0] y);\n"
    "  for (genvar i = 0; i < 3; i++) begin : g\n    leaf u (.a(a), .y(y[i]));\n  end\n"
    "endmodule\n"
)
TOP = (
    "module top (input logic a, output logic [2:0] y, output logic [2:0] z);\n"
    "  mid m0 (.a(a), .y(y));\n  mid m1 (.a(a), .y(z));\n"
    "endmodule\n"
)


def build(tmp_path: Path, files: dict[str, str]) -> Session:
    root = tmp_path / "design"
    (root / "rtl").mkdir(parents=True)
    for name, text in files.items():
        (root / "rtl" / name).write_bytes(text.encode())
    (root / "design.f").write_bytes("".join(f"rtl/{name}\n" for name in files).encode())
    return Session(root / "design.f", top="top")


@pytest.fixture
def shared(tmp_path: Path) -> Session:
    return build(tmp_path, {"leaf.sv": LEAF, "mid.sv": MID, "top.sv": TOP})


# --- SB1 -------------------------------------------------------------------------------------------


def test_no_body_of_a_shared_copy_answers_with_no_driver(shared):
    details = shared.loaded.driver_details("leaf", "y")
    assert details, details
    assert all([d.kind for d in drivers] == ["assign"] for _width, drivers in details), details


def test_drivers_in_finds_the_assign(shared):
    drivers = shared.loaded.drivers_in("leaf", "y")
    assert drivers, drivers
    assert all(d.instance is None for d in drivers), drivers


def test_a_second_set_of_parameter_values_is_still_answered(tmp_path):
    leaf = "module leaf #(parameter bit N = 0) (input logic a, output logic y);\n  assign y = N ? a : ~a;\nendmodule\n"
    mid = MID.replace("leaf u", "leaf #(.N(i == 1)) u")
    session = build(tmp_path, {"leaf.sv": leaf, "mid.sv": mid, "top.sv": TOP})
    details = session.loaded.driver_details("leaf", "y")
    assert len(details) >= 2, details
    assert all([d.kind for d in drivers] == ["assign"] for _width, drivers in details), details


# --- SB3 -------------------------------------------------------------------------------------------


def test_override_net_accepts_a_net_below_a_shared_parent(shared, monkeypatch):
    monkeypatch.setattr(equiv, "available", lambda: False)
    vet = Vet(shared)
    leaf = vet.module("leaf", instances=6)
    leaf.add_port("en", "input")
    for host, inst, copies in (("mid", "g.u", 3),):
        vet.module(host, instances=2).instance(inst, copies=copies).connect("en", "1'b0")
    leaf.override_net("y", "1'b0", enable="en", waiver="the spike case of #269")
    assert [r.status for r in vet.log][-1] == "applied"


# --- SB4 -------------------------------------------------------------------------------------------


@pytest.mark.corpus
def test_sync_of_the_corpus_has_its_assign_in_every_answer():
    import corpus  # tests/support

    (d,) = [d for d in corpus.designs() if d.id == "demo_ss-flat"]
    built = d.build(Path(__file__).resolve().parents[2] / ".corpus")
    design = Session(built.filelist, top=built.top).loaded
    details = design.driver_details("sync", "serial_o")
    assert details, details
    assert all([x.kind for x in drivers] == ["assign"] for _width, drivers in details), details


# --- SB5 to SB7: the audit of the other callers ----------------------------------------------------

SUP = (
    "module sup (output logic o);\n  mid m (.o(o));\nendmodule\n"
    "module top (output logic o0, output logic o1);\n  sup s0 (.o(o0));\n  sup s1 (.o(o1));\nendmodule\n"
)


def test_the_interface_shape_is_the_same_in_every_copy(tmp_path):
    rtl = (
        "interface ifc;\n  logic q;\n  modport m (output q);\nendinterface\n"
        "module leaf (ifc.m p);\nendmodule\n"
        "module mid (output logic o);\n  ifc i ();\n  leaf u (.p(i));\n"
        "  assign i.q = 1'b1;\n  assign o = i.q;\nendmodule\n"
    )
    shapes = build(tmp_path, {"all.sv": rtl + SUP}).loaded.iface_shapes("leaf")
    assert set(shapes) == {"top.s0.m.u", "top.s1.m.u"}, shapes
    assert shapes["top.s0.m.u"] == shapes["top.s1.m.u"], shapes


def test_drivers_of_a_signal_below_a_shared_parent(tmp_path):
    rtl = (
        "interface ifc;\n  logic d, q;\n  assign q = d;\n  modport m (input q, output d);\nendinterface\n"
        "module mid (output logic o);\n  ifc i ();\n  assign i.d = 1'b0;\n  assign o = i.q;\nendmodule\n"
    )
    design = build(tmp_path, {"all.sv": rtl + SUP}).loaded
    for path in ("top.s0.m.o", "top.s1.m.o", "top.s1.m.i.q"):
        assert len(design.drivers_of(path)) == 1, (path, design.drivers_of(path))


def test_driven_bits_has_no_empty_copy(tmp_path):
    rtl = (
        "module leaf (output wire y);\n  assign y = 1'b0;\nendmodule\n"
        "module mid (output wire o);\n  wire n;\n  leaf u (.y(n));\n  assign n = 1'b1;\n  assign o = n;\nendmodule\n"
    )
    bits = build(tmp_path, {"all.sv": rtl + SUP}).loaded.driven_bits([("mid", "n")])[("mid", "n")]
    assert bits, bits
    assert all(v for v in bits.values()), bits
