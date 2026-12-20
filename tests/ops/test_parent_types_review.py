"""The review of #225 (`test_parent_types.py`, rules Q1 to Q10): what it found, as rules.

S1  Where a set names a type, every type parameter of the copy has the type of the instance, also one that an instance
    sets to what its default is when the module stands alone, and one that no instance sets. With
    `type T = logic, type U = T`, an instance with `.T(p_t), .U(logic)` was read with `U = p_t`, because only T was
    named: an edit was "proved" wrongly (with a type of a package also before #225). An instance that sets U and one
    that does not are two sets when U differs.
S2  Yosys reads the design with `SYNTHESIS` defined, and it skips the text between the comments `translate_off` and
    `translate_on`. The load of hdl-vet does neither. So the parameters of an instance can be others for Yosys than
    for hdl-vet. Where the text of either design depends on this, both designs are read a second time as Yosys reads
    them. Each instance of the module must be there in both readings, with the same values and the same full types,
    else the record is "error". The same holds for a module that has only value parameters: an edit that differs at
    the value that Yosys sees was "proved" wrongly before #225. A use of the identity of a type (Q5, S3) counts in
    each reading. A dependence that changes no parameter changes no answer (PULP code has many). The forms that
    Yosys skips were measured: `pragma`, `synopsys`, `synthesis` and `xilinx` with `translate_off`, and `pragma` and
    `synopsys` with `synthesis_off`.
S3  Q5 holds also where no definition is written, when an instance sets the parameter to a type with a struct, a union
    or an enum in it: a typedef of the parent with the shape of the default is another type than the default, and
    one printed name can be two types. Both were "proved" wrongly before #225.
S4  The key of an enum holds each value in full. A value of more than 128 bits was shortened in its middle.
S5  A type that cannot be read (a class, an event) is "moved" (Q4) only where an instance sets it in one of the designs.
    At its default, with the same text in both, it is compared as before.
S6  The text of a file that the script adds is searched too for the name of the package (Q10).

A second, narrow review of S1 to S6 gave these:
S7  Where the readings of S2 are made, the default of a type parameter counts as the type of the instance only if it
    does so in both, and a copy must have the types of the instance in both. An instance that sets T to what is the
    default for hdl-vet alone was "proved" at the default of Yosys (also before #225).
S8  A comment such as `translate_off` is seen also where it stands directly before a directive of the preprocessor.
S9  The proof that an enable pin is off (`hdl_vet.equiv_pin`) reads the parent at its default types, so it is not made
    for a parent to which S2 or S3 applies. A waiver of the connection does not make the pin "off".
S10 S2 and S3 do not refuse more than they must:
    - S2 compares the parameters that an instance can set, not a localparam of the body, and an instance that only
      hdl-vet reads (a reference model of a simulation) is no difference: it is compared besides.
    - S3 does not apply where the type is named as `pkg::name` (an array of it too) and the module that Yosys reads
      has the type by the same name: both are one declaration. So a type named as `pkg::name` counts as the default
      only if the default has that name too; a type of the same shape by another name is compared as a set of its own.

S11 A value parameter without a type (`parameter P = 1`) needs no definition (#227). With an integral value it is a
    vector `[size-1:0]` of the width and the sign of the value, whatever the range, the dimensions or the enum type of
    the value. So the bits, the width and the sign that the engine passes are all of it. #225 called this a wrong
    "proved"; slang, Yosys on the whole design and the Vivado simulator say that the answer is right.

STATED LIMITS
- An alias of the parent for an enum of a package is a new enum in the copy. A module that assigns a value of the
  enum of the package to it gives "error", also for a harmless edit.
"""

from __future__ import annotations

import pytest

from override_design import Design, needs_yosys
from parent_types import ENUM, LEAF, OLD, ONE, PAIR, PKG, SAME, judge, only, top

TWO_TYPES = (
    "module leaf #(parameter type T = logic, parameter type U = T) (input logic [3:0] a, output logic q);\n"
    "  T x;\n  U u;\n  assign x = T'(a);\n  assign u = U'(a);\n  assign q = ^u;\nendmodule\n"
)
DEPENDENT = {
    "typedef": {"pkg": PKG, "leaf": TWO_TYPES, "top": top(PAIR + "p_t;", ".T(p_t), .U(logic)")},
    "package": {"pkg": PKG, "leaf": TWO_TYPES, "top": top("", ".T(pkg::pair_t), .U(logic)")},
}


