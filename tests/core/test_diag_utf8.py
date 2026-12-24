"""A diagnostic that prints text which is not valid UTF-8 does not stop the load (#245).

Found on 2026-12-25 in the review of #234. A string parameter set to `"\\xff"` and printed by `$info` made
`Design.diagnostics()` raise `UnicodeDecodeError`, because pyslang decodes the message as UTF-8. The session reads the
diagnostics of the input design when it starts, so the session could not start.

DU1 `Design.diagnostics()` returns every diagnostic of such a design and raises nothing. A message that cannot be
    decoded is replaced by a text that names the code and says that the message is not UTF-8. The same holds for the
    arguments of a diagnostic.
DU2 A session starts on such a design, and a script that changes nothing ends ok.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from hdl_vet.ops import Vet
from hdl_vet.session import Session
from hdl_vet.slang_adapter import load

LEAF = (
    'module leaf #(parameter string S = "") (output logic q);\n  $info("S is %s", S);\n  assign q = 1\'b0;\nendmodule\n'
)


def design(tmp_path: Path, value: str) -> Path:
    (tmp_path / "leaf.sv").write_text(LEAF)
    (tmp_path / "top.sv").write_text(f"module top (output logic q);\n  leaf #(.S({value})) u0 (.q(q));\nendmodule\n")
    (tmp_path / "files.f").write_text("leaf.sv\ntop.sv\n")
    return tmp_path / "files.f"


@pytest.mark.parametrize("value", ['"\\xff"', '"\\xc3"', '"a\\xffb"'])
def test_the_diagnostics_of_such_a_design_are_read(tmp_path, value):
    """DU1."""
    diags = load(design(tmp_path, value), "top").diagnostics()
    texts = [d.message for d in diags]
    assert all(isinstance(t, str) for t in texts), texts
    assert any("UTF-8" in t for t in texts), texts


def test_a_plain_string_keeps_its_message(tmp_path):
    """DU1: a message that can be decoded is unchanged."""
    diags = load(design(tmp_path, '"ok"'), "top").diagnostics()
    assert any("S is ok" in d.message for d in diags), [d.message for d in diags]


def test_a_session_starts_on_such_a_design(tmp_path):
    """DU2."""
    v = Vet(Session(design(tmp_path, '"\\xff"'), top="top"))
    r = v.finish()
    assert r.ok, r.report()
