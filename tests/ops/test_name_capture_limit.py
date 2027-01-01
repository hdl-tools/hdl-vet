"""The stated limit of #267 (tests/ops/test_name_capture_review.py), as the manual states it."""

from __future__ import annotations

from hdl_vet import equiv
from hdl_vet.ops import Vet
from hdl_vet.session import Session

FILES = {
    "pkg.sv": "package p;\n  localparam logic bus = 1'b1;\nendpackage\n",
    "leaf.sv": "module leaf (input logic a, input logic b = 1'b0, output logic y);\n  assign y = a & b;\nendmodule\n",
    "top.sv": "module top import p::*; (input logic a, output logic y);\n  leaf u (.a(a), .y(y));\nendmodule\n",
}


def test_a_read_that_the_script_wrote_means_the_new_name(tmp_path, monkeypatch):
    monkeypatch.setattr(equiv, "available", lambda: False)
    for name, text in FILES.items():
        (tmp_path / name).write_bytes(text.encode())
    (tmp_path / "design.f").write_bytes("".join(f"{name}\n" for name in FILES).encode())
    vet = Vet(Session(tmp_path / "design.f", top="top"))
    vet.module("top").instance("u").connect("b", "bus", waiver="the package constant")
    vet.module("top").add_wire("bus")
    assert [r.status for r in vet.log] == ["applied", "applied"]