@needs_yosys
@pytest.mark.parametrize("files", DEPENDENT.values(), ids=DEPENDENT)
@pytest.mark.parametrize(
    ("new", "status"),
    [(b"assign q = a[0] ^ a[1] ^ a[2];", "refuted"), (b"assign q = a[0];", "proved")],
    ids=["real", "harmless"],
)
def test_a_default_that_depends_on_another_type_is_not_used(tmp_path, files, new, status):
    """S1: U is one bit at the instance."""
    got, result = judge(tmp_path, files, ("leaf", b"assign q = ^u;", new))
    assert [r.status for r in got] == [status], result.report()


@needs_yosys
def test_the_instance_that_leaves_the_default_is_another_set(tmp_path):
    """S1: U has three bits at u1 and one bit at u0; the edit is right for u1 only."""
    body = (
        f"module top (input logic [3:0] a, output logic y, output logic z);\n  {PAIR}p_t;\n"
        "  leaf #(.T(p_t), .U(logic)) u0 (.a(a), .q(y));\n  leaf #(.T(p_t)) u1 (.a(a), .q(z));\nendmodule\n"
    )
    edit = ("leaf", b"assign q = ^u;", b"assign q = a[0] ^ a[1] ^ a[2];")
    got, result = judge(tmp_path, {"leaf": TWO_TYPES, "top": body}, edit)
    assert sorted(r.status for r in got) == ["proved", "refuted"], result.report()


HIDDEN = (
    "\n`ifdef SYNTHESIS\n  wire s = type(T) == type(pkg::pair_t);\n`else\n  wire s = 1'b0;\n`endif\n  assign x = T'(a);"
)
TWO_SHAPES = (
    "typedef struct packed {logic lo;\n`ifdef SYNTHESIS\n  logic [1:0] hi;\n`else\n  logic hi;\n`endif\n  } p_t;"
)


SKIPPED = (
    "typedef struct packed {logic lo;\n  // synopsys translate_off\n  logic hi;\n  // synopsys translate_on\n  } p_t;"
)
VALUE = "module leaf #(parameter int W = 1) (input logic [3:0] a, output logic q);\n  assign q = ^a;\nendmodule\n"
VALUE_TOP = top("\n`ifdef SYNTHESIS\n  localparam int W = 3;\n`else\n  localparam int W = 2;\n`endif", ".W(W)")


@needs_yosys
@pytest.mark.parametrize(
    ("files", "condition"),
    [
        (
            {
                "pkg": PKG,
                "leaf": LEAF.replace("\n  assign x = T'(a);", HIDDEN),
                "top": top("typedef pkg::pair_t p_t;"),
            },
            "s",
        ),
        ({"leaf": LEAF, "top": top(TWO_SHAPES)}, "$bits(T) == 3"),
        ({"leaf": LEAF, "top": top(TWO_SHAPES)}, "$bits(T) == 2"),
        ({"leaf": LEAF, "top": top(SKIPPED)}, "$bits(T) == 1"),
    ],
    ids=["a-hidden-use", "the-shape-of-yosys", "the-shape-of-slang", "a-skipped-member"],
)
def test_a_type_that_yosys_reads_in_another_way_is_an_error(tmp_path, files, condition):
    """S2."""
    got, result = judge(tmp_path, files, ("leaf", *only(condition)))
    assert [r.status for r in got] == ["error"], result.report()
    assert "SYNTHESIS" in got[0].detail, got[0].detail


@needs_yosys
@pytest.mark.parametrize("value", [2, 3])
def test_a_value_that_yosys_reads_in_another_way_is_an_error(tmp_path, value):
    """S2: 2 for hdl-vet and 3 for Yosys."""
    edit = (b"assign q = ^a;", f"assign q = (W == {value}) ? ~^a : ^a;".encode())
    got, result = judge(tmp_path, {"leaf": VALUE, "top": VALUE_TOP}, ("leaf", *edit))
    assert [r.status for r in got] == ["error"], result.report()
    assert "SYNTHESIS" in got[0].detail, got[0].detail


@needs_yosys
def test_an_instance_that_only_yosys_reads_is_an_error(tmp_path):
    """S2: the second instance has another type."""
    body = (
        f"module top (input logic [3:0] a, output logic y, output logic z);\n  {PAIR}p_t;\n"
        "  leaf #(.T(p_t)) u0 (.a(a), .q(y));\n`ifdef SYNTHESIS\n  leaf #(.T(logic [1:0])) u1 (.a(a), .q(z));\n"
        "`else\n  assign z = 1'b0;\n`endif\nendmodule\n"
    )
    got, result = judge(tmp_path, {"leaf": LEAF, "top": body}, ("leaf", *only("$bits(T) == 2")))
    assert got and all(r.status == "error" for r in got), result.report()


