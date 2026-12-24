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
WS1 Inside an unpacked array or struct, each string element is written quoted and escaped, so that two values that
    differ give two texts: `'{"a\",\"b", "c"}` and `'{"a", "b\",\"c"}` both printed `["a","b","c"]` and were one set
    of the module (#234). A string parameter on its own keeps the text it has today.
WS2 A queue (or other value whose elements pyslang cannot give) that holds a string is never equal to another value,
    as in WP3: its elements cannot be escaped. Found in the work on WS1: `'{"a\",\"b", "c"}` and `'{"a", "b\",\"c"}`
    as queues of strings printed the same.
WS3 The same holds for such a value whose type holds a 4-state integral of more than 64 bits (an x or z bit is
    written shortened there, as in WP4), also an unpacked union. Found in the review of WS1: in a queue or an
    associative array of `logic [99:0]`, `{4'b1x0x, 96'h5}` and `{4'b0x1x, 96'h5}` printed the same.
    An associative array with a wildcard index (`[*]`) has no index type, so it counts as such a value.
WS4 A string value that is not valid UTF-8 gives a parameter text that no other value has; the snapshot does not stop
    with an exception. (A diagnostic that prints such a string still does: a separate issue.) Found in the review
    of WS1: `.T("\\xff")` raised UnicodeDecodeError.
"""

from __future__ import annotations

import pytest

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


STRINGS = (
    'module leaf #(parameter string S [2] = \'{"", ""}, parameter string T = "") ();\nendmodule\n'
    "module top;\n"
    '  leaf #(.S(\'{"a\\",\\"b", "c"})) u0 ();\n'
    '  leaf #(.S(\'{"a", "b\\",\\"c"})) u1 ();\n'
    '  leaf #(.S(\'{"a]", ""})) u2 ();\n'
    '  leaf #(.S(\'{"a", "]"})) u3 ();\n'
    '  leaf #(.T("x]")) u4 ();\nendmodule\n'
)


def test_strings_in_an_array_are_escaped(tmp_path):
    """WS1."""
    (tmp_path / "files.f").write_text("leaf.sv\n")
    (tmp_path / "leaf.sv").write_text(STRINGS)
    got = load(tmp_path / "files.f", "top").parameters_of(frozenset({"leaf"}))
    texts = [got[f"top.u{i}"]["S"] for i in range(4)]
    assert len(set(texts)) == 4, texts
    assert got["top.u4"]["T"] == '"x]"', got["top.u4"]


def test_a_queue_of_strings_is_never_equal(tmp_path):
    """WS2."""
    (tmp_path / "files.f").write_text("leaf.sv\n")
    (tmp_path / "leaf.sv").write_text(
        "module leaf #(parameter string Q [$] = '{}) ();\nendmodule\n"
        "module top;\n"
        '  leaf #(.Q(\'{"a\\",\\"b", "c"})) u0 ();\n'
        '  leaf #(.Q(\'{"a", "b\\",\\"c"})) u1 ();\nendmodule\n'
    )
    got = load(tmp_path / "files.f", "top").parameters_of(frozenset({"leaf"}))
    assert got["top.u0"]["Q"] != got["top.u1"]["Q"], got


@pytest.mark.parametrize(
    "name, decl, a, b",
    [
        ("M", "logic [99:0] M [int] = '{default: '0}", "'{1: {4'b1x0x, 96'h5}}", "'{1: {4'b0x1x, 96'h5}}"),
        ("Q", "logic [99:0] Q [$] = '{}", "'{{4'b1x0x, 96'h5}}", "'{{4'b0x1x, 96'h5}}"),
        ("W", "int W [*] = '{default: 0}", "'{{1'bx, 99'd5}: 1}", "'{{4'b1x0x, 96'h5}: 1}"),
    ],
    ids=["associative", "queue", "wildcard"],
)
def test_a_wide_x_value_in_a_queue_is_never_equal(tmp_path, name, decl, a, b):
    """WS3."""
    (tmp_path / "files.f").write_text("leaf.sv\n")
    (tmp_path / "leaf.sv").write_text(
        f"module leaf #(parameter {decl}) ();\nendmodule\n"
        f"module top;\n  leaf #(.{name}({a})) u0 ();\n  leaf #(.{name}({b})) u1 ();\nendmodule\n"
    )
    got = load(tmp_path / "files.f", "top").parameters_of(frozenset({"leaf"}))
    assert got["top.u0"][name] != got["top.u1"][name], got


def test_a_string_that_is_not_utf8_gives_a_text(tmp_path):
    """WS4."""
    (tmp_path / "files.f").write_text("leaf.sv\n")
    (tmp_path / "leaf.sv").write_text(
        'module leaf #(parameter string T = "") ();\nendmodule\n'
        'module top;\n  leaf #(.T("\\xff")) u0 ();\n  leaf #(.T("\\xc3")) u1 ();\nendmodule\n'
    )
    got = load(tmp_path / "files.f", "top").parameters_of(frozenset({"leaf"}))
    assert got["top.u0"]["T"] != got["top.u1"]["T"], got
