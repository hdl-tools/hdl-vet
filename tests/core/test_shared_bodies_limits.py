"""The two stated limits of tests/core/test_shared_bodies_review.py, which the manual names."""

from __future__ import annotations

from pathlib import Path

from hdl_vet.session import Session


def build(tmp_path: Path, text: str) -> Session:
    (tmp_path / "all.sv").write_bytes(text.encode())
    (tmp_path / "design.f").write_bytes(b"all.sv\n")
    return Session(tmp_path / "design.f", top="top")


def test_an_undriven_member_of_a_sibling_interface_is_not_seen(tmp_path):
    design = build(
        tmp_path,
        "interface ifc;\n  logic q;\nendinterface\n"
        "module top (input logic a, output logic y);\n"
        "  ifc i0 ();\n  ifc i1 ();\n  assign i0.q = a;\n  assign y = i0.q;\nendmodule\n",
    ).loaded
    # `i1.q` has no driver, and the one answer is that of `i0`
    assert [[d.kind for d in ds] for _w, ds in design.driver_details("ifc", "q")] == [["assign"]]


def test_the_shape_of_a_pin_on_a_sibling_interface_is_not_always_told(tmp_path):
    design = build(
        tmp_path,
        "interface ifc;\n  logic q;\n  modport m (output q);\nendinterface\n"
        "module leaf (ifc.m p);\n  assign p.q = 1'b1;\nendmodule\n"
        "module mid (ifc.m p);\n  leaf u (.p(p));\nendmodule\n"
        "module top (output logic y, output logic z);\n"
        "  ifc i0 ();\n  ifc i1 ();\n  mid m0 (.p(i0));\n  mid m1 (.p(i1));\n"
        "  assign y = i0.q;\n  assign z = i1.q;\nendmodule\n",
    ).loaded
    assert "cannot be told" in design.iface_shapes("leaf")["top.m1.u"]
