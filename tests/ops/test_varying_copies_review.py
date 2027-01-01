"""The `copies` argument and its refusals (phase 9, item (c)). See `test_varying_copies.py` for VC1 to VC6.

RULES

VC7 An int `copies` must be 1 or more; anything else is refused as a wrong argument before the design is read.
VC8 A refusal lists the numbers as "0, 1, 2 and 3", and writes "1 copy", not "1 copies".
"""

from __future__ import annotations

import pytest

from hdl_vet import equiv
from hdl_vet.ops import VetError
from override_design import Design

LEAF = "module leaf (input logic a, output logic y);\n  assign y = a;\nendmodule\n"
MID = (
    "module mid #(parameter int N = 1) (input logic [2:0] a, output logic [2:0] y);\n"
    "  for (genvar i = 0; i < N; i++) begin : g\n    leaf u (.a(a[i]), .y(y[i]));\n  end\nendmodule\n"
)


def top(*counts: int) -> str:
    body = "".join(f"  mid #(.N({n})) m{n} (.a(a), .y(y[{i}]));\n" for i, n in enumerate(counts))
    return f"module top (input logic [2:0] a, output logic [2:0] y [{len(counts)}]);\n{body}endmodule\n"


@pytest.fixture(autouse=True)
def no_yosys(monkeypatch):
    monkeypatch.setattr(equiv, "available", lambda: False)


def design(tmp_path, *counts: int) -> Design:
    return Design(tmp_path / "d", {"leaf": LEAF, "mid": MID, "top": top(*counts)})


@pytest.mark.parametrize("copies", [0, -3])
def test_an_int_below_1_is_a_wrong_argument(tmp_path, copies):
    vet = design(tmp_path, 0, 2).vet()
    with pytest.raises(VetError) as caught:
        vet.module("mid", instances=2).instance("no.such", copies=copies)  # not looked up: refused first
    assert "copies" in str(caught.value) and "1 or more" in str(caught.value), caught.value


@pytest.mark.parametrize(
    ("counts", "copies", "text"),
    [((0, 1, 2, 3), 2, "hold 0, 1, 2 and 3 copies"), ((1,), 2, "has 1 copy under")],
    ids=["list", "one"],
)
def test_the_refusal_is_written_well(tmp_path, counts, copies, text):
    vet = design(tmp_path, *counts).vet()
    inst = vet.module("mid", instances=len(counts)).instance("g.u", copies=copies)
    with pytest.raises(VetError) as caught:
        inst.disconnect("y")
    assert text in str(caught.value), caught.value
