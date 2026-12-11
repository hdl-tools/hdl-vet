"""What the review of the fix of #125 found. The rules K1 and K2 are in test_header_folder_case.py.

K3  The include lookup changes the spelling of a header path only to name the same file. A header
    that is given only as an override (it is not on disk), in a folder whose name differs in case
    from a folder on disk, keeps its spelling, and the design uses the bytes of the override. The
    first version of the fix spelled the folder as the disk holds it, so the override was filed
    under another file of the disk. On a file system that tells case apart (Linux), the bytes of
    that other file could be read instead.
K4  One load lists each folder at most once to spell the headers it includes (the file list,
    which spells the sources, lists the folders above them once more). The first version of
    the fix listed every folder of the path again for each header, which made a load of 500
    headers about five times slower.

STATED LIMIT

- K3 holds where paths compare with their case (Linux, macOS). On Windows a path compares without
  case, so in a folder that Windows was told to treat as case-sensitive, an override-only header
  can still take the spelling of a file on disk. The old lookup did the same for the last part of
  a path. A session cannot reach this: it reads every header from disk, so its overrides carry the
  spelling the disk holds. That is why the manual has no item for it.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from hdl_vet.slang_adapter import load
from vetkit import ignores_case


def test_an_override_in_a_folder_of_another_case_keeps_its_spelling(tmp_path: Path):
    if ignores_case(tmp_path):
        pytest.skip("two folders that differ only in case cannot be told apart here")
    (tmp_path / "inc" / "sub").mkdir(parents=True)
    (tmp_path / "rtl").mkdir()
    (tmp_path / "inc" / "sub" / "x.svh").write_text("`define W 9\n")
    (tmp_path / "rtl" / "t.sv").write_text('`include "Sub/x.svh"\nmodule t(input logic [`W-1:0] a);\nendmodule\n')
    (tmp_path / "t.f").write_text("+incdir+inc\nrtl/t.sv\n")
    given = tmp_path / "inc" / "Sub" / "x.svh"
    design = load(tmp_path / "t.f", top="t", overrides={given: b"`define W 4\n"})
    assert [d for d in design.diagnostics() if d.severity == "error"] == []
    assert design.included == [given], design.included
    assert design.included_bytes[given] == b"`define W 4\n"


def test_one_load_lists_a_folder_of_the_headers_once(tmp_path: Path, monkeypatch):
    count = 60
    (tmp_path / "inc" / "sub").mkdir(parents=True)
    (tmp_path / "rtl").mkdir()
    for k in range(count):
        (tmp_path / "inc" / "sub" / f"h{k}.svh").write_text(f"`define H{k} {k}\n")
    includes = "".join(f'`include "sub/h{k}.svh"\n' for k in range(count))
    (tmp_path / "rtl" / "t.sv").write_text(includes + "module t;\nendmodule\n")
    (tmp_path / "t.f").write_text("+incdir+inc\nrtl/t.sv\n")
    listed: list[str] = []
    real = os.scandir

    def counting(path=".", *args, **kwargs):
        listed.append(os.fspath(path))
        return real(path, *args, **kwargs)

    monkeypatch.setattr(os, "scandir", counting)
    design = load(tmp_path / "t.f", top="t")
    assert len(design.included) == count
    assert listed.count(os.fspath(tmp_path / "inc" / "sub")) == 1, listed
    # The file list spells its sources with a Spelling of its own, so a folder above them is listed twice.
    often = {p for p in listed if listed.count(p) > 2}
    assert often == set(), sorted(often)
