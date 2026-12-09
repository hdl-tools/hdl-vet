"""Stated limits that had no test (#106, stage 10).

Each test pins one item of the chapter on limits that was `open`. A test that fails means that the
limit is gone or is stated wrongly, and the chapter has to change with it.

T1  A cell that the engine cannot judge is "error", and the call needs a waiver. A clock gate with
    a latch is such a cell (item "A cell that the check cannot judge").
T2  A file name or an include folder with a dollar sign gives "error", and so does a define value
    with a dollar sign, a backslash or a line break (item "Values and names"). The define values
    are pinned in tests/equiv/test_equiv_review.py. A quote, a backslash or a line break in a path
    cannot be made on every system, so only the dollar sign has a test here.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from hdl_vet import equiv
from override_design import FILES, Design, needs_yosys, with_enable

pytestmark = [pytest.mark.equiv]

# Off at 0: with `iso_i` at 0 the latch holds 1 and `q_o` is `d_i`.
GATE = (
    "module cg_cell (input logic d_i, input logic iso_i, output logic q_o);\n"
    "  logic l;\n"
    "  always_latch if (!d_i) l = ~iso_i;\n"
    "  assign q_o = d_i & l;\n"
    "endmodule\n"
)
WHY = "the cell is checked in its own bench"


def gate(core, **more: object) -> None:
    core.insert_cell_on_net(
        "rst_sync_n",
        "cg_cell",
        name="u_cg",
        data_in="d_i",
        data_out="q_o",
        enable_pin="iso_i",
        enable="test_en_i",
        **more,
    )


@needs_yosys
def test_a_clock_gate_with_a_latch_is_an_error(tmp_path):
    vet = Design(tmp_path / "design", {"cg_cell": GATE, **FILES}).vet()
    gate(with_enable(vet))
    result = vet.finish()
    assert not result.ok
    (record,) = result.equivalence
    assert record.status == "error", record
    assert "only flops are supported" in record.detail, record.detail


@needs_yosys
def test_a_clock_gate_with_a_latch_passes_with_a_waiver(tmp_path):
    vet = Design(tmp_path / "design", {"cg_cell": GATE, **FILES}).vet()
    gate(with_enable(vet), waiver=WHY)
    result = vet.finish()
    assert result.ok, result.report()
    (record,) = result.equivalence
    assert (record.status, record.check) == ("waived", "error")


M = "module m (input logic a, output logic y);\n  assign y = a;\nendmodule\n"


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode())
    return path


@needs_yosys
def test_a_file_name_with_a_dollar_sign_is_an_error(tmp_path):
    source = equiv.Source([_write(tmp_path / "a$b.sv", M)])
    result = equiv.check(source, source, "m")
    assert result.status == "error", result.detail
    assert "Yosys cannot take" in result.detail, result.detail


@needs_yosys
def test_an_include_folder_with_a_dollar_sign_is_an_error(tmp_path):
    inc = tmp_path / "i$c"
    inc.mkdir()
    source = equiv.Source([_write(tmp_path / "m.sv", M)], incdirs=[inc])
    result = equiv.check(source, source, "m")
    assert result.status == "error", result.detail
    assert "Yosys cannot take" in result.detail, result.detail
