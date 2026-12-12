"""What the review of the reuse of answers found (#51). The rules R1 to R4 are in test_proof_reuse.py.

R5  A "proved" that rests on an undefined value (`undefined_seen`) is not kept: the record of it is an
    "error" (ADR-0005 D1), and the report of undefined values that it comes from may have run out of
    time. The next run asks again, as for any "error" (R3). The review found such an answer kept.
R6  The header line that the sign-off writes into each changed file names the scripts given to
    `finish` or `check`. The CLI gives them to `finish`, and a script calls `check()` without them, so
    the files differed by that line only and nothing was reused in the main case of #51. The line is a
    comment that hdl-vet writes itself, one line long (a script name with a line break is refused), so
    the key of a comparison leaves its text out and keeps its place. Any other byte still counts (R2).
R8  The header is left out of the key only when it is printable ASCII. The second review found that a
    script name with a NUL passes as one line, the engine answers "error" for it ("embedded NUL in
    source text"), and the key had reused the "proved" of the check without it.
R7  The key is taken from the text that the session holds, not by reading the written tree back: on
    this machine the first read of the freshly written files cost about 0.1 s per MB.
"""

from __future__ import annotations

import pytest

from hdl_vet import equiv
from override_design import Design, needs_yosys, records

pytestmark = [pytest.mark.equiv]

SAME = (b"assign rst_no = q[STAGES-1];", b"assign rst_no = (q[STAGES-1]);")
FLIP = (b"assign rst_no = (q[STAGES-1]);", b"assign rst_no = ~q[STAGES-1];")
PROVED = [("rst_sync", "proved"), ("rst_sync", "proved")]
SCRIPT = [("fix.py", "ab" * 32)]


@pytest.fixture
def runs(monkeypatch):
    asked: list[str] = []
    real = equiv.check

    def counting(gold, gate, module, **options):
        asked.append(module)
        return real(gold, gate, module, **options)

    monkeypatch.setattr(equiv, "check", counting)
    return asked


@needs_yosys
def test_a_proved_that_rests_on_an_undefined_value_is_asked_again(tmp_path, monkeypatch, runs):
    """R5."""
    real = equiv.check
    failing = [True]

    def unsure(gold, gate, module, **options):
        if failing[0]:
            runs.append(module)
            detail = "could not tell whether the gold has undefined values: the report timed out"
            return equiv.Result("proved", module, detail, 0.0, undefined_seen=True)
        return real(gold, gate, module, **options)

    monkeypatch.setattr(equiv, "check", unsure)
    design = Design(tmp_path / "d")
    vet = design.vet()
    design.replace(vet, "rst_sync", *SAME)
    first = vet.check()
    assert [r.status for r in first.equivalence] == ["error", "error"], first.report()
    asked = len(runs)
    failing[0] = False
    result = vet.finish()
    assert len(runs) > asked, runs
    assert records(result) == PROVED, result.report()


@needs_yosys
def test_the_scripts_named_in_the_header_line_do_not_stop_the_reuse(tmp_path, runs):
    """R6: a script's `check()` without scripts, then the `finish(scripts)` of the CLI."""
    design = Design(tmp_path / "d")
    vet = design.vet()
    design.replace(vet, "rst_sync", *SAME)
    first = vet.check()
    asked = len(runs)
    result = vet.finish(SCRIPT)
    assert b"fix.py" in result.files[design.path("rst_sync")]  # the header of finish names the script
    assert len(runs) == asked, f"the engine ran again: {runs}"
    assert result.equivalence == first.equivalence
    assert records(result) == PROVED, result.report()


@needs_yosys
def test_an_edit_still_counts_when_the_header_line_differs(tmp_path, runs):
    """R6 with R2: leaving the header out of the key does not hide an edit of the module."""
    design = Design(tmp_path / "d")
    vet = design.vet()
    design.replace(vet, "rst_sync", *SAME)
    assert records(vet.check()) == PROVED
    asked = len(runs)
    design.replace(vet, "rst_sync", *FLIP)
    result = vet.finish(SCRIPT)
    assert len(runs) > asked, runs
    assert records(result) == [("rst_sync", "refuted"), ("rst_sync", "refuted")], result.report()


def test_the_key_does_not_read_the_written_tree_back(tmp_path, monkeypatch):
    """R7: the key reads no file of the temporary trees.

    The engine is replaced here: `equiv.check` reads the trees itself (the names of the parameters are checked
    with slang in this process), which is not the key. The first form of this test counted those reads too.
    """
    from pathlib import Path

    monkeypatch.setattr(equiv, "check", lambda gold, gate, module, **_: equiv.Result("proved", module, "", 0.0))
    read: list[str] = []
    real_read = Path.read_bytes

    def watched(self):
        if "hdl_vet_proof_" in str(self):
            read.append(str(self))
        return real_read(self)

    monkeypatch.setattr(Path, "read_bytes", watched)
    design = Design(tmp_path / "d")
    vet = design.vet()
    design.replace(vet, "rst_sync", *SAME)
    assert records(vet.finish()) == PROVED
    assert read == [], read


@needs_yosys
def test_a_header_with_a_control_character_is_part_of_the_key(tmp_path, runs):
    """R8: a NUL in a script name changes what the engine reads, so the comparison runs again."""
    design = Design(tmp_path / "d")
    vet = design.vet()
    design.replace(vet, "rst_sync", *SAME)
    assert records(vet.check()) == PROVED
    asked = len(runs)
    result = vet.finish([("a\x00b.py", "ab" * 32)])
    assert len(runs) > asked, f"the answer of the check was reused: {runs}"
    assert not result.ok
