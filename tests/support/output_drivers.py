"""Designs and helpers of the tests of an output net driven from outside (tests/ops/test_output_drivers*.py)."""

from __future__ import annotations

from override_design import Design

M = (
    "module m (input logic v, input logic en, output wire b, output logic c);\n"
    "  assign (strong0, weak1) b = v;\n  assign c = b & en;\nendmodule\n"
)
TOP = (
    "module top (input logic v, input logic en, input logic y, output logic c, output wire bo);\n"
    "  assign (strong0, weak1) bo = y;\n  m u0 (.v(v), .en(en), .b(bo), .c(c));\nendmodule\n"
)
OLD, CHANGED, SAME = b"assign c = b & en;", b"assign c = v & en;", b"assign c = en & b;"


def records(tmp_path, files, *edits):
    design = Design(tmp_path / "d", files)
    vet = design.vet()
    for name, old, new in edits:
        design.replace(vet, name, old, new)
    result = vet.finish()
    return [r for r in result.equivalence if r.module == "m"], result


def refused(tmp_path, files, *edits, instance="u0"):
    got, result = records(tmp_path, files, *edits)
    assert got and all(r.status == "error" for r in got), result.report()
    detail = got[0].detail
    assert detail.startswith("m: ") and "port b" in detail and instance in detail, result.report()
