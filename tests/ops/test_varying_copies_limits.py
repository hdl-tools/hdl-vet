"""The stated limit of `copies=` with a tuple (phase 9, item (c); VC5, decision 27).

In a copy of the module where the statement elaborates into no copy, nothing checks the edit. Here the
statement gets a pin that names a signal which is wrong for that copy, and the run ends ok.
"""

from __future__ import annotations

import pytest

from hdl_vet import equiv
from override_design import Design

LEAF = "module leaf (input logic a, output logic y);\n  assign y = a;\nendmodule\n"
MID = (
    "module mid #(parameter int N = 1) (input logic [1:0] a, output logic [1:0] y);\n"
    "  for (genvar i = 0; i < N; i++) begin : g\n    leaf u (.a(a[i]), .y(y[i]));\n  end\n"
    "  if (N == 0) begin : g_none\n    assign y = a;\n  end\nendmodule\n"
)
TOP = (
    "module top (input logic [1:0] a, output logic [1:0] y, output logic [1:0] z);\n"
    "  mid #(.N(0)) m0 (.a(a), .y(y));\n  mid #(.N(2)) m1 (.a(a), .y(z));\nendmodule\n"
)


@pytest.fixture(autouse=True)
def no_yosys(monkeypatch):
    monkeypatch.setattr(equiv, "available", lambda: False)


def test_nothing_checks_the_edit_where_there_is_no_copy(tmp_path):
    vet = Design(tmp_path / "d", {"leaf": LEAF, "mid": MID, "top": TOP}).vet()
    vet.module("leaf", instances=2).add_port("en", "input")
    # `a[N-1]` is a bit of `a` where N is 2; where N is 0 it would be out of range, and nothing elaborates it
    vet.module("mid", instances=2).instance("g.u", copies=(0, 2)).connect("en", "a[N-1]")
    result = vet.finish()
    assert result.ok, result.report()
