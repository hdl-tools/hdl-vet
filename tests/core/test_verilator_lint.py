"""A Verilator lint diff as an opt-in check of the sign-off (phase 8, #46).

The owner decided on 2026-12-25: the first adapter is a Verilator lint diff, opted in per script with
`vet.check_with("verilator")`. A new warning is a note in the report, not a failure of the sign-off. CI installs
Verilator on the Ubuntu jobs only; there `HDL_VET_REQUIRE_VERILATOR=1` makes a missing Verilator a failure.

VL1 Verilator runs only when the script asked for it with `vet.check_with("verilator")`. Nothing runs because a tool
    is found.
VL2 With it, `finish` and `check` lint the input design and the design that the sign-off judged, and each warning
    that the second has and the first has not is a note of the result. `result.ok` is the same as without it. A
    warning counts by its code, its file and its message; its line does not count, so a warning of the input that
    an edit above it moves to another line is not new. A warning that occurs more often than in the input is new
    as often as it occurs more. The trees that Verilator reads are removed when the lint ends.
VL3 A note of a new warning reads `verilator: new warning <CODE> at <file>:<line>: <message>`, with the file
    relative to the folder of the file list, `/` as its separator, and the line in the output tree that
    `write_tree` writes (it has a header line that the edited text has not).
VL4 The program is `HDL_VET_VERILATOR` when it is set, else `verilator` on the PATH. It runs with `--lint-only`,
    `-Wall`, `-Wno-fatal`, `--top-module <top>` and `-F <file list>`.
VL5 Verilator missing, a run that ends with an exit status other than 0, or an `%Error` of the input design: the
    one note `verilator: not run: <reason>`, and `result.ok` is unchanged. An `%Error` of the judged design only is
    a note `verilator: new error at <file>:<line>: <message>`.
VL6 `check_with` of another name is refused with a `VetError` that starts with `check_with: ` and names the known
    adapters. It is refused inside a `group`, inside a scope and after `finish`, as other operations are. Asking
    twice is the same as once.
VL7 A saved session keeps the request: `Vet.restore` gives a Vet whose `finish` runs Verilator.
VL8 With the real Verilator: an added input port that nothing reads gives one note, and it names the port; a design
    that the script did not change gives no note.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

import pytest

from hdl_vet.ops import Vet
from hdl_vet.ops.common import VetError
from hdl_vet.output import write_tree
from override_design import Design

TOP = "module top (input logic a_i, output logic y_o);\n  logic spare_old;\n  assign y_o = a_i;\nendmodule\n"

STUB = r"""
import json, os, re, sys
from pathlib import Path

args = sys.argv[1:]
log = os.environ.get("STUB_LOG")
if log:
    with open(log, "a", encoding="utf-8") as f:
        f.write(json.dumps({"args": args, "cwd": os.getcwd()}) + "\n")
flist = Path(args[args.index("-F") + 1])
error = os.environ.get("STUB_ERROR")
for line in flist.read_text(encoding="utf-8").split():
    src = flist.parent / line
    for n, text in enumerate(src.read_text(encoding="utf-8").splitlines(), 1):
        for name in re.findall(r"\b(spare\w*)", text):
            if re.search(r"\b(input|output|logic)\b", text):
                print(f"%Warning-UNUSEDSIGNAL: {src}:{n}:3: Signal is not used: '{name}'")
                print(f"   {n} | {text}")
        if error and error in text:
            print(f"%Error: {src}:{n}:1: stub error")
