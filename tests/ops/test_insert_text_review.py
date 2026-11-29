"""`Module.insert_text`: what the review found (issue #43).

The review of rules T1 to T8 (test_insert_text.py) ran without Yosys. It found one edit at a
wrong place that the sign-off called ok, one wrong "skipped", and two refusals with an untrue
message.

RULES

T9   Behind the statement on its last line, only blanks and one comment that ends on that line
     may stand: a `//` comment, or a `/* ... */` that opens and closes there. `/*/` opens a
     comment and does not close it. With such a line the text landed inside the comment, logic
     and all, with no waiver and no mark, and the sign-off said ok. The call is refused.
T10  "Skipped" compares whole lines. For `before`, the text must be the lines directly in front
     of the anchor, from the start of a line. The end of another line that reads like the text
     (`//  assign x = y;` in front of the anchor, for the text `  assign x = y;`) is not the text.
T11  An instance array that is in no generate block is refused with a message that says "array".
T12  A port is no anchor, wherever it is declared: a port of the header, and a port that the
     body declares in the old style (`module m (a); input a;`). The message says that the name
     is a port and names `add_port` and `before="endmodule"`. It does not say "header" for a
     port that the body declares.

STATED LIMITS

- T12: the declaration of an old-style port has lines of its own, and it is refused all the
  same. Use `vet.splice`.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from hdl_vet import equiv
from hdl_vet.ops import VetError
from override_design import CORE, FILES, Design, statuses

RST = "  assign rst_o    = rst_sync_n;\n"
LOGIC = "  assign floating = 1'b0;\n"
WHY = "covered by the test tb_core"


@pytest.fixture(autouse=True)
def no_yosys(monkeypatch):
    monkeypatch.setattr(equiv, "available", lambda: False)


def variant(tmp_path: Path, old: str, new: str) -> Design:
    assert old in CORE
    return Design(tmp_path / "design", {**FILES, "core": CORE.replace(old, new)})


def refused(design: Design, *args: object, **options: object) -> str:
    vet = design.vet()
    with pytest.raises(VetError) as caught:
        vet.module("core").insert_text(*args, **options)
    message = str(caught.value)
    assert message.startswith("insert_text core: "), message
    assert design.changed(vet) == set()
    assert statuses(vet) == []
    return message


# --- T9 ---------------------------------------------------------------------------------------------

OPEN = {
    "slash-star-slash": "  assign rst_o    = rst_sync_n; /*/\n  still a comment */\n",
    "a-comment-that-goes-on": "  assign rst_o    = rst_sync_n; /* starts here\n  ends here */\n",
    "two-comments": "  assign rst_o    = rst_sync_n; /* one */ /* two\n  */\n",
    "a-comment-and-text": "  assign rst_o    = rst_sync_n; /* one */ logic late;\n",
}


@pytest.mark.parametrize("shape", OPEN)
def test_a_comment_that_does_not_end_on_the_line_is_refused(tmp_path, shape):
    message = refused(variant(tmp_path, RST, OPEN[shape]), LOGIC, after="rst_o", kind="assign", waiver=WHY)
    assert "line" in message, message


@pytest.mark.parametrize("comment", ["// to the pad", "/* to the pad */", "/**/", "// has */ in it", "/* a // b */"])
def test_a_comment_that_ends_on_the_line_is_fine(tmp_path, comment):
    line = f"  assign rst_o    = rst_sync_n; {comment}\n"
    design = variant(tmp_path, RST, line)
    vet = design.vet()
    vet.module("core").insert_text(LOGIC, after="rst_o", kind="assign", waiver=WHY)
    assert line + LOGIC in design.text(vet, "core")
    result = vet.finish()
    assert result.ok, result.report()
    assert [r.status for r in result.equivalence] == ["waived"]


# --- T10 --------------------------------------------------------------------------------------------

TAILS = {
    "a-commented-copy": (
        "  logic       seen;\n",
        "  //  assign floating = 1'b0;\n  logic       seen;\n",
        LOGIC,
        "seen",
    ),
    "the-end-of-another-line": (
        "  logic       seen;\n",
        "  wire w2, w3; assign w3 = 1'b0;\n  logic       seen;\n",
        "assign w3 = 1'b0;",
        "seen",
    ),
    "the-end-of-a-comment": ("  logic       seen;\n", "  // see the note\n  logic       seen;\n", "note", "seen"),
}


@pytest.mark.parametrize("shape", TAILS)
def test_the_end_of_another_line_is_not_the_text(tmp_path, shape):
    old, new, text, anchor = TAILS[shape]
    design = variant(tmp_path, old, new)
    vet = design.vet()
    vet.module("core").insert_text(text, before=anchor, waiver=WHY)
    assert statuses(vet) == [("insert_text", "core", "applied")]
    assert new.replace("  logic       seen;\n", text.rstrip("\n") + "\n  logic       seen;\n") in design.text(
        vet, "core"
    )


def test_the_same_lines_in_front_are_still_skipped(tmp_path):
    note = "  // a note\n  // of two lines\n"
    design = variant(tmp_path, "  logic       seen;\n", note + "  logic       seen;\n")
    vet = design.vet()
    vet.module("core").insert_text(note, before="seen")
    assert statuses(vet) == [("insert_text", "core", "skipped")]


# --- T11, T12 ---------------------------------------------------------------------------------------


def test_an_instance_array_is_refused_as_an_array(tmp_path):
    design = variant(
        tmp_path,
        RST,
        RST + "  rst_sync #(.STAGES(2)) u_more [0:0] (.clk_i(clk_i), .rst_ni(rst_ni), .rst_no(floating));\n",
    )
    message = refused(design, "  // a note\n", before="u_more")
    assert "array" in message and "generate" not in message, message


OLD_STYLE = (
    "module core (clk_i, rst_ni, en_i, count_o, irq_o, rst_o);\n"
    "  input  logic       clk_i;\n"
    "  input  logic       rst_ni;\n"
    "  input  logic [1:0] en_i;\n"
    "  output logic [7:0] count_o;\n"
    "  output logic       irq_o;\n"
    "  output logic       rst_o;\n"
)


def test_a_port_that_the_body_declares_is_refused_and_not_called_a_header_port(tmp_path):
    header = CORE[: CORE.index(");\n") + 3]
    design = variant(tmp_path, header, OLD_STYLE)
    message = refused(design, "  // a note\n", after="en_i")
    assert "port" in message and "add_port" in message and "endmodule" in message, message
    assert "header" not in message, message
