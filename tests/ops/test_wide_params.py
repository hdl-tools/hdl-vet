"""A value parameter of more than 128 bits, as the proof sees it.

pyslang prints such a value shortened, as `200'd80346902212949513777098104617058130126...e22`. hdl-vet took this text as
the value of the parameter. Yosys refused it as a `-G` value, so the answer was "error": on 2026-12-22 this was the
cause for 8 measured modules (`axi_xbar` of demo_ss, a struct of 332 bits; `bag_addr_decode` and others of the p2
designs). The text was also the key that tells the sets of a module apart and that compares a parameter before and
after the edit, so two values with the same shortened text were taken for one.

WP1 A value parameter of more than 128 bits reaches the proof in full: a harmless edit is "proved", and an edit that
    differs only at that value is "refuted".
WP2 Two instances whose values differ only in the digits that the short text leaves out are two sets of the module,
    each with its own record.
WP3 An unpacked array or struct of wide values is given in full too. A shortened value that cannot be written in full
    (a queue, an associative array) is never equal to another value, not even to itself in another load. It can never
    hide a change of the parameter; the stated cost is an "error" where the parameter did not change.
WP4 A value of more than 64 bits with an x or z bit keeps every bit. `str` wrote it as `200'dX`, or with a hex digit of
    mixed bits, which reads back as all x there: two values were one set, and the proof ran at other bits. (Found in
    review; it was there before the shortened values.)
"""

from __future__ import annotations

from hdl_vet.slang_adapter import load
from override_design import Design, needs_yosys

A = (1 << 199) + 5
B = A + 1000  # the same text as A when it is shortened
LEAF = (
    "module leaf #(parameter logic [199:0] V = '0) (input logic [3:0] a, output logic q);\n"
    "  assign q = ^a ^ V[199];\nendmodule\n"
)
OLD = b"assign q = ^a ^ V[199];"


def top(*values: int) -> str:
    ports = ", ".join(f"output logic q{i}" for i in range(len(values)))
    insts = "".join(f"  leaf #(.V(200'd{v})) u{i} (.a(a), .q(q{i}));\n" for i, v in enumerate(values))
    return f"module top (input logic [3:0] a, {ports});\n{insts}endmodule\n"


def judge(tmp_path, values, new):
    design = Design(tmp_path / "d", {"leaf": LEAF, "top": top(*values)})
    vet = design.vet()
    design.replace(vet, "leaf", OLD, new)
    result = vet.finish()
    return [r.status for r in result.equivalence if r.module == "leaf"], result


@needs_yosys
def test_a_wide_value_is_proved_in_full(tmp_path):
    """WP1."""
    got, result = judge(tmp_path, [A], b"assign q = (^a ^ V[199]) & 1'b1;")
    assert got == ["proved"], result.report()


@needs_yosys
def test_a_change_at_a_wide_value_is_refuted(tmp_path):
    """WP1: bit 199 of A is 1, bit 198 is 0."""
    got, result = judge(tmp_path, [A], b"assign q = ^a ^ V[198];")
    assert got == ["refuted"], result.report()


@needs_yosys
def test_two_wide_values_with_one_short_text_are_two_sets(tmp_path):
    """WP2."""
    got, result = judge(tmp_path, [A, B], b"assign q = (^a ^ V[199]) & 1'b1;")
    assert got == ["proved", "proved"], result.report()


def test_the_values_are_given_in_full(tmp_path):
    """WP1, WP2: at the adapter."""
    (tmp_path / "leaf.sv").write_text(LEAF)
    (tmp_path / "top.sv").write_text(top(A, B))
    (tmp_path / "files.f").write_text("leaf.sv\ntop.sv\n")
    got = load(tmp_path / "files.f", "top").parameters_of(frozenset({"leaf"}))
    assert got == {"top.u0": {"V": f"200'd{A}"}, "top.u1": {"V": f"200'd{B}"}}


