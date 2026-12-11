"""A header reached through a folder named in another case is one file (#125).

THE PROBLEM

The file list spells every part of a path as the disk holds it (`Spelling`). The include
lookup spelled only the last part so (`true_case`), and `Path.resolve()` does not fix case
on macOS. A header reached as `sub/defs.svh` and as `Sub/defs.svh`, while the disk holds
`sub/`, could then be in the design under two names. The raw-splice rule keys its marks and
its waiting splices by file, so two comment splices of that one header could be judged as
splices of two files, although together they change logic.

RULES

K1  A header that two `include lines reach through two spellings of a folder is one file of
    the design, spelled as the disk holds every part of it.
K2  An edit to that header through a session is kept, whichever spelling slang met first.

These tests run only where a wrong spelling survives `Path.resolve()` (macOS with its default
file system). On Windows `resolve()` fixes the case, and on Linux the wrong spelling is no
file, so there the problem cannot arise.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from hdl_vet.session import Session
from hdl_vet.slang_adapter import load
from vetkit import keeps_the_asked_spelling

DEFS = "`ifndef DEFS\n`define DEFS\n`define W 4\n`endif\n"


def two_spellings(tmp_path: Path, first: str, second: str) -> Path:
    if not keeps_the_asked_spelling(tmp_path):
        pytest.skip("a wrong spelling cannot survive here, so one header cannot become two")
    (tmp_path / "inc" / "sub").mkdir(parents=True)
    (tmp_path / "rtl").mkdir()
    (tmp_path / "inc" / "sub" / "defs.svh").write_text(DEFS)
    (tmp_path / "rtl" / "a.sv").write_text(f'`include "{first}"\nmodule a(input logic [`W-1:0] x);\nendmodule\n')
    (tmp_path / "rtl" / "t.sv").write_text(
        f'`include "{second}"\nmodule t(input logic [`W-1:0] p);\n  a u (.x(p));\nendmodule\n'
    )
    (tmp_path / "t.f").write_text("+incdir+inc\nrtl/a.sv\nrtl/t.sv\n")
    return tmp_path / "inc" / "sub" / "defs.svh"


@pytest.mark.parametrize(("first", "second"), [("sub/defs.svh", "Sub/defs.svh"), ("Sub/defs.svh", "sub/defs.svh")])
def test_a_header_reached_through_a_folder_in_two_cases_is_one_file(tmp_path, first, second):
    header = two_spellings(tmp_path, first, second)
    design = load(tmp_path / "t.f", top="t")
    assert [d for d in design.diagnostics() if d.severity == "error"] == []
    assert design.included == [header], design.included
    assert list(design.included_bytes) == [header]


@pytest.mark.parametrize(("first", "second"), [("sub/defs.svh", "Sub/defs.svh"), ("Sub/defs.svh", "sub/defs.svh")])
def test_an_edit_to_that_header_is_kept(tmp_path, first, second):
    header = two_spellings(tmp_path, first, second)
    s = Session(tmp_path / "t.f", top="t")
    (found,) = [p for p in s.files if p.suffix == ".svh"]
    assert found == header
    raw = s.text(header)
    at = raw.index(b"4")
    s.splice(header, at, at + 1, b"8")
    result = s.finish()
    assert header in result.files
    assert b"`define W 8" in result.files[header]
