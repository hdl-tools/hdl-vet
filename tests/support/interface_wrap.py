"""Designs and helpers of the interface wrapper tests (tests/ops/test_interface_wrap*.py)."""

from __future__ import annotations

from override_design import Design

BUS = (
    "interface bus_if #(parameter int W = 8) ();\n"
    "  logic [W-1:0] a;\n  logic v;\n  logic [W-1:0] b;\n"
    "  modport slave (input a, input v, output b);\n"
    "  modport master (output a, output v, input b);\n"
    "endinterface\n"
)
LEAF = "module m (input logic en, bus_if.slave p);\n  assign p.b = p.v ? p.a : '0;\nendmodule\n"
OLD = b"assign p.b = p.v ? p.a : '0;"
SAME = b"assign p.b = (p.v && 1'b1) ? p.a : '0;"


def top(*widths: int, port: str = "i{n}.slave") -> str:
    head = ", ".join(f"input logic [{w - 1}:0] a{n}, output logic [{w - 1}:0] b{n}" for n, w in enumerate(widths))
    body = "".join(
        f"  bus_if #(.W({w})) i{n} ();\n  assign i{n}.a = a{n};\n  assign i{n}.v = en;\n  assign b{n} = i{n}.b;\n"
        f"  m u{n} (.en(en), .p({port.format(n=n)}));\n"
        for n, w in enumerate(widths)
    )
    return f"module top (input logic en, {head});\n{body}endmodule\n"


def judge(tmp_path, files, *edits):
    """The records of `m` after `edits`, each (file, old, new)."""
    design = Design(tmp_path / "d", files)
    vet = design.vet()
    for name, old, new in edits:
        design.replace(vet, name, old, new)
    result = vet.finish()
    return [r for r in result.equivalence if r.module == "m"], result


def one(tmp_path, files, *edits):
    got, result = judge(tmp_path, files, *edits)
    assert len(got) == 1, result.report()
    return got[0], result
