"""The width probe of `override_net` needs no re-load of the session (#62).

The owner decided on 2026-11-21 to remove the extra load of the width probe first, then measure. Measured then on
a generated design: an `override_net` of a value costs three loads, and the probe is one of them (about 42 per cent
of the call). A fill literal (`'0`) skips the probe and costs two.

WP1 `override_net` of a value whose width the adapter can find costs as many loads of the session as the same call
    with a fill literal. The adapter finds the widths on the design it holds, from a second compilation of the same
    syntax trees with a probe bound into the module, as `fields.py` does for struct fields.
WP2 What is refused and what is taken does not change: a value of another width is refused with "width", also
    when one elaboration of the module has the width of the net and another has not. The rules P2-P4 of
    `tests/ops/test_override_review.py` stay as they are.
WP3 When the probe cannot find a width, the width is found as before, with a load, and the call is taken or refused
    as before. A name that only a wildcard import brings is not visible from a bind; `override_net` refuses it
    before the width ("cannot follow"), and still does.
WP4 A member of an interface (phase 7b) has its width found by the same probe, with no extra load.
WP5 The probe gives no width (None) when the bind cannot see a name that the value reads: a name of `$unit` or of a
    wildcard import is an undeclared name in the bind, which the compiler makes an implicit net of 1 bit. Found by
    the review on 2026-12-24: `bound_widths` gave 1 where the module sees 8. Today the loop check refuses such
    names first, so this rule keeps the width right without that gate.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from hdl_vet.ops import Vet, VetError
from hdl_vet.session import Session

TOP = (
    "module top (input logic [7:0] a, input logic [3:0] s, output logic [7:0] y);\n"
    "  logic [7:0] n;\n  assign n = a;\n  assign y = n;\nendmodule\n"
)


def vet_of(tmp_path: Path, files: dict[str, str], top: str = "top") -> Vet:
    tmp_path.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        (tmp_path / f"{name}.sv").write_text(text, encoding="utf-8")
    (tmp_path / "d.f").write_text("".join(f"{name}.sv\n" for name in files), encoding="utf-8")
    vet = Vet(Session(tmp_path / "d.f", top=top))
    vet.module(top).add_port("test_en", "input")
    return vet


def loads(vet: Vet, call) -> int:
    before = vet.session.reloads
    call()
    return vet.session.reloads - before


def test_a_value_costs_no_more_loads_than_a_fill_literal(tmp_path):
    """WP1."""
    fill = vet_of(tmp_path / "f", {"top": TOP})
    value = vet_of(tmp_path / "v", {"top": TOP})
    with_fill = loads(fill, lambda: fill.module("top").override_net("n", "'0", enable="test_en"))
    with_value = loads(value, lambda: value.module("top").override_net("n", "a ^ 8'h0f", enable="test_en"))
    assert with_value == with_fill, (with_value, with_fill)


def test_a_value_of_another_width_is_still_refused(tmp_path):
    """WP2."""
    vet = vet_of(tmp_path, {"top": TOP})
    with pytest.raises(VetError, match="width") as e:
        vet.module("top").override_net("n", "s", enable="test_en")
    assert str(e.value).startswith("override_net top: "), e.value


def test_a_width_that_differs_in_one_elaboration_is_refused(tmp_path):
    """WP2: two parameter sets of one module."""
    leaf = (
        "module leaf #(parameter int W = 8) (input logic [7:0] a, input logic [W-1:0] b, output logic [7:0] y);\n"
        "  logic [7:0] n;\n  assign n = a;\n  assign y = n;\nendmodule\n"
    )
    top = (
        "module top (input logic [7:0] a, output logic [7:0] y0, output logic [7:0] y1);\n"
        "  leaf #(.W(8)) u0 (.a(a), .b(a), .y(y0));\n  leaf #(.W(4)) u1 (.a(a), .b(a[3:0]), .y(y1));\nendmodule\n"
    )
    vet = vet_of(tmp_path, {"leaf": leaf, "top": top})
    vet.punch_port("test_en", "input", to="top.u0", all_instances=True)
    with pytest.raises(VetError, match="width") as e:
        vet.module("leaf", 2).override_net("n", "b", enable="test_en")
    assert str(e.value).startswith("override_net leaf: "), e.value


def test_a_name_of_a_wildcard_import_is_refused_as_before(tmp_path):
    """WP3."""
    pkg = "package p;\n  localparam logic [7:0] K = 8'h5a;\nendpackage\n"
    top = TOP.replace("module top", "module top\n  import p::*;\n ", 1)
    vet = vet_of(tmp_path, {"p": pkg, "top": top})
    with pytest.raises(VetError, match="cannot follow") as e:
        vet.module("top").override_net("n", "K", enable="test_en")
    assert str(e.value).startswith("override_net top: "), e.value


def test_an_interface_member_needs_no_extra_load(tmp_path):
    """WP4."""
    bus = "interface bus_if;\n  logic [7:0] a;\n  logic [3:0] b;\n  modport slave (input a, input b);\nendinterface\n"
    top = (
        "module top (input logic [7:0] x, output logic [7:0] y);\n  bus_if i0 ();\n  logic [7:0] n;\n"
        "  assign i0.a = x;\n  assign i0.b = x[3:0];\n  assign n = x;\n  assign y = n;\nendmodule\n"
    )
    fill = vet_of(tmp_path / "f", {"bus": bus, "top": top})
    value = vet_of(tmp_path / "v", {"bus": bus, "top": top})
    with_fill = loads(fill, lambda: fill.module("top").override_net("n", "'0", enable="test_en"))
    with_value = loads(value, lambda: value.module("top").override_net("n", "i0.a", enable="test_en"))
    assert with_value == with_fill, (with_value, with_fill)
    with pytest.raises(VetError, match="width"):
        value.module("top").override_net("y", "i0.b", enable="test_en")


UNIT = {"top": "localparam logic [7:0] U = 8'h5a;\n" + TOP}
WILDCARD = {
    "p": "package p;\n  localparam logic [7:0] U = 8'h5a;\nendpackage\n",
    "top": TOP.replace("module top", "module top\n  import p::*;\n ", 1),
}


@pytest.mark.parametrize("files", [UNIT, WILDCARD], ids=["unit", "wildcard"])
def test_the_probe_gives_no_width_for_a_name_it_cannot_see(tmp_path, files):
    """WP5: `U` has 8 bits in the module."""
    vet = vet_of(tmp_path, files)
    got = vet.session.loaded.bound_widths("top", ["U", "n"])
    assert got is None or all(w[0] in (None, 8) for w in got), got
