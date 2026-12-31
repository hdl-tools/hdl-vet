"""The file list of the output tree is read the same way by every tool, or it is not written (#254).

`write_tree` writes one path or one define per line, without quotes. hdl-vet's own reader takes a whole
line as one path and expands `$VAR`. Verilator and the simulators split a line at blanks and take quotes
away. A path with a blank, or a define with a quote, is then read differently by them. The owner chose on
2026-12-31 to refuse such a list rather than to quote it: quoting would break the resume of hdl-vet's own
tree.

FF1 `write_tree` refuses, with an `OutputError` that starts with `refusing to write: ` and names the path or
    the define, when a source path, an include directory or a define name or value of the written list holds
    a blank (any whitespace), a quote (`"` or `'`) or a `$`. An include directory with a `+` is refused too,
    since `+incdir+a+b` names two directories.
FF2 The refusal comes before anything is written: no output directory and no temporary directory is left.
FF3 A design whose names hold none of them is written as before.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from hdl_vet.output import OutputError, write_tree
from hdl_vet.session import Session

TOP = "module top (input logic a, output logic y);\n  assign y = a;\nendmodule\n"


def design(root: Path, source: str = "rtl/top.sv", lines: tuple[str, ...] = ()) -> Path:
    (root / source).parent.mkdir(parents=True, exist_ok=True)
    (root / source).write_text(TOP)
    filelist = root / "design.f"
    filelist.write_text("\n".join((*lines, source)) + "\n")
    return filelist


def refused(tmp_path: Path, filelist: Path, named: str) -> None:
    s = Session(filelist, top="top")
    out = tmp_path / "out"
    with pytest.raises(OutputError, match=r"^refusing to write: ") as caught:
        write_tree(s, s.finish(), out)
    assert named in str(caught.value), caught.value
    assert not out.exists()
    assert [p.name for p in tmp_path.iterdir() if p.name.startswith(".hdl-vet-")] == []


@pytest.mark.parametrize("source", ["rtl/my top.sv", "rtl/it's.sv"])
def test_a_source_path_that_tools_read_differently_is_refused(tmp_path, source):
    """FF1, FF2."""
    refused(tmp_path, design(tmp_path / "in", source), source.rsplit("/", 1)[1])


def test_an_include_directory_with_a_blank_is_refused(tmp_path):
    """FF1."""
    root = tmp_path / "in"
    (root / "my inc").mkdir(parents=True)
    refused(tmp_path, design(root, lines=("+incdir+my inc",)), "my inc")


@pytest.mark.parametrize("line,named", [('+define+MSG="hi"', "MSG"), ("+define+W=a b", "W")])
def test_a_define_that_tools_read_differently_is_refused(tmp_path, line, named):
    """FF1."""
    refused(tmp_path, design(tmp_path / "in", lines=(line,)), named)


def test_a_plain_design_is_written(tmp_path):
    """FF3."""
    root = tmp_path / "in"
    (root / "inc").mkdir(parents=True)
    filelist = design(root, lines=("+incdir+inc", "+define+W=8"))
    s = Session(filelist, top="top")
    out = write_tree(s, s.finish(), tmp_path / "out")
    assert (out / "design.f").read_text() == "+incdir+inc\n+define+W=8\nrtl/top.sv\n"


def test_an_added_file_with_a_blank_is_refused(tmp_path):
    """FF1: a file that a script adds."""
    extra = tmp_path / "x" / "my extra.sv"
    extra.parent.mkdir()
    extra.write_text("module extra;\nendmodule\n")
    s = Session(design(tmp_path / "in"), top="top")
    s.add_file(extra)
    out = tmp_path / "out"
    with pytest.raises(OutputError, match=r"^refusing to write: .*my extra\.sv"):
        write_tree(s, s.finish(), out)
    assert not out.exists()
