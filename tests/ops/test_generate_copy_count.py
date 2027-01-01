"""The copies of an instance statement in a generate block (found by the review of phase 9, item (c)).

`vet.module(m).instance("c.g.u", copies=N)` counts the elaborated copies of the statement under each copy
of `m`, and `Instance.paths` lists them (#60 part 1, GI1 and GI3). The count matched the paths by their
shape, with the index of each block step optional. So an instance whose name is the name of a generate
block of the statement's path was counted too, with the instances below it. Measured on `main`, with

    if (N > 0) begin : c  for (...) begin : g  leaf u (...); end  end
    else begin : c  wrap g (...);  end        // wrap holds `leaf u`

and `mid #(.N(0)) m0; mid #(.N(1)) m1;`: `instance("c.g.u").paths` held `top.m0.c.g.u`, which is the `u`
inside `wrap`. `copies=1` was accepted, and a waived `set_param` was applied and logged for both copies
while only the copy in `m1` changed.

RULES

GC1 A path is a copy of the statement only when each step between the copy of the module and the instance
    is a generate block of that module, and the instance at the end is that statement. An instance or an
    instance array with the name of a block is never counted, and nothing below it is.
GC2 So the copies above are 0 under `m0` and 1 under `m1`, `Instance.paths` is `['top.m1.c.g[0].u']`, and
    `copies=1` is refused because the numbers differ.
"""

from __future__ import annotations

import pytest

from hdl_vet import equiv
from hdl_vet.ops import VetError
from override_design import Design

LEAF = "module leaf #(parameter int K = 0) (input logic a, output logic y);\n  assign y = a;\nendmodule\n"
WRAP = "module wrap (input logic a, output logic y);\n  leaf u (.a(a), .y(y));\nendmodule\n"
MID = (
    "module mid #(parameter int N = 1) (input logic [1:0] a, output logic [1:0] y);\n"
    "  if (N > 0) begin : c\n"
    "    for (genvar i = 0; i < N; i++) begin : g\n      leaf u (.a(a[i]), .y(y[i]));\n    end\n"
    "  end else begin : c\n"
    "    wrap g {array}(.a(a[0]), .y(y[0]));\n    assign y[1] = a[1];\n"
    "  end\nendmodule\n"
)
TOP = (
    "module top (input logic [1:0] a, output logic [1:0] y, output logic [1:0] z);\n"
    "  mid #(.N(0)) m0 (.a(a), .y(y));\n  mid #(.N(1)) m1 (.a(a), .y(z));\nendmodule\n"
)


@pytest.fixture(autouse=True)
def no_yosys(monkeypatch):
    monkeypatch.setattr(equiv, "available", lambda: False)


@pytest.mark.parametrize("array", ["", "[1:0] "], ids=["instance", "array"])
def test_an_instance_named_like_a_block_is_not_a_copy(tmp_path, array):
    mid = MID.replace("{array}", array)
    if array:
        mid = mid.replace(".a(a[0]), .y(y[0])", ".a(a), .y(y)").replace("    assign y[1] = a[1];\n", "")
    vet = Design(tmp_path / "d", {"leaf": LEAF, "wrap": WRAP, "mid": mid, "top": TOP}).vet()
    inst = vet.module("mid", instances=2).instance("c.g.u")
    assert inst.paths == ["top.m1.c.g[0].u"], inst.paths


def test_the_copies_differ_so_one_number_is_refused(tmp_path):
    vet = Design(tmp_path / "d", {"leaf": LEAF, "wrap": WRAP, "mid": MID.replace("{array}", ""), "top": TOP}).vet()
    with pytest.raises(VetError) as caught:
        vet.module("mid", instances=2).instance("c.g.u", copies=1).set_param("K", 1, waiver="the reviewer")
    assert str(caught.value).startswith("set_param mid.c.g.u: "), caught.value
    assert vet.log == [] or [r.status for r in vet.log] != ["applied"], vet.log
