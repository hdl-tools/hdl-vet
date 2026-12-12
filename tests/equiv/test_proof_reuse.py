"""A `finish()` after a `check()` reuses the answers of the comparisons (#51).

A script often calls `vet.check()` and then `vet.finish()`. Each runs every comparison of the sign-off,
so the cost was twice that of one. The owner chose (2026-12-12) that the second run reuses the answers
of the first when nothing that the engine reads has changed. No answer may change because of it.

R1  The Vet keeps the answer of each comparison that it ran. A later `check()` or `finish()` of the same
    Vet takes the kept answer, without running the engine, when the comparison is the same: the same
    module, the same values of the parameters, the same ties, `same` list and `inert` map, and the same
    bytes of every file of both sides in the same layout and order, with the same include folders and
    defines. The records are then equal to those of the first run.
R2  Any change of what the engine reads runs the comparison again. An edit between `check()` and
    `finish()` gives the answer of the edited design, not the kept one.
R3  Only "proved" and "refuted" are kept. An "error" (a time limit, a crash of the engine, a file it
    could not read) is asked again on the next run, because the next run may answer it.
R4  The answers stay with the Vet. Nothing is written to disk and nothing is shared between Vets.
"""

from __future__ import annotations

import pytest

from hdl_vet import equiv
from override_design import Design, needs_yosys, records

pytestmark = [pytest.mark.equiv]

# rst_sync is elaborated with STAGES=2 and STAGES=3: two comparisons
SAME = (b"assign rst_no = q[STAGES-1];", b"assign rst_no = (q[STAGES-1]);")
FLIP = (b"assign rst_no = (q[STAGES-1]);", b"assign rst_no = ~q[STAGES-1];")
PROVED = [("rst_sync", "proved"), ("rst_sync", "proved")]


@pytest.fixture
def runs(monkeypatch):
    """The modules that the engine was asked to compare, in order."""
    asked: list[str] = []
    real = equiv.check

    def counting(gold, gate, module, **options):
        asked.append(module)
        return real(gold, gate, module, **options)

    monkeypatch.setattr(equiv, "check", counting)
    return asked


@needs_yosys
@pytest.mark.parametrize("second", ["check", "finish"])
def test_a_second_run_without_a_change_reuses_the_answers(tmp_path, runs, second):
    """R1."""
    design = Design(tmp_path / "d")
    vet = design.vet()
    design.replace(vet, "rst_sync", *SAME)
    first = vet.check()
    assert records(first) == PROVED, first.report()
    asked = len(runs)
    assert asked >= 2, runs
    again = getattr(vet, second)()
    assert len(runs) == asked, f"the engine ran again: {runs}"
    assert again.equivalence == first.equivalence
    assert again.ok and first.ok, again.report()


@needs_yosys
def test_an_edit_between_check_and_finish_is_compared_again(tmp_path, runs):
    """R2: the kept "proved" is not the answer for the edited text."""
    design = Design(tmp_path / "d")
    vet = design.vet()
    design.replace(vet, "rst_sync", *SAME)
    assert records(vet.check()) == PROVED
    asked = len(runs)
    design.replace(vet, "rst_sync", *FLIP)
    result = vet.finish()
    assert len(runs) > asked, runs
    assert records(result) == [("rst_sync", "refuted"), ("rst_sync", "refuted")], result.report()
    assert not result.ok


@needs_yosys
def test_an_error_is_asked_again(tmp_path, monkeypatch, runs):
    """R3: an "error" of the first run is not kept; the second run answers."""
    real = equiv.check  # the counting one of `runs`
    failing = [True]

    def flaky(gold, gate, module, **options):
        if failing[0]:
            runs.append(module)
            return equiv.Result("error", module, "timed out after 300 s: the Yosys process was stopped", 0.0)
        return real(gold, gate, module, **options)

    monkeypatch.setattr(equiv, "check", flaky)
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
def test_a_new_vet_does_not_take_the_answers_of_another(tmp_path, runs):
    """R4: a second Vet on the same files runs its comparisons itself."""
    design = Design(tmp_path / "d")
    one = design.vet()
    design.replace(one, "rst_sync", *SAME)
    assert records(one.finish()) == PROVED
    asked = len(runs)
    two = design.vet()
    design.replace(two, "rst_sync", *SAME)
    assert records(two.finish()) == PROVED
    assert len(runs) == 2 * asked, runs