def test_an_array_of_wide_values_is_given_in_full(tmp_path):
    """WP3."""
    (tmp_path / "files.f").write_text("leaf.sv\n")
    (tmp_path / "leaf.sv").write_text(
        "module leaf #(parameter logic [199:0] V [2] = '{default: '0}) ();\nendmodule\n"
        f"module top;\n  leaf #(.V('{{200'd{A}, 200'd0}})) u0 ();\nendmodule\n"
    )
    got = load(tmp_path / "files.f", "top").parameters_of(frozenset({"leaf"}))
    assert got == {"top.u0": {"V": f"[200'd{A},200'h0]"}}


def test_a_shortened_value_that_cannot_be_written_is_never_equal(tmp_path):
    """WP3: an associative array."""
    (tmp_path / "files.f").write_text("leaf.sv\n")
    (tmp_path / "leaf.sv").write_text(
        "module leaf #(parameter logic [199:0] M [int] = '{default: '0}) ();\nendmodule\n"
        f"module top;\n  leaf #(.M('{{1: 200'd{A}}})) u0 ();\n  leaf #(.M('{{1: 200'd{B}}})) u1 ();\nendmodule\n"
    )
    got = load(tmp_path / "files.f", "top").parameters_of(frozenset({"leaf"}))
    again = load(tmp_path / "files.f", "top").parameters_of(frozenset({"leaf"}))
    assert got["top.u0"]["M"] != got["top.u1"]["M"]
    assert again["top.u0"]["M"] != got["top.u0"]["M"]


@needs_yosys
def test_an_associative_array_of_wide_values_is_an_error(tmp_path):
    """WP3: the stated cost."""
    leaf = (
        "module leaf #(parameter logic [199:0] M [int] = '{default: '0}) (input logic [3:0] a, output logic q);\n"
        "  always_comb q = ^a ^ M[1][199];\nendmodule\n"
    )
    root = (
        "module top (input logic [3:0] a, output logic q);\n"
        f"  leaf #(.M('{{1: 200'd{A}}})) u0 (.a(a), .q(q));\nendmodule\n"
    )
    design = Design(tmp_path / "d", {"leaf": leaf, "top": root})
    vet = design.vet()
    design.replace(vet, "leaf", b"always_comb q = ^a ^ M[1][199];", b"always_comb q = (^a ^ M[1][199]) & 1'b1;")
    result = vet.finish()
    assert [r.status for r in result.equivalence if r.module == "leaf"] == ["error"], result.report()


X5 = "{1'bx, 199'd5}"
X6 = "{1'bx, 199'd6}"


def test_a_wide_value_with_x_keeps_every_bit(tmp_path):
    """WP4."""
    (tmp_path / "files.f").write_text("leaf.sv\n")
    (tmp_path / "leaf.sv").write_text(
        LEAF + f"module top;\n  leaf #(.V({X5})) u0 ();\n  leaf #(.V({X6})) u1 ();\n"
        "  leaf #(.V({1'bx, 3'b111, 96'd5})) u2 ();\nendmodule\n"
    )
    got = load(tmp_path / "files.f", "top").parameters_of(frozenset({"leaf"}))
    assert got["top.u0"]["V"] == "200'bx" + format(5, "0199b")
    assert got["top.u1"]["V"] == "200'bx" + format(6, "0199b")
    assert got["top.u2"]["V"] == "200'b0x111" + format(5, "096b")  # 100 bits, widened


@needs_yosys
def test_a_change_at_a_wide_value_with_x_is_refuted(tmp_path):
    """WP4: bit 0 of the value is 1, bit 1 is 0."""
    leaf = (
        "module leaf #(parameter logic [199:0] V = '0) (input logic [3:0] a, output logic q);\n"
        "  assign q = ^a ^ V[0];\nendmodule\n"
    )
    root = f"module top (input logic [3:0] a, output logic q);\n  leaf #(.V({X5})) u0 (.a(a), .q(q));\nendmodule\n"
    design = Design(tmp_path / "d", {"leaf": leaf, "top": root})
    vet = design.vet()
    design.replace(vet, "leaf", b"assign q = ^a ^ V[0];", b"assign q = ^a ^ V[1];")
    result = vet.finish()
    assert [r.status for r in result.equivalence if r.module == "leaf"] == ["refuted"], result.report()
