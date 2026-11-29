"""A driver lost on a signal of a generate block: what the review found (issue #117).

The review of rules H1 to H6 (test_lost_driver_generate.py) ran without Yosys. Every way to read
the signal, every kind of driver and every kind of block that it tried was reported. It found
three wrong ok and one cost.

RULES

H7  A signal of the module body and a signal of a generate block are two signals, also when
    their names read the same. A module can declare `\\g.mid ` with an escaped name beside a
    block `g` that declares `mid`. Each of the two is reported when it loses its driver, whatever
    the other one does.
H8  A run that loses no driver pays nothing for the generate blocks beyond the one walk of the
    drivers: the set of declared signals is built only when a candidate exists.

STATED LIMIT, open as an issue

- The scan joins every instance of a module under the name of the module. A signal counts as
  driven when one instance drives it, whatever the parameter values of that instance are. When a
  module has two instances and a run changes one of them, the signal that loses its driver in
  that one is hidden by the other, and the sign-off says ok. This holds for a signal of the
  module body too, since #58. A second, narrow review showed it for two instances with the same
  values and for two with different values.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from hdl_vet.ops import Vet
from hdl_vet.session import Session
from hdl_vet.slang_adapter import Design
from no_comparison import no_comparison  # noqa: F401

TOP = "module top (input logic a, output logic [1:0] y);\n  gm #(.MODE(0)) u_g (.a(a), .y(y));\nendmodule\n"
# the block signal loses its driver, the escaped one keeps it
BLOCK_LOSES = (
    "module gm #(parameter int MODE = 0) (input logic a, output logic [1:0] y);\n"
    "  logic \\g.mid ;\n"
    "  assign \\g.mid  = a;\n"
    "  if (1) begin : g\n"
    "    logic mid;\n"
    "    if (MODE == 0) begin : h\n"
    "      assign mid = a;\n"
    "    end\n"
    "  end\n"
    "  assign y = {g.mid, \\g.mid };\n"
    "endmodule\n"
)
# the escaped signal loses its driver, the block signal keeps it
BODY_LOSES = (
    "module gm #(parameter int MODE = 0) (input logic a, output logic [1:0] y);\n"
    "  logic \\g.mid ;\n"
    "  if (MODE == 0) begin : h\n"
    "    assign \\g.mid  = a;\n"
    "  end\n"
    "  if (1) begin : g\n"
    "    logic mid;\n"
    "    assign mid = a;\n"
    "  end\n"
    "  assign y = {\\g.mid , g.mid};\n"
    "endmodule\n"
)


def build(root: Path, gm: str) -> Vet:
    (root / "rtl").mkdir(parents=True)
    files = {"gm": gm, "top": TOP}
    for name, text in files.items():
        (root / "rtl" / f"{name}.sv").write_bytes(text.encode())
    filelist = root / "design.f"
    filelist.write_bytes("".join(f"rtl/{name}.sv\n" for name in files).encode())
    return Vet(Session(filelist, top="top"))


# --- H7 ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("gm", [BLOCK_LOSES, BODY_LOSES], ids=["the-block-signal", "the-escaped-signal"])
def test_two_signals_whose_names_read_the_same_are_two_signals(tmp_path, gm):
    vet = build(tmp_path / "d", gm)
    vet.module("top").instance("u_g").set_param("MODE", 1, was=0)
    result = vet.finish()
    assert not result.ok, result.report()
    assert "g.mid" in result.report(), result.report()


@pytest.mark.parametrize("gm", [BLOCK_LOSES, BODY_LOSES], ids=["the-block-signal", "the-escaped-signal"])
def test_such_a_design_is_ok_when_no_driver_is_lost(tmp_path, gm):
    vet = build(tmp_path / "d", gm)
    vet.module("top").add_wire("spare")
    result = vet.finish()
    assert result.ok, result.report()


# --- H8 ---------------------------------------------------------------------------------------------


def test_a_run_that_loses_no_driver_does_not_list_the_declared_signals(tmp_path, monkeypatch):
    def never(self):
        raise AssertionError("the declared signals of the generate blocks were listed")

    vet = build(tmp_path / "d", BLOCK_LOSES)
    vet.module("top").add_wire("spare")
    monkeypatch.setattr(Design, "generated_declared", never)
    assert vet.finish().ok
