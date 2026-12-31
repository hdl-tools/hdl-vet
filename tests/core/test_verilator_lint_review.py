"""Rules for the Verilator lint diff from its review (phase 8, #46).

VL9 No path of the design reaches the command line. Verilator gets one fixed file list per tree, `-F` of a file
    with a fixed name in a folder that hdl-vet made; the paths of the design are only inside that file. Found in the
    review: a folder of the input tree named `a&md,x&b` ran a command through a `.cmd` program on Windows.
VL10 A run that lasts longer than `HDL_VET_VERILATOR_TIMEOUT` seconds (default 600) is ended with every process it
    started, and gives the note `verilator: not run: ... timed out ...`. Found in the review: a program behind a
    wrapper kept the run alive past the timeout.
VL11 A folder of the lint that cannot be removed gives the note `verilator: could not remove <folder>`.
VL12 A note does not name a folder of the lint, which is gone when the note is read; it names the tree as
    `<input>` or `<judged>`. A relative `HDL_VET_VERILATOR` is read from the folder the script runs in.
VL13 `Vet.restore` refuses an archive whose lint request names anything other than `verilator`, as a damaged
    archive.
VL14 No word of the design becomes an option of Verilator: a file list with a path that has a space or a character
    that Verilator's file list reader treats specially (`/*`, `//`, a quote, `\\`, `$`), or a top that is not a plain
    identifier, gives `verilator: not run: ...`. Every process the lint started is ended when the lint ends. A
    `verilator` that `PATH` finds only through a
    relative folder (on Windows, the current folder) is not run.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import time
import zipfile

import pytest

from hdl_vet.ops import Vet
from hdl_vet.session import Session, SessionError
from override_design import Design

TOP = "module top (input logic a_i, output logic y_o);\n  assign y_o = a_i;\nendmodule\n"


def program(folder, body: str):
    """A program that runs the Python `body`, as a `.cmd` on Windows and a shell script elsewhere."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "prog.py").write_text(body, encoding="utf-8")
    if os.name == "nt":
        prog = folder / "verilator.cmd"
        prog.write_text(f'@"{sys.executable}" "{folder / "prog.py"}" %*\r\n', encoding="utf-8")
    else:
        prog = folder / "verilator"
        prog.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{folder / "prog.py"}" "$@"\n', encoding="utf-8")
        prog.chmod(0o755)
    return prog


LOG_ARGS = """
import json, os, sys
with open(os.environ["STUB_LOG"], "a", encoding="utf-8") as f:
    f.write(json.dumps(sys.argv[1:]) + "\\n")
"""


def lint_notes(result) -> list[str]:
    return [n for n in result.notes if n.startswith("verilator: ")]


def test_no_path_of_the_design_is_on_the_command_line(tmp_path, monkeypatch):
    """VL9: the file list is in a folder `a&md,pwned&b` of the tree (no space, so nothing quotes it)."""
    log = tmp_path / "log.jsonl"
    monkeypatch.setenv("HDL_VET_VERILATOR", str(program(tmp_path / "p", LOG_ARGS)))
    monkeypatch.setenv("STUB_LOG", str(log))
    root = tmp_path / "d"
    (root / "rtl").mkdir(parents=True)
    (root / "rtl" / "top.sv").write_text(TOP, encoding="utf-8")
    sub = root / "a&md,pwned&b"
    sub.mkdir()
    (sub / "design.f").write_text("../rtl/top.sv\n", encoding="utf-8")
    v = Vet(Session(sub / "design.f", top="top"))
    v.check_with("verilator")
    v.finish()
    calls = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert len(calls) == 2
    for args in calls:
        assert all("pwned" not in a and "&" not in a for a in args), args
        assert args[args.index("-F") + 1].endswith(".f"), args  # `cmd` cuts an argument at `&`


HANG = """
import subprocess, sys, time
subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
time.sleep(60)
"""


def test_a_run_past_the_timeout_is_ended(tmp_path, monkeypatch):
    """VL10."""
    monkeypatch.setenv("HDL_VET_VERILATOR", str(program(tmp_path / "p", HANG)))
    monkeypatch.setenv("HDL_VET_VERILATOR_TIMEOUT", "2")
    v = Design(tmp_path / "d", {"top": TOP}).vet()
    v.check_with("verilator")
    start = time.monotonic()
    result = v.finish()
    assert time.monotonic() - start < 30
    assert result.ok
    (note,) = lint_notes(result)
    assert note.startswith("verilator: not run: ") and "timed out" in note


HOLD = """
import os, subprocess, sys, tempfile, time
args = sys.argv[1:]
flist = args[args.index("-F") + 1]
mark = tempfile.mktemp()
code = "import sys, time; f = open(sys.argv[1]); open(sys.argv[2], 'w').close(); time.sleep(8)"
flags = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
subprocess.Popen([sys.executable, "-c", code, flist, mark], creationflags=flags, close_fds=True)
# Exit only once the child holds the file, or the folder can be removed before it opens it.
for _ in range(400):
    if os.path.exists(mark):
        break
    time.sleep(0.05)
"""


