"""Random sequences of operations, and what must hold after each (issue #44).

The tests of the operations are written by hand, one situation each. A sequence that nobody
thought of is tried by nobody. A generator with a seed applies random sequences of the structural
operations to a design and checks what must hold for every sequence. CI runs a few seeds on every
push, and a nightly workflow runs many (tests/docs/test_nightly.py).

OWNER DECISIONS (2026-11-29)

- One night: random sequences of the structural operations on two corpus designs, with three
  invariants. No proofs in the fuzzing.
- A failure is a failed run whose log and uploaded file hold the seed and the script that
  reproduces it. Nothing is written into the repository, and no issue is opened.

THE HELPER

`tests/support/fuzz.py` has one entry: `fuzz.check(filelist, top, seed, work, steps=12,
tamper=None)`. It copies the folder of the file list into `work`, builds a sequence from the
seed, applies it, and checks the invariants. It returns the lines of the script that it applied,
as Python source (`vet.module("timer").add_wire("fz_w3", 4)`). When an invariant does not hold it
raises `fuzz.Failure`, which is an `AssertionError`.

RULES

N1  The same seed on the same design gives the same script, line for line. Nothing but the seed
    and the design decides it: no clock, no hash order, no file order of the machine.
N2  The sequences are worth running. Over the seeds 0 to 19 on the example design of the manual,
    the scripts use at least 6 different operations, among them at least one that removes
    something and `Vet.punch_port`, and at least 60 calls are applied in all. A call that the
    tool refuses with `VetError` is no failure: it is left out of the script, and the sequence
    goes on. Any other exception of a call is a failure.
N3  Only structural operations are generated: no call needs a proof or a waiver, and Yosys is
    never started. Names that the generator makes start with `fz_`.
N4  Invariant "never ok for a broken design". When the sign-off of the sequence says ok, the
    tree that it writes is loaded again from its file list, as a fresh design: it must load with
    no error of the compiler. The tool refuses a tree that carries its own header line as an
    input, so the header line is taken out of each file of the copy that is loaded.
N5  Invariant "a second run changes nothing". The script is applied again to that copy of the
    written tree. The sign-off must say ok, the files must be the same byte for byte, and every
    record must be "skipped" or "cancelled". The manifest `hdl-vet.json` is left out of every
    comparison of trees: it holds hashes of the run.
N6  Invariant "saved and resumed is the same". The script is applied to a fresh copy in two
    halves: the first half, `Vet.save`, `Vet.restore`, the second half. The written tree must be
    the same, byte for byte, as the tree of the one run, and the sign-off must agree.
N7  A failure says how to repeat it. The message of `fuzz.Failure` has `seed=<n>`, the name of
    the invariant, and the lines of the script. When the environment variable
    `HDL_VET_FUZZ_OUT` names a folder, the failure also writes `fuzz-<seed>.py` there: a script
    with `def apply(vet):` that `vet apply -s` can run.
N8  The checks can fail. `tamper` is a function that gets the folder of the written tree before
    the invariants are checked. A tamper that breaks the text of a file makes N4 fail. A tamper
    that puts an edited file back to its first text makes N5 fail.
N9  How many seeds a run tries: `HDL_VET_FUZZ_RUNS` (default 10 on the example design, 3 on each
    corpus design), starting at `HDL_VET_FUZZ_SEED` (default 0).

STATED LIMITS

- No operation that writes logic is generated, so no proof is checked here. The proofs have
  their own tests.
- A sequence is at most `steps` calls on one design. Scopes, groups and raw splices are not
  generated.
- The first runs found issue #170 (two `add_wire` in one module were written in another order
  when the session was saved and restored between them). It is fixed, and the generator adds more
  than one wire to a module again.
- A net is driven once in a sequence. A script that drives a net, removes the driver and drives
  it with another expression is refused on its second run, because the net is driven already.
  That is how a second run is meant to behave, so such a sequence is not generated.
- The invariants say nothing about a sequence whose sign-off fails, but that it must fail in the
  same way when it is saved and resumed (N6).
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

import fuzz
from corpus import CorpusDesign, bag_available
from hdl_vet import equiv
from repo import REPO

EXAMPLE = REPO / "docs" / "manual" / "examples" / "design" / "design.f"
SEED = int(os.environ.get("HDL_VET_FUZZ_SEED", "0"))
RUNS = os.environ.get("HDL_VET_FUZZ_RUNS")


def seeds(default: int) -> range:
    return range(SEED, SEED + int(RUNS or default))


@pytest.fixture(autouse=True)
def no_yosys(monkeypatch):
    """N3: a call that starts a proof would be refused, and a refusal is no failure, so it would go unseen."""

    def started(*args: object, **options: object) -> None:
        raise AssertionError("the fuzzing started a proof")

    monkeypatch.setattr(equiv, "check", started)


# --- N1, N2, N3: the generator ----------------------------------------------------------------------


def test_the_same_seed_gives_the_same_script(tmp_path):
    first = fuzz.check(EXAMPLE, "soc_top", 7, tmp_path / "a")
    again = fuzz.check(EXAMPLE, "soc_top", 7, tmp_path / "b")
    assert first == again
    assert first


def test_the_sequences_are_worth_running(tmp_path):
    scripts = [fuzz.check(EXAMPLE, "soc_top", seed, tmp_path / str(seed)) for seed in range(20)]
    assert len({tuple(script) for script in scripts}) >= 15
    calls = [line for script in scripts for line in script]
    assert len(calls) >= 60, len(calls)
    used = {re.findall(r"\.(\w+)\(", line)[-1] for line in calls}
    assert len(used) >= 6, used
    assert "punch_port" in used, used
    assert any(name.startswith("remove_") for name in used), used
    assert not {"splice", "override_net", "insert_cell_on_net", "replace_expr", "insert_text"} & used, used


def test_the_names_that_it_makes_are_marked(tmp_path):
    for seed in range(5):
        for line in fuzz.check(EXAMPLE, "soc_top", seed, tmp_path / str(seed)):
            for name in re.findall(r"\.add_(?:wire|port|param)\(\"([^\"]+)\"", line):
                assert name.startswith("fz_"), line


# --- N4, N5, N6: the invariants ---------------------------------------------------------------------


@pytest.mark.parametrize("seed", seeds(10))
def test_the_invariants_hold_on_the_example_design(tmp_path, seed):
    fuzz.check(EXAMPLE, "soc_top", seed, tmp_path)


@pytest.mark.corpus
@pytest.mark.skipif(not bag_available(), reason="the hdl-bag CLI is not installed")
@pytest.mark.parametrize("style", ["flat", "sv-interface"])
@pytest.mark.parametrize("seed", seeds(3))
def test_the_invariants_hold_on_a_corpus_design(tmp_path, style, seed):
    built = CorpusDesign(f"demo_ss-{style}", style, None).build(REPO / ".corpus")
    fuzz.check(built.filelist, built.top, seed, tmp_path)


# --- N7, N8: a failure, and that the checks can fail ------------------------------------------------


def break_a_file(tree: Path) -> None:
    path = sorted(tree.rglob("soc_top.sv"))[0]
    path.write_bytes(path.read_bytes() + b"\nthis is not SystemVerilog\n")


def put_a_file_back(tree: Path) -> None:
    for path in sorted(tree.rglob("*.sv")):
        first = EXAMPLE.parent / path.relative_to(tree)
        if first.is_file() and first.read_bytes() != path.read_bytes():
            path.write_bytes(first.read_bytes())
            return
    raise AssertionError("the sequence changed no file")


def a_seed_that_edits(tmp_path: Path) -> int:
    return next(seed for seed in range(20) if fuzz.check(EXAMPLE, "soc_top", seed, tmp_path / f"find{seed}"))


@pytest.mark.parametrize(("tamper", "invariant"), [(break_a_file, "N4"), (put_a_file_back, "N5")])
def test_a_tampered_tree_fails_its_invariant(tmp_path, tamper, invariant):
    seed = a_seed_that_edits(tmp_path)
    with pytest.raises(fuzz.Failure) as caught:
        fuzz.check(EXAMPLE, "soc_top", seed, tmp_path / "run", tamper=tamper)
    message = str(caught.value)
    assert f"seed={seed}" in message and invariant in message, message
    assert "vet." in message, message


def test_a_failure_writes_a_script_that_repeats_it(tmp_path, monkeypatch):
    out = tmp_path / "out"
    out.mkdir()
    monkeypatch.setenv("HDL_VET_FUZZ_OUT", str(out))
    seed = a_seed_that_edits(tmp_path)
    with pytest.raises(fuzz.Failure):
        fuzz.check(EXAMPLE, "soc_top", seed, tmp_path / "run", tamper=break_a_file)
    script = out / f"fuzz-{seed}.py"
    text = script.read_text(encoding="utf-8")
    assert text.startswith("def apply(vet):\n"), text
    compile(text, str(script), "exec")
    assert "fz_" in text or "punch_port" in text or "remove_" in text, text


def test_a_run_that_holds_writes_nothing(tmp_path, monkeypatch):
    out = tmp_path / "out"
    out.mkdir()
    monkeypatch.setenv("HDL_VET_FUZZ_OUT", str(out))
    fuzz.check(EXAMPLE, "soc_top", 3, tmp_path / "run")
    assert list(out.iterdir()) == []
