"""The designs and the helpers of tests/ops/test_parent_types.py and tests/ops/test_parent_types_review.py."""

from __future__ import annotations

from override_design import Design

HEAD = "module leaf #(parameter type T = logic) (input logic [3:0] a, output logic q);\n"
LEAF = HEAD + "  T x;\n  assign x = T'(a);\n  assign q = ^x;\nendmodule\n"
OLD = b"assign q = ^x;"
SAME = (OLD, b"assign q = ^x & 1'b1;")
PAIR = "typedef struct packed {logic [1:0] hi; logic lo;} "
PKG = f"package pkg;\n  {PAIR}pair_t;\nendpackage\n"
ENUM = "typedef enum logic [1:0] {K = 2'd1, L = 2'd2} p_t;"


def only(condition: str) -> tuple[bytes, bytes]:
    """An edit that inverts q where `condition` is true."""
    return OLD, f"assign q = ({condition}) ? ~^x : ^x;".encode()


def top(types: str, args: str = ".T(p_t)") -> str:
    return (
        f"module top (input logic [3:0] a, output logic y);\n  {types}\n  leaf #({args}) u (.a(a), .q(y));\nendmodule\n"
    )


ONE = top(PAIR + "p_t;")


def judge(tmp_path, files, *edits):
    """The records of `leaf` after `edits`, each (file, old, new)."""
    design = Design(tmp_path / "d", files)
    vet = design.vet()
    for name, old, new in edits:
        design.replace(vet, name, old, new)
    result = vet.finish()
    return [r for r in result.equivalence if r.module == "leaf"], result
