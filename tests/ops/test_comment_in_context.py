"""A comment in a file that is read with its headers (phase 9, item (e)).

A splice that changes only blanks and comments needs nothing: no comparison and no waiver. Until
now the test for "only blanks and comments" read the file by itself. A file that uses a macro of
a header, or a define of the filelist, does not read by itself, so the answer was "in doubt" and
the module was marked. The phase 9 spike measured it on the corpus: `insert_text` of a comment
before `endmodule` in `fifo_v3` (it uses `ASSERT` of `assertions.svh`) was compared and failed
with "the input design is undefined at a port".

RULES

CC1 The file is read as the design reads it: with the headers that it includes, found as the load
    finds them (the folder of the file, then the include folders of the filelist), and with the
    defines of the filelist. A splice that leaves that reading equal, and the tokens of the file
    equal, is blanks and comments only: it needs nothing.
CC2 This holds for a header in the folder of the file, for a header in an include folder of the
    filelist, and for a macro defined with `+define+` in the filelist.
CC3 A change of logic in such a file is still a change of logic: with no Yosys and no waiver it is
    refused as before.
CC4 A splice that meets the line of a directive is judged as before: a comment put into the body
    of a `define marks the module.
CC5 When the reading with the headers fails for any reason, the answer is "in doubt" and the module
    is marked, as before. (The load reads each source file with its headers and the defines of the
    filelist only, so a design that loads reads this way too.)
CC6 `insert_text` of a comment before `endmodule` in `fifo_v3` of the corpus signs off with no
    comparison.

This closes L9 of tests/ops/test_stated_limits_stage6.py and its item in the chapter on limits.

STATED LIMIT (found by the review)

- A splice in a header is judged in the header alone, not in the files that include it. A header
  that uses a macro which its includer defines before the include does not read alone, so a
  comment added there is "in doubt" and needs a waiver.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from hdl_vet import equiv
from hdl_vet.ops import Vet, VetError
from hdl_vet.session import Session
from override_design import Design

WHY = "the reviewer looked at it"
PLAIN = "module plain (input logic a, output logic y);\n  assign y = a;\nendmodule\n"


@pytest.fixture(autouse=True)
def no_yosys(monkeypatch):
    monkeypatch.setattr(equiv, "available", lambda: False)


def top(include: str) -> str:
    return (
        include + "module top (input logic a, output logic y, output logic z);\n"
        "  plain u (.a(a), .y(z));\n"
        "  assign y = a & `ONE;\n"
        "endmodule\n"
    )


def comment(design: Design, vet: Vet, **options: object) -> None:
    design.replace(vet, "top", b"  assign y", b"  // a note\n  assign y", **options)


def signs_off_with_nothing(vet: Vet) -> None:
    result = vet.finish()
    assert result.ok, result.report()
    assert result.equivalence == [] and result.outside == [], result.report()


@pytest.fixture
def beside(tmp_path) -> Design:
    design = Design(tmp_path / "design", {"plain": PLAIN, "top": top('`include "defs.svh"\n')})
    (design.root / "rtl" / "defs.svh").write_bytes(b"`define ONE 1'b1\n")
    return design


# --- CC1, CC2 --------------------------------------------------------------------------------------


def test_a_comment_in_a_file_with_a_header_beside_it_needs_nothing(beside):
    vet = beside.vet()
    comment(beside, vet)
    signs_off_with_nothing(vet)


def test_a_comment_in_a_file_with_a_header_in_an_include_folder_needs_nothing(tmp_path):
    design = Design(tmp_path / "design", {"plain": PLAIN, "top": top('`include "defs.svh"\n')})
    (design.root / "inc").mkdir()
    (design.root / "inc" / "defs.svh").write_bytes(b"`define ONE 1'b1\n")
    design.filelist.write_bytes(b"+incdir+inc\nrtl/plain.sv\nrtl/top.sv\n")
    vet = design.vet()
    assert vet.design.diagnostics() == []
    comment(design, vet)
    signs_off_with_nothing(vet)


def test_a_comment_in_a_file_with_a_define_of_the_filelist_needs_nothing(tmp_path):
    design = Design(tmp_path / "design", {"plain": PLAIN, "top": top("")})
    design.filelist.write_bytes(b"+define+ONE=1'b1\nrtl/plain.sv\nrtl/top.sv\n")
    vet = design.vet()
    assert vet.design.diagnostics() == []
    comment(design, vet)
    signs_off_with_nothing(vet)


# --- CC3 -------------------------------------------------------------------------------------------


def test_a_change_of_logic_in_such_a_file_is_still_refused(beside):
    vet = beside.vet()
    with pytest.raises(VetError) as caught:
        beside.replace(vet, "top", b"assign y = a &", b"assign y = a |")
    assert str(caught.value).startswith("splice top.sv: the equivalence check needs Yosys"), caught.value


def test_a_comment_that_changes_a_token_is_still_refused(beside):
    vet = beside.vet()
    with pytest.raises(VetError):
        beside.replace(vet, "top", b"a & `ONE", b"a & /* no */ 1'b0")


# --- CC4 -------------------------------------------------------------------------------------------


def test_a_comment_in_the_body_of_a_define_marks_the_module(tmp_path):
    text = (
        "`define ONE \\\n  1'b1\n"
        "module top (input logic a, output logic y, output logic z);\n"
        "  plain u (.a(a), .y(z));\n  assign y = a & `ONE;\nendmodule\n"
    )
    design = Design(tmp_path / "design", {"plain": PLAIN, "top": text})
    vet = design.vet()
    with pytest.raises(VetError):
        design.replace(vet, "top", b"  1'b1\n", b"  // a note\n  1'b1\n")


# --- CC6 -------------------------------------------------------------------------------------------


@pytest.mark.corpus
def test_a_comment_before_endmodule_in_fifo_v3_of_the_corpus_needs_nothing():
    import corpus  # tests/support

    (d,) = [d for d in corpus.designs() if d.id == "demo_ss-flat"]
    built = d.build(Path(__file__).resolve().parents[2] / ".corpus")
    vet = Vet(Session(built.filelist, top=built.top))
    vet.module("fifo_v3", instances=len(vet.module_paths("fifo_v3"))).insert_text("// a note", before="endmodule")
    assert vet.session._marks == []
    signs_off_with_nothing(vet)


# --- stated limit: a header is judged alone ---------------------------------------------------------


def test_a_comment_in_a_header_that_needs_its_includer_needs_a_waiver(tmp_path):
    text = '`define BASE 1\'b1\n`include "defs.svh"\n' + top("")
    design = Design(tmp_path / "design", {"plain": PLAIN, "top": text})
    header = design.root / "rtl" / "defs.svh"
    header.write_bytes(b"`define ONE `BASE\nlocalparam P = `BASE;\n")
    vet = design.vet()
    assert vet.design.diagnostics() == []
    with pytest.raises(VetError):
        vet.splice(header, 0, 0, b"// a note\n")
    vet.splice(header, 0, 0, b"// a note\n", waiver=WHY)