@needs_yosys
@pytest.mark.parametrize(
    ("edit", "status"), [(SAME, "proved"), (only("$bits(T) == 3"), "refuted")], ids=["harmless", "real"]
)
def test_a_dependence_that_changes_no_parameter_changes_no_answer(tmp_path, edit, status):
    """S2."""
    leaf = LEAF.replace(
        "endmodule",
        "`ifndef SYNTHESIS\n  initial if ($bits(T) == 0) $fatal(1);\n`endif\n"
        "  // pragma translate_off\n  initial if ($bits(T) == 0) $fatal(1);\n  // pragma translate_on\nendmodule",
    )
    got, result = judge(tmp_path, {"leaf": leaf, "top": ONE}, ("leaf", *edit))
    assert [r.status for r in got] == [status], result.report()


UNIT = PAIR + "p_t;\n"


@needs_yosys
@pytest.mark.parametrize(
    ("files", "condition"),
    [
        (
            {
                "pkg": PKG,
                "leaf": LEAF.replace("type T = logic)", "type T = pkg::pair_t)"),
                "top": top(PAIR + "p_t;"),
            },
            "type(T) != type(pkg::pair_t)",
        ),
        ({"leaf": UNIT + LEAF, "top": UNIT + top("")}, "type(T) != type(p_t)"),
    ],
    ids=["the-shape-of-the-default", "one-name-in-two-files"],
)
def test_the_identity_counts_without_a_definition(tmp_path, files, condition):
    """S3: the edit inverts q at the instance."""
    got, result = judge(tmp_path, files, ("leaf", *only(condition)))
    assert got and all(r.status != "proved" for r in got), result.report()
    assert not result.ok


@needs_yosys
def test_the_identity_of_a_plain_type_is_its_shape(tmp_path):
    """S3: a vector has no declaration, so `type(...)` gives the same answer in the copy."""
    files = {"leaf": LEAF, "top": top("", ".T(logic [2:0])")}
    got, result = judge(tmp_path, files, ("leaf", *only("type(T) == type(logic [2:0])")))
    assert [r.status for r in got] == ["refuted"], result.report()


def wide(low: str) -> str:
    return f"typedef enum logic [199:0] {{K = 200'h1, L = {{4'h8, 196'h{low}}}}} "


@needs_yosys
def test_a_wide_value_of_an_enum_is_compared_in_full(tmp_path):
    """S4: the instance has 12345 and the default has 12346."""
    leaf = LEAF.replace("type T = logic)", "type T = pkg::d_t)")
    files = {
        "pkg": f"package pkg;\n  {wide('12346')}d_t;\nendpackage\n",
        "leaf": leaf,
        "top": top(wide("12345") + "p_t;"),
    }
    got, result = judge(tmp_path, files, ("leaf", *only("x.last() == {4'h8, 196'h12345}")))
    assert got and all(r.status != "proved" for r in got), result.report()
    assert not result.ok


@needs_yosys
def test_a_wide_value_that_the_edit_changed_is_seen(tmp_path):
    """S4, Q4."""
    files = {"leaf": LEAF, "top": top(wide("12345") + "p_t;")}
    got, result = judge(tmp_path, files, ("leaf", *SAME), ("top", b"196'h12345", b"196'h12346"))
    assert [r.status for r in got] == ["error"], result.report()


@needs_yosys
def test_an_unreadable_type_at_its_default_is_compared(tmp_path):
    """S5: no instance sets T."""
    leaf = (
        "module leaf #(parameter type T = event) (input logic [3:0] a, output logic q);\n  assign q = ^a;\nendmodule\n"
    )
    body = "module top (input logic [3:0] a, output logic y);\n  leaf u (.a(a), .q(y));\nendmodule\n"
    edit = ("leaf", b"assign q = ^a;", b"assign q = ^a & 1'b1;")
    got, result = judge(tmp_path, {"leaf": leaf, "top": body}, edit)
    assert [r.status for r in got] == ["proved"], result.report()


@needs_yosys
def test_the_text_of_an_added_file_is_searched_for_the_name(tmp_path):
    """S6."""
    design = Design(tmp_path / "d", {"leaf": LEAF, "top": ONE})
    vet = design.vet()
    extra = tmp_path / "extra.sv"
    extra.write_text("package hdl_vet_types_0;\n  localparam int K = 1;\nendpackage\n", encoding="utf-8")
    vet.add_file(extra)
    design.replace(vet, "leaf", *SAME)
    result = vet.finish()
    assert [r.status for r in result.equivalence if r.module == "leaf"] == ["proved"], result.report()


