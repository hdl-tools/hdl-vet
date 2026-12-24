"""Designs and helpers for the tests of a checker that instantiates a module (#61)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

LEAF = (
    "module leaf (input logic a, output logic b);\n  assign b = a;\nendmodule\nmodule mon (input logic a);\nendmodule\n"
)
BAD = "checker chk (logic v);\n  leaf u_leaf (.a(v), .b());\nendchecker\n"
TOP = "module top (input logic x);\n  chk c0 (x);\nendmodule\n"
BIND = "bind top mon u_mon (.a(x));\n"


def run(code: str) -> subprocess.CompletedProcess[str]:
    """Run `code` in a child, so that a crash of slang fails the test and does not end the run."""
    return subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=300, check=False)


def load_in_child(tmp_path: Path, text: str) -> subprocess.CompletedProcess[str]:
    (tmp_path / "d.sv").write_text(text, encoding="utf-8")
    (tmp_path / "d.f").write_text("d.sv\n", encoding="utf-8")
    code = (
        "from hdl_vet.slang_adapter import AdapterError, load\n"
        f"try:\n    load({str(tmp_path / 'd.f')!r}, top='top').diagnostics()\n"
        "except AdapterError as e:\n    print('REFUSED', e)\nelse:\n    print('LOADED')\n"
    )
    return run(code)


def refused(result: subprocess.CompletedProcess[str], *words: str) -> None:
    assert result.returncode == 0, (result.returncode, result.stderr[-2000:])
    out = result.stdout.strip()
    assert out.startswith("REFUSED"), out
    for w in words:
        assert w in out, out