sys.exit(int(os.environ.get("STUB_EXIT", "0")))
"""


@pytest.fixture
def stub(tmp_path, monkeypatch):
    """A stand-in for Verilator: one UNUSEDSIGNAL warning per declaration that names `spare...`."""
    folder = tmp_path / "stub"
    folder.mkdir()
    (folder / "stub.py").write_text(STUB, encoding="utf-8")
    if os.name == "nt":
        prog = folder / "verilator.cmd"
        prog.write_text(f'@"{sys.executable}" "{folder / "stub.py"}" %*\r\n', encoding="utf-8")
    else:
        prog = folder / "verilator"
        prog.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{folder / "stub.py"}" "$@"\n', encoding="utf-8")
        prog.chmod(0o755)
    log = tmp_path / "stub.log"
    monkeypatch.setenv("HDL_VET_VERILATOR", str(prog))
    monkeypatch.setenv("STUB_LOG", str(log))
    return log


def runs(log: Path) -> list[dict]:
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.is_file() else []


def lint_notes(result) -> list[str]:
    return [n for n in result.notes if n.startswith("verilator: ")]


def design(tmp_path, top=TOP):
    return Design(tmp_path / "d", {"top": top})


def test_nothing_runs_without_the_request(tmp_path, stub):
    """VL1."""
    v = design(tmp_path).vet()
    v.module("top").add_port("spare_i", "input")
    result = v.finish()
    assert result.ok
    assert runs(stub) == []
    assert lint_notes(result) == []


def test_a_new_warning_is_a_note(tmp_path, stub):
    """VL2, VL3."""
    v = design(tmp_path).vet()
    v.check_with("verilator")
    v.module("top").add_port("spare_i", "input")
    result = v.finish()
    assert result.ok
    notes = lint_notes(result)
    assert len(notes) == 1, notes
    assert notes[0].startswith("verilator: new warning UNUSEDSIGNAL at rtl/top.sv:")
    assert notes[0].endswith(": Signal is not used: 'spare_i'")
    assert len(runs(stub)) == 2


def test_the_note_has_the_line_of_the_judged_design(tmp_path, stub):
    """VL3."""
    v = design(tmp_path).vet()
    v.check_with("verilator")
    v.module("top").add_port("spare_i", "input")
    result = v.finish()
    (note,) = lint_notes(result)
    line = int(note.split("rtl/top.sv:")[1].split(":")[0])
    out = write_tree(v.session, result, tmp_path / "out")
    assert "spare_i" in (out / "rtl" / "top.sv").read_text(encoding="utf-8").splitlines()[line - 1]


def test_no_temporary_tree_is_left(tmp_path, stub):
    """VL2: the trees that Verilator read are removed when the lint ends."""
    v = design(tmp_path).vet()
    v.check_with("verilator")
    v.finish()
    for r in runs(stub):
        assert not Path(r["args"][r["args"].index("-F") + 1]).exists()


def test_a_moved_old_warning_is_not_new(tmp_path, stub):
    """VL2: the port added above `spare_old` moves its line."""
    v = design(tmp_path).vet()
    v.check_with("verilator")
    v.module("top").add_port("b_i", "input")
    assert lint_notes(v.finish()) == []


def test_a_warning_that_occurs_more_often_is_new_once_more(tmp_path, stub):
    """VL2: `spare_old` gives one warning in the input; the edit adds a second line that names it."""
    top = TOP.replace("  logic spare_old;\n", "  logic spare_old;\n  logic other;\n")
    d = design(tmp_path, top)
    v = d.vet()
    v.check_with("verilator")
    d.replace(v, "top", b"  logic other;\n", b"  logic other; // logic spare_old\n")
    notes = lint_notes(v.finish())
    assert len(notes) == 1, notes
    assert "'spare_old'" in notes[0]


def test_the_program_and_its_flags(tmp_path, stub):
    """VL4."""
    v = design(tmp_path).vet()
    v.check_with("verilator")
    v.finish()
    for r in runs(stub):
        args = r["args"]
        for flag in ("--lint-only", "-Wall", "-Wno-fatal"):
            assert flag in args
        assert args[args.index("--top-module") + 1] == "top"
        assert Path(args[args.index("-F") + 1]).name == "design.f"


def test_the_sign_off_is_the_same_with_and_without_it(tmp_path, stub):
    """VL2: a failing sign-off stays failing."""
    d = design(tmp_path)
    v = d.vet()
    v.check_with("verilator")
    d.replace(v, "top", b"assign y_o = a_i;", b"assign y_o = ~a_i;")
    assert not v.check().ok


def test_a_missing_verilator_is_a_note(tmp_path, monkeypatch):
    """VL5."""
    monkeypatch.setenv("HDL_VET_VERILATOR", str(tmp_path / "no-such-program"))
    v = design(tmp_path).vet()
    v.check_with("verilator")
    result = v.finish()
    assert result.ok
    (note,) = lint_notes(result)
    assert note.startswith("verilator: not run: ")


def test_a_failed_run_is_a_note(tmp_path, stub, monkeypatch):
    """VL5."""
    monkeypatch.setenv("STUB_EXIT", "3")
    v = design(tmp_path).vet()
    v.check_with("verilator")
    result = v.finish()
    assert result.ok
    (note,) = lint_notes(result)
    assert note.startswith("verilator: not run: ")


def test_an_error_of_the_input_is_a_note(tmp_path, stub, monkeypatch):
    """VL5: the stub gives an `%Error` on the line with `y_o = a_i`."""
    monkeypatch.setenv("STUB_ERROR", "y_o = a_i")
    v = design(tmp_path).vet()
    v.check_with("verilator")
    (note,) = lint_notes(v.finish())
    assert note.startswith("verilator: not run: ")


def test_a_new_error_is_a_note(tmp_path, stub, monkeypatch):
    """VL5: only the judged design has the line the stub reports an `%Error` on."""
    monkeypatch.setenv("STUB_ERROR", "b_i")
    v = design(tmp_path).vet()
    v.check_with("verilator")
    v.module("top").add_port("b_i", "input")
    result = v.finish()
    assert result.ok
    (note,) = lint_notes(result)
    assert note.startswith("verilator: new error at rtl/top.sv:")


def test_another_name_is_refused(tmp_path):
    """VL6."""
    v = design(tmp_path).vet()
    with pytest.raises(VetError, match=r"^check_with: .*verilator"):
        v.check_with("spyglass")


def test_refused_inside_a_group_and_after_finish(tmp_path):
    """VL6."""
    v = design(tmp_path).vet()
    with pytest.raises(VetError, match=r"^check_with: "), v.group():
        v.check_with("verilator")
    v.finish()
    with pytest.raises(VetError, match=r"^check_with: "):
        v.check_with("verilator")


def test_twice_is_once(tmp_path, stub):
    """VL6."""
    v = design(tmp_path).vet()
    v.check_with("verilator")
    v.check_with("verilator")
    v.finish()
    assert len(runs(stub)) == 2


def test_a_saved_session_keeps_the_request(tmp_path, stub):
    """VL7."""
    v = design(tmp_path).vet()
    v.check_with("verilator")
    v.module("top").add_port("spare_i", "input")
    v.save(tmp_path / "s.hvs")
    restored = Vet.restore(tmp_path / "s.hvs")
    assert len(lint_notes(restored.finish())) == 1


REAL = shutil.which("verilator")
needs_verilator = pytest.mark.skipif(
    REAL is None and os.environ.get("HDL_VET_REQUIRE_VERILATOR") != "1", reason="Verilator not installed"
)


@needs_verilator
def test_the_real_verilator_finds_the_new_port(tmp_path, monkeypatch):
    """VL8."""
    monkeypatch.delenv("HDL_VET_VERILATOR", raising=False)
    v = design(tmp_path, TOP.replace("  logic spare_old;\n", "")).vet()
    v.check_with("verilator")
    v.module("top").add_port("spare_i", "input")
    notes = lint_notes(v.finish())
    assert len(notes) == 1, notes
    assert "spare_i" in notes[0] and notes[0].startswith("verilator: new warning ")


@needs_verilator
def test_the_real_verilator_on_an_unchanged_design(tmp_path, monkeypatch):
    """VL8."""
    monkeypatch.delenv("HDL_VET_VERILATOR", raising=False)
    v = design(tmp_path).vet()
    v.check_with("verilator")
    assert lint_notes(v.finish()) == []