@needs_yosys
def test_an_alias_of_an_enum_of_a_package_is_an_error(tmp_path):
    """Stated limit: never a wrong answer."""
    package = "package pkg;\n  " + ENUM.replace("p_t;", "e_t;") + "\nendpackage\n"
    leaf = LEAF.replace("T'(a)", "pkg::e_t'(a[1:0])")
    files = {"pkg": package, "leaf": leaf, "top": top("typedef pkg::e_t p_t;")}
    got, result = judge(tmp_path, files, ("leaf", OLD, SAME[1]))
    assert [r.status for r in got] == ["error"], result.report()


def chosen(yosys: str, other: str) -> str:
    return f"\n`ifdef SYNTHESIS\n  {yosys}\n`else\n  {other}\n`endif\n"


DEFAULT = LEAF.replace(
    "#(parameter type T = logic)", "#(" + chosen("parameter type T = logic", "parameter type T = logic [2:0]") + ")"
)
PLAIN = top("", ".T(logic [2:0])")


@needs_yosys
@pytest.mark.parametrize(
    "files",
    [
        {"leaf": DEFAULT, "top": PLAIN},
        {
            "pkg": "package pkg;" + chosen("localparam int W = 1;", "localparam int W = 3;") + "endpackage\n",
            "leaf": LEAF.replace("type T = logic)", "type T = logic [pkg::W-1:0])"),
            "top": PLAIN,
        },
        {
            "leaf": chosen("typedef logic p_t;", "typedef logic [2:0] p_t;") + LEAF,
            "top": "typedef logic [2:0] p_t;\n" + top(""),
        },
    ],
    ids=["the-default", "a-package-of-the-default", "a-name-in-the-copy"],
)
def test_the_module_alone_is_read_both_ways(tmp_path, files):
    """S7: T has three bits at the instance, and one bit in the module that Yosys read."""
    got, result = judge(tmp_path, files, ("leaf", *only("$bits(T) == 3")))
    assert got and all(r.status != "proved" for r in got), result.report()
    assert not result.ok


@needs_yosys
def test_a_comment_before_a_directive_is_seen(tmp_path):
    """S8: W is 2 for hdl-vet and 3 for Yosys."""
    body = top(
        "\n// synopsys translate_off\n`define W2\n// synopsys translate_on\n"
        "`ifdef W2\n  localparam int W = 2;\n`else\n  localparam int W = 3;\n`endif",
        ".W(W)",
    )
    edit = (b"assign q = ^a;", b"assign q = (W == 3) ? ~^a : ^a;")
    got, result = judge(tmp_path, {"leaf": VALUE, "top": body}, ("leaf", *edit))
    assert [r.status for r in got] == ["error"], result.report()


TIMER = "module timer (input logic a, output logic q);\n  assign q = a;\nendmodule\n"


def pin(tmp_path, params, types, args, connection):
    """An override in `timer` whose enable the parent `core` ties with `connection`, which is waived."""
    core = f"module core #({params}) (input logic a, output logic q);\n  timer u_t (.a(a), .q(q));\nendmodule\n"
    body = f"module top (input logic a, output logic q);\n  {types}\n  core #({args}) u_c (.a(a), .q(q));\nendmodule\n"
    vet = Design(tmp_path / "d", {"pkg": PKG, "timer": TIMER, "core": core, "top": body}).vet()
    vet.module("timer").add_port("en_i", "input")
    vet.module("timer").override_net("q", "1'b0", enable="en_i")
    vet.module("core").instance("u_t").connect("en_i", connection, waiver="reviewed by hand")
    return vet.finish()


@needs_yosys
def test_a_pin_that_depends_on_the_identity_of_a_type_is_not_off(tmp_path):
    """S9: the pin is 1 at the instance."""
    connection = "(type(T) != type(pkg::pair_t)) & 1'b1"
    result = pin(tmp_path, "parameter type T = pkg::pair_t", PAIR + "p_t;", ".T(p_t)", connection)
    assert all(e.status != "off" for e in result.enables), result.report()
    assert not result.ok


@needs_yosys
def test_a_pin_that_yosys_reads_in_another_way_is_not_off(tmp_path):
    """S9: W is 3 for Yosys."""
    types = chosen("localparam int W = 3;", "localparam int W = 2;")
    result = pin(tmp_path, "parameter int W = 1", types, ".W(W)", "(W == 3) & 1'b1")
    assert all(e.status != "off" for e in result.enables), result.report()
    assert not result.ok