@pytest.mark.skipif(os.name != "nt", reason="an open file blocks its removal only on Windows")
def test_a_folder_that_cannot_be_removed_is_a_note(tmp_path, monkeypatch):
    """VL11."""
    monkeypatch.setenv("HDL_VET_VERILATOR", str(program(tmp_path / "p", HOLD)))
    v = Design(tmp_path / "d", {"top": TOP}).vet()
    v.check_with("verilator")
    notes = lint_notes(v.finish())
    left = [n.removeprefix("verilator: could not remove ") for n in notes if "could not remove" in n]
    assert left, notes
    time.sleep(9)
    for folder in left:
        shutil.rmtree(folder, ignore_errors=True)


ERROR = """
import sys
args = sys.argv[1:]
print(f"%Error: {args[args.index('-F') + 1]}:1:1: Cannot find file containing module: 'x'")
sys.exit(1)
"""


def test_a_note_names_no_folder_of_the_lint(tmp_path, monkeypatch):
    """VL12."""
    monkeypatch.setenv("HDL_VET_VERILATOR", str(program(tmp_path / "p", ERROR)))
    v = Design(tmp_path / "d", {"top": TOP}).vet()
    v.check_with("verilator")
    (note,) = lint_notes(v.finish())
    assert note.startswith("verilator: not run: ")
    assert "<input>" in note
    assert "hdl-vet-lint" not in note and str(tmp_path) not in note


def test_a_relative_program_is_read_from_the_working_folder(tmp_path, monkeypatch):
    """VL12."""
    log = tmp_path / "log.jsonl"
    prog = program(tmp_path / "p", LOG_ARGS)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HDL_VET_VERILATOR", str(prog.relative_to(tmp_path)))
    monkeypatch.setenv("STUB_LOG", str(log))
    v = Design(tmp_path / "d", {"top": TOP}).vet()
    v.check_with("verilator")
    v.finish()
    assert len(log.read_text(encoding="utf-8").splitlines()) == 2


def test_a_lint_request_of_another_name_is_refused_on_restore(tmp_path):
    """VL13."""
    v = Design(tmp_path / "d", {"top": TOP}).vet()
    v.check_with("verilator")
    v.save(tmp_path / "s.hvs")
    bad = tmp_path / "bad.hvs"
    with zipfile.ZipFile(tmp_path / "s.hvs") as src, zipfile.ZipFile(bad, "w") as dst:
        for item in src.infolist():
            data = src.read(item)
            data = data.replace(b'"lint":["verilator"]', b'"lint":["bogus"]')
            dst.writestr(item, data)
    with pytest.raises(SessionError, match="bad.hvs"):
        Vet.restore(bad)


def test_a_path_with_a_space_is_not_run(tmp_path, monkeypatch):
    """VL14."""
    log = tmp_path / "log.jsonl"
    monkeypatch.setenv("HDL_VET_VERILATOR", str(program(tmp_path / "p", LOG_ARGS)))
    monkeypatch.setenv("STUB_LOG", str(log))
    root = tmp_path / "d"
    (root / "rtl").mkdir(parents=True)
    (root / "rtl" / "a --pipe-filter x.sv").write_text(TOP, encoding="utf-8")
    (root / "design.f").write_text("rtl/a --pipe-filter x.sv\n", encoding="utf-8")
    v = Vet(Session(root / "design.f", top="top"))
    v.check_with("verilator")
    (note,) = lint_notes(v.finish())
    assert note.startswith("verilator: not run: ")
    assert not log.exists()


def test_a_program_found_through_a_relative_path_folder_is_not_run(tmp_path, monkeypatch):
    """VL14: `PATH` holds `.`, and the working folder has a `verilator` program."""
    log = tmp_path / "log.jsonl"
    prog = program(tmp_path / "here", LOG_ARGS)
    monkeypatch.chdir(prog.parent)
    monkeypatch.delenv("HDL_VET_VERILATOR", raising=False)
    monkeypatch.setenv("PATH", "." + os.pathsep + os.environ.get("PATH", ""))
    monkeypatch.setenv("STUB_LOG", str(log))
    v = Design(tmp_path / "d", {"top": TOP}).vet()
    v.check_with("verilator")
    v.finish()
    assert not log.exists()


def test_a_path_with_a_quote_is_not_run(tmp_path, monkeypatch):
    """VL14: Verilator's reader takes a quote as the start of a string."""
    log = tmp_path / "log.jsonl"
    monkeypatch.setenv("HDL_VET_VERILATOR", str(program(tmp_path / "p", LOG_ARGS)))
    monkeypatch.setenv("STUB_LOG", str(log))
    d = Design(tmp_path / "d", {"top": TOP})
    (d.root / "rtl" / "top.sv").rename(d.root / "rtl" / "it'top.sv")
    d.filelist.write_text("rtl/it'top.sv\n", encoding="utf-8")
    v = Vet(Session(d.filelist, top="top"))
    v.check_with("verilator")
    (note,) = lint_notes(v.finish())
    assert note.startswith("verilator: not run: ")
    assert not log.exists()
