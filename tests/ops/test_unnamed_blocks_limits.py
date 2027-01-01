"""The stated limit of `genblk<n>` (phase 9, item (d)).

The number is the place of the block among the generate constructs of its scope: an edit that adds a
construct in front of it changes the number. The paths of an instance come from the input design, so the
same run refuses the block under its old number and under its new one.
"""

from __future__ import annotations

import pytest

from hdl_vet import equiv
from hdl_vet.ops import VetError
from override_design import Design

LEAF = "module leaf (input logic a, output logic y);\n  assign y = a;\nendmodule\n"
TOP = "module top (input logic a, output logic y);\n  if (1) leaf u (.a(a), .y(y));\nendmodule\n"


@pytest.fixture(autouse=True)
def no_yosys(monkeypatch):
    monkeypatch.setattr(equiv, "available", lambda: False)


def test_a_construct_added_in_front_changes_the_number(tmp_path):
    d = Design(tmp_path / "d", {"leaf": LEAF, "top": TOP})
    vet = d.vet()
    assert vet.module("top").instance("genblk1.u").paths == ["top.genblk1.u"]
    d.replace(vet, "top", b"  if (1) leaf", b"  if (0) begin : off\n  end\n  if (1) leaf", waiver="an empty block")
    vet.session.refresh()
    with pytest.raises(VetError, match="genblk2"):
        vet.module("top").instance("genblk1.u")
    with pytest.raises(VetError, match="numbers of the generate blocks"):
        vet.module("top").instance("genblk2.u").connect("a", "1'b0")
