"""A comment that is a directive for a tool (decision 29).

A splice that changes only blanks and comments needs nothing: no comparison and no waiver (`equivalent_bytes`,
item (e)). But Yosys skips the text between `// synopsys translate_off` and `// synopsys translate_on`, and other
tools read `// synopsys full_case` or `// verilator lint_off`. Until now such a comment counted as a comment: a
splice that put `translate_off` around an assignment signed off "ok" with no comparison, while Yosys no longer
read the assignment. That was U4 of tests/ops/test_stated_limits_splice.py, and a wrong "ok".

RULES

DC1 A comment is a tool directive when its first word, after `//` or `/*` and blanks, is one of `pragma`,
    `synopsys`, `synthesis`, `xilinx`, `altera`, `cadence`, `ambit`, `verilator`, `yosys`, `coverage` or
    `spyglass`, or when it holds one of the words `translate_off`, `translate_on`, `synthesis_off`,
    `synthesis_on`, `full_case`, `parallel_case`, `lint_off` or `lint_on` anywhere. Case does not count.
DC2 A splice that adds, removes or changes a tool directive is not "blanks and comments only". It is
    judged as a change of logic: with no Yosys and no waiver it is refused, with a waiver it is accepted.
    This holds for `Vet.splice` and for `insert_text`.
DC3 A tool directive that moves to another place among the tokens is a change (DC2). One that only moves
    over blanks, with the same text, is not.
DC4 A splice that changes an ordinary comment needs nothing, also beside a tool directive that stays as it
    was.
DC5 With Yosys, a splice that puts `// synopsys translate_off` around an assignment is compared, and so
    is one that takes such a comment away. Neither signs off "ok".

STATED LIMIT

- A directive of a tool that starts with another word and holds none of the words of DC1 is a comment.
  A splice that adds one needs nothing.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from hdl_vet import equiv
from hdl_vet.ops import Vet, VetError
from hdl_vet.session import Session

WHY = "the reviewer looked at it"
needs_yosys = pytest.mark.skipif(not equiv.available(), reason="Yosys (hdl-vet[equiv]) is not installed")


def top(body: str) -> str:
    return f"module top (input logic a, input logic [1:0] s, output logic y);\n{body}endmodule\n"


ASSIGN = "  assign y = a;\n"
CASE = "  always_comb begin\n    case (s)\n      2'd0: y = a;\n      default: y = 1'b0;\n    endcase\n  end\n"


def vet_of(tmp_path: Path, body: str) -> tuple[Vet, Path]:
    root = tmp_path / "design"
    (root / "rtl").mkdir(parents=True)
    path = root / "rtl" / "top.sv"
    path.write_bytes(top(body).encode())
    (root / "design.f").write_bytes(b"rtl/top.sv\n")
    return Vet(Session(root / "design.f", top="top")), path


def splice(vet: Vet, path: Path, old: str, new: str, **more: object) -> None:
    at = vet.text(path).index(old.encode())
    vet.splice(path, at, at + len(old), new.encode(), old=old.encode(), **more)


def signs_off_with_nothing(vet: Vet) -> None:
    result = vet.finish()
    assert result.ok, result.report()
    assert result.equivalence == [] and result.outside == [], result.report()


@pytest.fixture
def no_yosys(monkeypatch):
    monkeypatch.setattr(equiv, "available", lambda: False)


DIRECTIVES = [
    "// synopsys translate_off",
    "// synthesis translate_off",
    "// pragma translate_off",
    "// xilinx translate_off",
    "/* synopsys translate_off */",
    "//synopsys translate_off",
    "// SYNOPSYS TRANSLATE_OFF",
    "// pragma synthesis_off",
    "// synopsys full_case parallel_case",
    "// verilator lint_off WIDTH",
    "// coverage off",
    "// spyglass disable_block W123",
    "// cadence map_to_mux",
    "// yosys keep",
    "// note: translate_off follows",
    "// lint_off here",
]


# --- DC1, DC2 --------------------------------------------------------------------------------------


@pytest.mark.parametrize("directive", DIRECTIVES)
def test_an_added_directive_is_refused_with_no_yosys_and_no_waiver(tmp_path, no_yosys, directive):
    vet, path = vet_of(tmp_path, ASSIGN)
    with pytest.raises(VetError) as caught:
        splice(vet, path, "  assign y", f"  {directive}\n  assign y")
    assert str(caught.value).startswith("splice top.sv: the equivalence check needs Yosys"), caught.value


@pytest.mark.parametrize("directive", ["// synopsys translate_off", "/* synopsys full_case */"])
def test_a_removed_directive_is_refused_with_no_yosys_and_no_waiver(tmp_path, no_yosys, directive):
    vet, path = vet_of(tmp_path, f"  {directive}\n" + ASSIGN)
    with pytest.raises(VetError):
        splice(vet, path, f"  {directive}\n", "")


def test_a_changed_directive_is_refused(tmp_path, no_yosys):
    vet, path = vet_of(tmp_path, "  // synopsys translate_on\n" + ASSIGN)
    with pytest.raises(VetError):
        splice(vet, path, "translate_on", "translate_off")


def test_a_directive_on_a_case_is_refused(tmp_path, no_yosys):
    vet, path = vet_of(tmp_path, CASE)
    with pytest.raises(VetError):
        splice(vet, path, "case (s)", "case (s) // synopsys full_case")


def test_a_directive_with_a_waiver_is_accepted(tmp_path, no_yosys):
    vet, path = vet_of(tmp_path, ASSIGN)
    splice(vet, path, "  assign y", "  // synopsys translate_off\n  assign y", waiver=WHY)
    vet.session.refresh()
    assert b"translate_off" in vet.text(path)


def test_insert_text_of_a_directive_is_refused(tmp_path, no_yosys):
    vet, _ = vet_of(tmp_path, ASSIGN)
    with pytest.raises(VetError) as caught:
        vet.module("top").insert_text("// synopsys translate_off", before="endmodule")
    assert str(caught.value).startswith("insert_text top: "), caught.value


def test_insert_text_of_a_directive_with_a_waiver_is_accepted(tmp_path, no_yosys):
    vet, path = vet_of(tmp_path, ASSIGN)
    vet.module("top").insert_text("// synopsys translate_off", before="endmodule", waiver=WHY)
    vet.session.refresh()
    assert b"translate_off" in vet.text(path)


# --- DC3 -------------------------------------------------------------------------------------------


def test_a_directive_moved_over_a_token_is_refused(tmp_path, no_yosys):
    vet, path = vet_of(tmp_path, "  // synopsys translate_off\n" + ASSIGN + "  // synopsys translate_on\n")
    with pytest.raises(VetError):
        splice(
            vet,
            path,
            "  // synopsys translate_off\n  assign y = a;\n",
            "  assign y = a;\n  // synopsys translate_off\n",
        )


def test_a_directive_moved_over_blanks_needs_nothing(tmp_path, no_yosys):
    vet, path = vet_of(tmp_path, "  // synopsys translate_off\n" + ASSIGN + "  // synopsys translate_on\n")
    splice(vet, path, "  // synopsys translate_off\n", "\n\n    // synopsys translate_off\n")
    signs_off_with_nothing(vet)


# --- DC4 -------------------------------------------------------------------------------------------


def test_an_ordinary_comment_needs_nothing(tmp_path, no_yosys):
    vet, path = vet_of(tmp_path, ASSIGN)
    splice(vet, path, "  assign y", "  // the output follows a\n  assign y")
    signs_off_with_nothing(vet)


def test_an_ordinary_comment_beside_a_directive_needs_nothing(tmp_path, no_yosys):
    vet, path = vet_of(
        tmp_path, "  // synopsys translate_off\n  // old note\n" + ASSIGN + "  // synopsys translate_on\n"
    )
    splice(vet, path, "// old note", "// new note")
    signs_off_with_nothing(vet)


def test_the_words_of_dc1_inside_another_word_do_not_count(tmp_path, no_yosys):
    vet, path = vet_of(tmp_path, ASSIGN)
    splice(vet, path, "  assign y", "  // the pragmatic choice, see coverage_report and synthesisable_core\n  assign y")
    signs_off_with_nothing(vet)


# --- DC5 -------------------------------------------------------------------------------------------


@needs_yosys
@pytest.mark.equiv
def test_translate_off_around_an_assignment_is_compared(tmp_path):
    vet, path = vet_of(tmp_path, ASSIGN)
    splice(vet, path, "  assign y = a;\n", "  // synopsys translate_off\n  assign y = a;\n  // synopsys translate_on\n")
    result = vet.finish()
    assert [r.module for r in result.equivalence] == ["top"], result.report()
    assert not result.ok and result.equivalence[0].status != "proved", result.report()


@needs_yosys
@pytest.mark.equiv
def test_the_removal_of_translate_off_is_compared(tmp_path):
    vet, path = vet_of(tmp_path, "  // synopsys translate_off\n" + ASSIGN + "  // synopsys translate_on\n")
    splice(vet, path, "  // synopsys translate_off\n", "")
    result = vet.finish()
    assert [r.module for r in result.equivalence] == ["top"], result.report()
    assert not result.ok and result.equivalence[0].status != "proved", result.report()


# --- stated limit ----------------------------------------------------------------------------------


def test_a_directive_of_another_word_is_a_comment(tmp_path, no_yosys):
    vet, path = vet_of(tmp_path, ASSIGN)
    splice(vet, path, "  assign y", "  // mytool keep_hierarchy\n  assign y")
    signs_off_with_nothing(vet)
