"""A driver lost on a signal that is declared inside a generate block (issue #117).

`tests/core/test_lost_driver.py` (#58) made the sign-off compare the drivers of every signal
before and after a run, so that a driver lost through a generate branch that the elaboration no
longer takes is reported. That scan took the top-level declarations of each module. A signal
that is declared inside a generate block was no candidate, and a driver lost on one was not
reported. Measured on `main` at c0730bd:

    module gm #(parameter int MODE = 0) (input logic a, output logic y);
      if (1) begin : g
        logic mid;
        if (MODE == 0) begin : h
          assign mid = a;                 // the only driver
        end
      end
      assign y = g.mid;
    endmodule

`set_param("MODE", 1, was=0)` on the instance: `mid` has no driver, `y` reads it, the compiler
says nothing, and the sign-off said ok.

Owner decision of 2026-11-29: the comparison also takes the signals that are declared in generate
blocks, by their scoped name in the elaborated design.

RULES

H1  A signal that is declared inside a generate block, that had a driver before the run and has
    none after, and that something still reads, is reported, and the sign-off is not ok. The
    rules D3 to D7 of test_lost_driver.py hold for it as for a signal of the module body.
H2  The report names the module and the signal by its scoped name in that module: the names of
    the blocks, with the index of a loop, then the name (`g.mid`, `g[1].t`, `o.i.mid`).
H3  Each elaborated block is looked at by itself. A signal of one pass of a generate loop that
    loses its driver is reported with the index of that pass, and the other passes are not.
H4  A signal whose block the edited design no longer elaborates has gone, it has not lost a
    driver, and it is not reported (rule D7).
H5  A signal of a generate block that nothing reads is not reported when it loses its driver
    (rule D3).
H6  A run that removes no driver is unchanged, also in a design with generate blocks, loops and
    blocks inside blocks: nothing is added to the report.

STATED LIMITS

- The candidates are the nets and variables that a generate block declares. A signal that a
  procedural block inside a generate block declares is not one.
- This scan joins the instances of a module, as the scan of #58 does. The comparison by the path
  of the instance of test_lost_driver_paths.py (#180, #186) reports a signal that another
  instance still drives.
- A driver lost through a hierarchical assignment from another module is not looked at, as
  before.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from hdl_vet.ops import Vet
from hdl_vet.session import Session
from no_comparison import no_comparison  # noqa: F401

GM = (
    "module gm #(parameter int MODE = 0) (input logic a, output logic y);\n"
    "  if (1) begin : g\n"
    "    logic mid;\n"
    "    if (MODE == 0) begin : h\n"
    "      assign mid = a;\n"
    "    end\n"
    "  end\n"
    "  assign y = {read};\n"
    "endmodule\n"
)
LOOP = (
    "module gm #(parameter int MODE = 0) (input logic [1:0] a, output logic [1:0] y);\n"
    "  for (genvar i = 0; i < 2; i++) begin : g\n"
    "    logic t;\n"
    "    if (MODE == 0 || i == 0) begin : d\n"
    "      assign t = a[i];\n"
    "    end\n"
    "    assign y[i] = t;\n"
    "  end\n"
    "endmodule\n"
)
NESTED = (
    "module gm #(parameter int MODE = 0) (input logic a, output logic y);\n"
    "  if (1) begin : o\n"
    "    if (1) begin : i\n"
    "      logic mid;\n"
    "      if (MODE == 0) begin : h\n"
    "        assign mid = a;\n"
    "      end\n"
    "    end\n"
    "  end\n"
    "  assign y = o.i.mid;\n"
    "endmodule\n"
)
GONE = (
    "module gm #(parameter int MODE = 0) (input logic a, output logic y);\n"
    "  if (MODE == 0) begin : g\n"
    "    logic mid;\n"
    "    assign mid = a;\n"
    "    assign y = mid;\n"
    "  end else begin : g\n"
    "    assign y = a;\n"
    "  end\n"
    "endmodule\n"
)
TOP = "module top (input logic {w}a, output logic {w}y);\n  gm #(.MODE(0)) u_g (.a(a), .y(y));\nendmodule\n"


def build(root: Path, gm: str, width: str = "") -> Vet:
    (root / "rtl").mkdir(parents=True)
    files = {"gm": gm, "top": TOP.format(w=width)}
    for name, text in files.items():
        (root / "rtl" / f"{name}.sv").write_bytes(text.encode())
    filelist = root / "design.f"
    filelist.write_bytes("".join(f"rtl/{name}.sv\n" for name in files).encode())
    return Vet(Session(filelist, top="top"))


def switched(vet: Vet):
    vet.module("top").instance("u_g").set_param("MODE", 1, was=0)
    return vet.finish()


# --- H1, H2 -----------------------------------------------------------------------------------------


def test_a_driver_lost_on_a_signal_of_a_generate_block_is_reported(tmp_path):
    """Before this part the sign-off said ok."""
    result = switched(build(tmp_path / "d", GM.format(read="g.mid")))
    assert not result.ok, result.report()
    report = result.report()
    assert "gm" in report and "g.mid" in report, report


def test_a_block_inside_a_block_gives_the_whole_scoped_name(tmp_path):
    result = switched(build(tmp_path / "d", NESTED))
    assert not result.ok, result.report()
    assert "o.i.mid" in result.report(), result.report()


# --- H3 ---------------------------------------------------------------------------------------------


def test_a_pass_of_a_loop_is_named_with_its_index(tmp_path):
    result = switched(build(tmp_path / "d", LOOP, "[1:0] "))
    assert not result.ok, result.report()
    report = result.report()
    assert "g[1].t" in report, report
    assert "g[0].t" not in report, report


# --- H4, H5, H6 -------------------------------------------------------------------------------------


def test_a_signal_whose_block_is_gone_is_not_reported(tmp_path):
    result = switched(build(tmp_path / "d", GONE))
    assert "mid" not in result.report(), result.report()


def test_a_signal_of_a_generate_block_that_nothing_reads_is_not_reported(tmp_path):
    result = switched(build(tmp_path / "d", GM.format(read="a")))
    assert "g.mid" not in result.report(), result.report()


@pytest.mark.parametrize(("gm", "width"), [(GM.format(read="g.mid"), ""), (LOOP, "[1:0] "), (NESTED, ""), (GONE, "")])
def test_a_run_that_removes_no_driver_is_unchanged(tmp_path, gm, width):
    vet = build(tmp_path / "d", gm, width)
    vet.module("top").add_wire("spare")
    result = vet.finish()
    assert result.ok, result.report()
    assert "driver" not in result.report(), result.report()