@needs_yosys
@pytest.mark.parametrize(("new", "status"), [("^a & 1'b1", "proved"), ("(W == 2) ? ~^a : ^a", "refuted")])
@pytest.mark.parametrize(
    "guarded",
    [
        "`ifndef SYNTHESIS\n  localparam int Check = W + 1;\n  initial if (Check == 0) $fatal(1);\n`endif\n",
        "// pragma translate_off\n  localparam type C = logic [W:0];\n// pragma translate_on\n",
    ],
    ids=["a-value", "a-type"],
)
def test_a_localparam_of_a_check_changes_no_answer(tmp_path, guarded, new, status):
    """S10."""
    files = {"leaf": VALUE.replace("endmodule", guarded + "endmodule"), "top": top("", ".W(2)")}
    got, result = judge(tmp_path, files, ("leaf", b"assign q = ^a;", f"assign q = {new};".encode()))
    assert [r.status for r in got] == [status], result.report()


@needs_yosys
def test_an_instance_of_a_simulation_is_no_difference(tmp_path):
    """S10."""
    body = top("\n`ifndef SYNTHESIS\n  logic r;\n  leaf #(.W(5)) u_ref (.a(a), .q(r));\n`endif", ".W(2)")
    got, result = judge(tmp_path, {"leaf": VALUE, "top": body}, ("leaf", b"assign q = ^a;", b"assign q = ^a & 1'b1;"))
    assert [r.status for r in got] == ["proved", "proved"], result.report()


@needs_yosys
@pytest.mark.parametrize("edit", [(SAME, "proved"), (only("$bits(T) == 3"), "refuted")], ids=["harmless", "real"])
@pytest.mark.parametrize("default", ["logic", "pkg::pair_t"])
def test_a_type_that_the_copy_names_exactly_keeps_its_identity(tmp_path, default, edit):
    """S10: `type(x)'(a)` and `$typename` tell nothing apart here."""
    leaf = LEAF.replace("type T = logic)", f"type T = {default})").replace(
        "assign x = T'(a);", 'assign x = type(x)\'(a);\n  localparam bit S = $typename(T) == "";'
    )
    got, result = judge(tmp_path, {"pkg": PKG, "leaf": leaf, "top": top("", ".T(pkg::pair_t)")}, ("leaf", *edit[0]))
    assert [r.status for r in got] == [edit[1]], result.report()


@needs_yosys
def test_another_name_of_the_same_shape_is_not_exempt(tmp_path):
    """S10: the default is another struct of the package, so the instance is a set of its own."""
    package = PKG.replace("endpackage", f"  {PAIR}other_t;\nendpackage")
    leaf = LEAF.replace("type T = logic)", "type T = pkg::other_t)")
    files = {"pkg": package, "leaf": leaf, "top": top("", ".T(pkg::pair_t)")}
    got, result = judge(tmp_path, files, ("leaf", *only("type(T) == type(pkg::pair_t)")))
    assert [(dict(r.params), r.status) for r in got] == [({"T": "pkg::pair_t"}, "refuted")], result.report()


VALUES = {
    "range": "logic [0:3] V = 4'b0001;",
    "two-dimensions": "logic [1:0][1:0] V = 4'b0001;",
    "enum": "enum logic [3:0] {K = 4'd1, L = 4'd2} V = K;",
    "struct": "struct packed {logic [2:0] hi; logic lo;} V = 4'b0001;",
}


@needs_yosys
@pytest.mark.parametrize(
    ("declared", "value", "bit"),
    [*(("", v, 1) for v in VALUES.values()), ("logic [0:3] ", VALUES["range"], 0)],
    ids=[*VALUES, "a-typed-parameter"],
)
def test_a_value_parameter_without_a_type_is_a_plain_vector(tmp_path, declared, value, bit):
    """S11: the bit that the instance reads is the bit that the comparison reads."""
    leaf = VALUE.replace("parameter int W = 1", f"parameter {declared}P = 1, localparam logic B = P[0]")
    files = {"leaf": leaf, "top": top(f"localparam {value}", ".P(V)")}
    seen = Design(tmp_path / "seen", files).vet().design.snapshot()["top.u"].params
    assert seen["B"] == f"1'b{bit}"
    for other, status in ((1 - bit, "proved"), (bit, "refuted")):
        edit = f"assign q = (P[0] == 1'b{other}) ? ~^a : ^a;".encode()
        got, result = judge(tmp_path / status, files, ("leaf", b"assign q = ^a;", edit))
        assert [r.status for r in got] == [status], result.report()
