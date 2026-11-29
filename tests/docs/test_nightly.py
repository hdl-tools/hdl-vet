"""The nightly workflow (issue #44).

`.github/workflows/nightly.yml` runs once a night and on request. It has two jobs.

W1  It runs on a schedule (one `cron` line) and on `workflow_dispatch`. It does not run on a push
    or a pull request.
W2  It may read the repository and nothing more: `permissions` is `contents: read`. It opens no
    issue and writes nothing back (owner decision of 2026-11-29).
W3  The job `fuzz` runs `tests/ops/test_fuzz.py` with many seeds: `HDL_VET_FUZZ_RUNS` is set to
    at least 200, and `HDL_VET_FUZZ_SEED` comes from `github.run_number`, so each night tries
    other seeds and a failed night can be repeated from its number. `HDL_VET_FUZZ_OUT` names a
    folder, and that folder is uploaded as an artifact when the job fails.
W4  The job `bigproof` runs the tests with the marker `bigproof` on Linux, Windows and macOS.
    In `ci.yml` they run on Linux only.
W5  Both jobs build the corpus from the hdl-bag commit that `ci.yml` names, with the corpus and
    Yosys required, and with the same version of `uv`.
W6  Only the actions that `ci.yml` uses, at the same versions, and `actions/upload-artifact`.
"""

from __future__ import annotations

import re

from repo import REPO

WORKFLOWS = REPO / ".github" / "workflows"


def text_of(name: str) -> str:
    return (WORKFLOWS / name).read_text(encoding="utf-8")


def value(text: str, key: str) -> str:
    found = re.findall(rf"^\s*{key}:\s*\"?([^\"\s#]+)", text, re.MULTILINE)
    assert len(found) == 1, (key, found)
    return found[0]


def test_it_runs_at_night_and_on_request_only():
    """W1."""
    text = text_of("nightly.yml")
    head = text[: text.index("\njobs:")]
    assert len(re.findall(r"^\s*-\s*cron:\s*[\"'][^\"']+[\"']", head, re.MULTILINE)) == 1
    assert "workflow_dispatch" in head
    for other in ("pull_request", "push:", "workflow_call"):
        assert other not in head, other


def test_it_can_only_read():
    """W2."""
    text = text_of("nightly.yml")
    assert re.search(r"^permissions:\n  contents: read\n(?!  )", text, re.MULTILINE)
    assert "write" not in text
    assert "issues" not in text


def test_the_fuzz_job():
    """W3."""
    text = text_of("nightly.yml")
    job = text[text.index("\n  fuzz:") :]
    job = job[: job.index("\n  bigproof:")] if "\n  bigproof:" in job else job
    assert int(value(job, "HDL_VET_FUZZ_RUNS")) >= 200
    assert re.search(r"HDL_VET_FUZZ_SEED:\s*\$\{\{\s*github\.run_number\s*\}\}", job)
    assert "HDL_VET_FUZZ_OUT" in job
    assert "tests/ops/test_fuzz.py" in job
    upload = job[job.index("actions/upload-artifact") - 80 :]
    assert "if: failure()" in upload


def test_the_large_proofs_run_on_three_systems():
    """W4."""
    text = text_of("nightly.yml")
    job = text[text.index("\n  bigproof:") :]
    for system in ("ubuntu-24.04", "windows-2022", "macos-15"):
        assert system in job, system
    assert re.search(r"pytest -q -m \"?bigproof\"?", job)


def test_it_uses_the_corpus_and_the_tools_of_ci():
    """W5, W6."""
    nightly, ci = text_of("nightly.yml"), text_of("ci.yml")
    assert value(nightly, "HDL_BAG_REF") == value(ci, "HDL_BAG_REF")
    assert value(nightly, "UV_VERSION") == value(ci, "UV_VERSION")
    assert nightly.count('HDL_VET_REQUIRE_CORPUS: "1"') == 2
    assert nightly.count('HDL_VET_REQUIRE_EQUIV: "1"') == 2
    known = dict(re.findall(r"uses:\s*([^@\s]+)@(\S+)", ci))
    for action, version in re.findall(r"uses:\s*([^@\s]+)@(\S+)", nightly):
        if action == "actions/upload-artifact":
            continue
        assert known.get(action) == version, (action, version)
