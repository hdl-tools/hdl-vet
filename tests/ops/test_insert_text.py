"""`Module.insert_text`: raw text at a named place (phase 6; issue #43).

THE PROBLEM

`vet.splice` writes any text, at byte offsets. A script that wants a few lines behind an instance
or in front of `endmodule` has to find the offset in the text itself, and the offset is wrong as
soon as the generator writes the file again. The operations name what they edit. This one names
where raw text goes.

OWNER DECISIONS (2026-11-28, 2026-11-29)

- The places: before `endmodule`; before or after a named instance; before or after the
  declaration of a named net, variable or port; before or after the continuous assign to a named
  target. Each is found in the syntax tree. Whole lines are inserted.
- The call: `vet.module("core").insert_text(text, after="u_timer", waiver=...)`, with exactly one
  of `before=` and `after=`. The value is `"endmodule"` or a name. A keyword `kind=` settles a
  name that is both.
- The rule of a raw splice holds: a proof or a waiver.
- A second run with the same text at the same place is "skipped".
- A port that is declared in the header of the module is refused as an anchor.
- A name that the text declares and the module already has is left to the sign-off.

RULES

T1  `Module.insert_text(text, *, before=None, after=None, kind=None, waiver=None)`. `text` is a
    str that is not empty and not only blanks. Exactly one of `before` and `after` is given.
    `"endmodule"` is a value of `before` only.
T2  The anchor. A name is looked up in the module in three kinds: "instance", "declaration" (a
    net, a variable or a port) and "assign" (the target of a continuous assign, a plain name).
    `kind` names one of them. With no `kind`, exactly one kind must have the name. When more than
    one has it, the call is refused, and the message lists the kinds that have it. A net with an
    assign is a declaration and an assign, so it needs `kind`.
T3  The place. The text goes on lines of its own: in front of the first line of the statement of
    the anchor (`before`), behind its last line (`after`), or in front of the line of
    `endmodule`. A comment behind the statement on its last line stays on that line. The text is
    written with the line ends of the file, and it gets a line end when it has none.
T4  The text is raw. The call is judged as `vet.splice` of the same text at that place is (rules
    S2 to S12 of tests/ops/test_raw_splice.py): text of blanks and comments needs nothing; any
    other text marks the module for the comparison, with the label `splice <module>`, and needs
    a proof or a waiver. A refusal of that judgement starts with `insert_text <module>: ` here.
T5  The record. A call that writes is one record `insert_text` with the module as its target,
    "applied".
T6  A second run. When the lines directly at the place are already exactly the text (in front of
    the anchor for `before`, behind it for `after`), nothing is written, nothing is marked, and
    the record is "skipped". A waiver on such a call leaves no record.
T7  What is refused, each with `VetError` that starts with `insert_text <module>: ` and with
    nothing written:
    - no kind has the name: the message has the nearest names;
    - `kind` is given and that kind does not have the name;
    - more than one instance, declaration or assign of that kind has the name;
    - a port that is declared in the header of the module: the message names `add_port` and
      `before="endmodule"`;
    - an anchor whose statement comes from a macro or an include, is inside a generate block,
      holds a conditional directive, or declares or assigns more than this one name;
    - an anchor that does not have its lines to itself: other text stands in front of the
      statement on its first line, or behind it on its last line (a comment behind it is fine);
    - `endmodule` that does not start its line.
T8  A saved session keeps the mark and the waiver of the call. A group that is left by an
    exception takes the call back: no text, no mark, no record.

STATED LIMITS

- The text is not parsed. A name that it declares twice, a statement that is cut off, a module
  inside the text: the diagnostics of the sign-off report what the compiler reports, and the
  comparison judges the module as a whole.
- A place inside a generate block, inside an `always` block or inside the header is not named.
  Use `vet.splice`.
- T6 compares lines. The same text one line further away, or with other spacing, is not seen,
  and the text is written again.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from hdl_vet import equiv
from hdl_vet.ops import Vet, VetError
from override_design import CORE, FILES, TOP, Design, needs_yosys, records, statuses

pytestmark = [pytest.mark.equiv]

NOTE = "  // a note\n"
LOGIC = "  assign floating = en_i[0];\n"
WHY = "covered by the test tb_core"
TIMER = "  timer u_timer (.clk_i(clk_i), .rst_ni(rst_sync_n), .en_i(en_i[0]), .count_o(cnt), .irq_o(irq_raw));\n"
RST = "  assign rst_o    = rst_sync_n;\n"


@pytest.fixture
def design(tmp_path: Path) -> Design:
    return Design(tmp_path / "design")


PROVING = {"test_logic_that_nothing_reads_is_proved", "test_logic_that_changes_an_output_fails_the_sign_off"}


@pytest.fixture(autouse=True)
def no_yosys(monkeypatch, request):
    """Every test but the two that prove runs without Yosys."""
    if request.node.originalname not in PROVING:
        monkeypatch.setattr(equiv, "available", lambda: False)


def core(vet: Vet):
    return vet.module("core")


def variant(tmp_path: Path, old: str, new: str, module: str = "core") -> Design:
    text = {"core": CORE, "top": TOP}[module]
    assert old in text
    return Design(tmp_path / "design", {**FILES, module: text.replace(old, new)})


def refused(design: Design, *args: object, module: str = "core", **options: object) -> str:
    vet = design.vet()
    with pytest.raises(VetError) as caught:
        vet.module(module).insert_text(*args, **options)
    message = str(caught.value)
    assert message.startswith(f"insert_text {module}: "), message
    assert design.changed(vet) == set()
    assert statuses(vet) == []
    return message


# --- T3: the place ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("options", "old", "new"),
    [
        ({"after": "u_timer"}, TIMER, TIMER + NOTE),
        ({"before": "u_timer"}, TIMER, NOTE + TIMER),
        ({"before": "endmodule"}, RST + "endmodule\n", RST + NOTE + "endmodule\n"),
        ({"after": "seen"}, "  logic       seen;\n", "  logic       seen;\n" + NOTE),
        ({"before": "cnt"}, "  logic [7:0] cnt;\n", NOTE + "  logic [7:0] cnt;\n"),
        ({"after": "rst_o", "kind": "assign"}, RST, RST + NOTE),
        ({"before": "irq_o", "kind": "assign"}, "  assign irq_o ", NOTE + "  assign irq_o "),
    ],
)
def test_the_text_goes_on_lines_of_its_own_at_the_anchor(design, options, old, new):
    assert old in CORE
    vet = design.vet()
    core(vet).insert_text(NOTE, **options)
    assert design.text(vet, "core") == CORE.replace(old, new)
    assert statuses(vet) == [("insert_text", "core", "applied")]
    assert design.changed(vet) == {"core"}


def test_a_statement_over_several_lines_is_one_anchor(design):
    vet = design.vet()
    vet.module("top").insert_text(NOTE, after="u_core")
    assert design.text(vet, "top") == TOP.replace("  );\nendmodule\n", "  );\n" + NOTE + "endmodule\n")
    vet = design.vet()
    vet.module("top").insert_text(NOTE, before="u_core")
    assert design.text(vet, "top") == TOP.replace("  core u_core (\n", NOTE + "  core u_core (\n")


def test_a_comment_behind_the_statement_stays_on_its_line(tmp_path):
    design = variant(tmp_path, RST, "  assign rst_o    = rst_sync_n;  // to the pad\n")
    vet = design.vet()
    core(vet).insert_text(NOTE, after="rst_o", kind="assign")
    assert "  assign rst_o    = rst_sync_n;  // to the pad\n" + NOTE in design.text(vet, "core")


def test_text_with_no_line_end_gets_one(design):
    vet = design.vet()
    core(vet).insert_text("  // a note", after="u_timer")
    assert design.text(vet, "core") == CORE.replace(TIMER, TIMER + NOTE)


def test_several_lines_are_inserted_as_they_are(design):
    vet = design.vet()
    core(vet).insert_text("  // one\n\n  // two\n", before="endmodule")
    assert "  // one\n\n  // two\nendmodule\n" in design.text(vet, "core")


def test_the_line_ends_of_the_file_are_used(tmp_path):
    design = Design(tmp_path / "design", {**FILES, "core": CORE.replace("\n", "\r\n")})
    vet = design.vet()
    core(vet).insert_text("  // one\n  // two", after="u_timer")
    vet.session.refresh()
    text = vet.text(design.path("core"))
    assert b"irq_raw));\r\n  // one\r\n  // two\r\n\r\n" in text
    assert b"\n" not in text.replace(b"\r\n", b"")


# --- T1: the arguments ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "options",
    [
        {},
        {"before": "u_timer", "after": "u_sync"},
        {"after": "endmodule"},
        {"before": "u_timer", "kind": "cell"},
        {"before": "endmodule", "kind": "instance"},
        {"before": ""},
        {"before": 7},
    ],
)
def test_the_place_must_be_named_in_one_way(design, options):
    vet = design.vet()
    with pytest.raises((VetError, TypeError)) as caught:
        core(vet).insert_text(NOTE, **options)
    assert "insert_text core" in str(caught.value)
    assert design.changed(vet) == set()
    assert statuses(vet) == []


@pytest.mark.parametrize("text", ["", "  \n\t\n", b"  // bytes\n", 7, None])
def test_the_text_must_be_text(design, text):
    vet = design.vet()
    with pytest.raises((VetError, TypeError)) as caught:
        core(vet).insert_text(text, before="endmodule")
    assert "insert_text core" in str(caught.value)
    assert design.changed(vet) == set()


# --- T2: the kinds ----------------------------------------------------------------------------------

BOTH = "  logic       both;\n  assign both = en_i[1];\n"


def with_both(tmp_path: Path) -> Design:
    return variant(tmp_path, "  logic       floating;\n", "  logic       floating;\n" + BOTH)


def test_a_net_with_an_assign_needs_a_kind(tmp_path):
    message = refused(with_both(tmp_path), NOTE, after="both")
    assert "declaration" in message and "assign" in message and "kind" in message, message


@pytest.mark.parametrize(
    ("kind", "new"),
    [("declaration", "  logic       both;\n" + NOTE), ("assign", "  assign both = en_i[1];\n" + NOTE)],
)
def test_the_kind_settles_it(tmp_path, kind, new):
    design = with_both(tmp_path)
    vet = design.vet()
    core(vet).insert_text(NOTE, after="both", kind=kind)
    assert new in design.text(vet, "core")


@pytest.mark.parametrize(("name", "kind"), [("u_timer", "assign"), ("seen", "instance"), ("rst_o", "instance")])
def test_a_kind_that_does_not_have_the_name_is_refused(design, name, kind):
    message = refused(design, NOTE, after=name, kind=kind)
    assert repr(name) in message and kind in message, message


# --- T4: the text is raw ----------------------------------------------------------------------------


def test_blanks_and_comments_need_nothing(design):
    vet = design.vet()
    core(vet).insert_text(NOTE, after="u_timer")
    result = vet.finish()
    assert result.ok, result.report()
    assert result.equivalence == []


def test_logic_without_yosys_and_without_a_waiver_is_refused(design):
    message = refused(design, LOGIC, before="endmodule")
    assert "hdl-vet[equiv]" in message, message


def test_logic_without_yosys_and_with_a_waiver_is_waived(design):
    vet = design.vet()
    core(vet).insert_text(LOGIC, before="endmodule", waiver=WHY)
    assert statuses(vet) == [("insert_text", "core", "applied")]
    result = vet.finish()
    assert result.ok, result.report()
    assert records(result) == [("core", "waived")]
    assert result.equivalence[0].operations == ["splice core"]
    assert WHY in result.report()


@needs_yosys
def test_logic_that_nothing_reads_is_proved(design):
    vet = design.vet()
    core(vet).insert_text(LOGIC, before="endmodule")
    result = vet.finish()
    assert result.ok, result.report()
    assert records(result) == [("core", "proved")]
    assert result.equivalence[0].operations == ["splice core"]


@needs_yosys
def test_logic_that_changes_an_output_fails_the_sign_off(tmp_path):
    design = variant(tmp_path, RST, "  logic rst_q;\n  assign rst_o    = rst_sync_n & ~rst_q;\n")
    vet = design.vet()
    core(vet).insert_text("  assign rst_q = en_i[0];\n", before="endmodule")
    result = vet.finish()
    assert not result.ok
    assert records(result)[0][1] in ("refuted", "error"), result.report()


@pytest.mark.parametrize("waiver", ["", "   ", "two\nlines", 7])
def test_a_waiver_must_be_one_line_of_text(design, waiver):
    vet = design.vet()
    with pytest.raises((VetError, TypeError)) as caught:
        core(vet).insert_text(LOGIC, before="endmodule", waiver=waiver)
    assert "insert_text core" in str(caught.value)
    assert design.changed(vet) == set()


def test_a_name_that_the_module_has_is_left_to_the_sign_off(design):
    """Stated limit: the text is not parsed at the call."""
    vet = design.vet()
    core(vet).insert_text("  logic seen;\n", before="endmodule", waiver=WHY)
    result = vet.finish()
    assert not result.ok
    assert "seen" in result.report(), result.report()


# --- T6: a second run -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "options",
    [{"after": "u_timer"}, {"before": "u_timer"}, {"before": "endmodule"}, {"after": "rst_o", "kind": "assign"}],
)
def test_the_same_text_at_the_same_place_is_skipped(design, options):
    vet = design.vet()
    core(vet).insert_text(LOGIC, waiver=WHY, **options)
    once = design.text(vet, "core")
    core(vet).insert_text(LOGIC, waiver=WHY, **options)
    assert design.text(vet, "core") == once
    assert [status for _, _, status in statuses(vet)] == ["applied", "skipped"]


def test_a_skipped_call_leaves_no_mark(tmp_path):
    design = variant(tmp_path, "endmodule\n", NOTE + "endmodule\n")
    vet = design.vet()
    core(vet).insert_text("  // a note", before="endmodule", waiver=WHY)
    assert statuses(vet) == [("insert_text", "core", "skipped")]
    result = vet.finish()
    assert result.ok, result.report()
    assert result.equivalence == []
    assert WHY not in result.report()


def test_other_text_at_the_place_is_no_reason_to_skip(design):
    vet = design.vet()
    core(vet).insert_text(NOTE, before="endmodule")
    core(vet).insert_text("  // another note\n", before="endmodule")
    assert NOTE + "  // another note\nendmodule\n" in design.text(vet, "core")


# --- T7: what is refused ----------------------------------------------------------------------------


def test_a_name_that_no_kind_has_is_refused_with_the_nearest_names(design):
    message = refused(design, NOTE, after="u_timr")
    assert "u_timer" in message.replace("u_timr", ""), message


def test_a_port_of_the_header_is_refused(design):
    message = refused(design, NOTE, after="clk_i")
    assert "add_port" in message and "endmodule" in message, message


def test_a_port_of_the_header_with_an_assign_needs_the_kind_and_then_works(design):
    message = refused(design, NOTE, after="rst_o")
    assert "kind" in message, message
    message = refused(design, NOTE, after="rst_o", kind="declaration")
    assert "add_port" in message, message


REFUSED = {
    "two-instances-in-one-statement": (
        "  rst_sync #(.STAGES(3)) u_slow (.clk_i(clk_i), .rst_ni(rst_ni), .rst_no(rst_slow_n));\n",
        "  rst_sync #(.STAGES(3)) u_slow (.clk_i(clk_i), .rst_ni(rst_ni), .rst_no(rst_slow_n)),\n"
        "                         u_more (.clk_i(clk_i), .rst_ni(rst_ni), .rst_no(floating));\n",
        {"after": "u_slow"},
        "statement",
    ),
    "two-names-in-one-declaration": (
        "  logic       seen;\n",
        "  logic       seen, heard;\n",
        {"after": "seen"},
        "statement",
    ),
    "two-assigns-in-one-statement": (
        "  assign count_o  = cnt;\n" + RST,
        "  assign count_o  = cnt, rst_o = rst_sync_n;\n",
        {"after": "count_o", "kind": "assign"},
        "statement",
    ),
    "two-statements-on-one-line": (
        "  assign count_o  = cnt;\n" + RST,
        "  assign count_o  = cnt; assign rst_o = rst_sync_n;\n",
        {"after": "count_o", "kind": "assign"},
        "line",
    ),
    "text-in-front-on-the-line": (
        "  assign count_o  = cnt;\n" + RST,
        "  assign count_o  = cnt; assign rst_o = rst_sync_n;\n",
        {"before": "rst_o", "kind": "assign"},
        "line",
    ),
    "a-generate-block": (
        RST,
        "  if (1) begin : g_rst\n    assign rst_o = rst_sync_n;\n  end\n",
        {"after": "rst_o", "kind": "assign"},
        "generate",
    ),
    "a-macro": (
        RST,
        "`define DRIVE(t, v) assign t = v;\n  `DRIVE(rst_o, rst_sync_n)\n",
        {"after": "rst_o", "kind": "assign"},
        "macro",
    ),
    "a-directive": (
        RST,
        "  assign rst_o = rst_sync_n\n`ifdef SIM\n    | seen\n`endif\n    ;\n",
        {"after": "rst_o", "kind": "assign"},
        "directive",
    ),
    "endmodule-behind-a-statement": (
        RST + "endmodule\n",
        "  assign rst_o    = rst_sync_n; endmodule\n",
        {"before": "endmodule"},
        "endmodule",
    ),
}


@pytest.mark.parametrize("shape", REFUSED)
def test_an_anchor_without_lines_of_its_own_is_refused(tmp_path, shape):
    old, new, options, word = REFUSED[shape]
    message = refused(variant(tmp_path, old, new), NOTE, **options)
    assert word in message, message


# --- T8: a saved session, a group -------------------------------------------------------------------


def test_a_saved_session_keeps_the_mark_and_the_waiver(design, tmp_path):
    vet = design.vet()
    core(vet).insert_text(LOGIC, before="endmodule", waiver=WHY)
    vet.save(tmp_path / "saved.vet")
    result = Vet.restore(tmp_path / "saved.vet").finish()
    assert result.ok, result.report()
    assert records(result) == [("core", "waived")]
    assert WHY in result.report()


def test_a_group_that_is_left_by_an_exception_leaves_nothing(design):
    vet = design.vet()
    with pytest.raises(RuntimeError), vet.group():
        core(vet).insert_text(LOGIC, before="endmodule", waiver=WHY)
        raise RuntimeError("stop")
    assert design.changed(vet) == set()
    result = vet.finish()
    assert result.ok, result.report()
    assert result.equivalence == []
