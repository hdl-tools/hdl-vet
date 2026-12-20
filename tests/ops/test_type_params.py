"""A module compared at the types that its instances give its type parameters (#50).

Until now a module whose instance set a type parameter to another type than its default was "error": the
engine passes parameters to Yosys with `read_slang -G`, which takes values only (a probe on 2026-12-14:
`-G T=byte` is refused, `-G T=8` is dropped without a word). The owner chose on 2026-12-14 to rewrite the
default of the type parameter in the copies that Yosys reads.

P1  A module whose instances set a type parameter to another type is compared once for each set of values and
    types that its instances use. The `params` of the record names such a type parameter with the type as
    slang prints it (`logic[1:0]`). A set at the default type does not name it, as before.
P2  For a set with a type, both sides that the engine reads have the default of that type parameter replaced
    by the type, through the syntax tree. The engine gets no type in `params`. The text of the edited design
    and the files that hdl-vet writes keep the default.
P3  A change that differs only at the type of an instance is "refuted" for that set. A harmless change is
    "proved" at every set.
P4  A type that names something the module cannot see from its own scope (a typedef in the parent) is never
    taken wrongly: the rewritten module must give the same type as the instance, or the record is "error" and
    its detail names the parameter. A type of a package is seen.
    Since #225 the copy gets the definition of such a type (`test_parent_types.py`, Q1 to Q10).
P5  A type that the edit changed (the input design gives the same instance another type) makes the record of
    that set "error", as for a value parameter.
P6  A default that cannot be rewritten through the syntax tree (a macro, no default) makes the record "error".
P7  A wrong "proved" is the worst result: where the rewrite cannot be shown right, the answer is "error".
P8  A type is at the default only when it resolves to the same type as the default. The same text is not
    enough: a `$unit` typedef `my_t` in the file of the parent and another `my_t` in the file of the module
    print alike (review of #50; main had the same hole). Such a set is compared at its type, or is "error".
    The default is the type that slang gives the module alone: a typedef in the body with the name that the
    default uses does not count (a second review: a lookup from the body found it).
    The default is read from both sides: an edit that moves the default to the type of the instance does
    not make the instance "at the default" for the input design.
P9  Two types are the same only when they are the same at every level: the members of a struct, the elements of
    an array, with the width, the sign and the kind of each. A key that printed a member or an element type by
    its name made a struct of 1-bit `i_t` and one of 2-bit `i_t` alike (third review), both for the default
    (P8) and for the check of the rewritten copy (P4). Where a key cannot be made deep, the types are not the same.
    A tagged union is not the untagged union with the same members: its tag makes it wider (fourth review).
    A name in a key is quoted: an escaped enum label such as `\\A=2'b0,B` made an enum of one label look like
    one of two (fifth review).
P10 A struct with an enum member declared in place is compared as before: the key skips the names that the
    labels of such an enum add to the struct (sixth review: the key failed, and the module was "error").

STATED LIMIT
- The default value of a member of an unpacked struct is not part of a type: two structs that differ only there
  are the same type here. The comparison does not model initial values, so it changes no answer today (not
  pinned: the engine gives "error" or "proved" for both alike).
"""

from __future__ import annotations

import re

import pytest

from hdl_vet import equiv
from override_design import Design, needs_yosys

LEAF = (
    "module leaf #(parameter type T = logic) (input logic [1:0] a, output logic q);\n"
    "  T x;\n"
    "  assign x = a;\n"
    "  assign q = ^x;\n"
    "endmodule\n"
)
TOP = (
    "module top (input logic [1:0] a, output logic y, output logic z);\n"
    "  leaf #(.T(logic [1:0])) u_wide (.a(a), .q(y));\n"
    "  leaf u_narrow (.a(a), .q(z));\n"
    "endmodule\n"
)
HARMLESS = (b"assign q = ^x;", b"assign q = ^x & 1'b1;")
# At T = logic the two are one; at T = logic [1:0] the new one is 0 where the old one is a[0] ^ a[1].
ONLY_WIDE = (b"assign q = ^x;", b"assign q = ($bits(T) == 1) ? ^x : 1'b0;")
PKG = "package pkg;\n  typedef struct packed {logic hi; logic lo;} pair_t;\nendpackage\n"


def run(tmp_path, edit, top=TOP, files=None):
    design = Design(tmp_path / "d", files or {"leaf": LEAF, "top": top})
    vet = design.vet()
    design.replace(vet, "leaf", *edit)
    return design, vet, vet.finish()


def leaf_records(result):
    return sorted((dict(r.params).get("T", ""), r.status) for r in result.equivalence if r.module == "leaf")


@needs_yosys
def test_a_harmless_edit_is_proved_at_each_type(tmp_path):
    """P1, P3."""
    _, _, result = run(tmp_path, HARMLESS)
    assert leaf_records(result) == [("", "proved"), ("logic[1:0]", "proved")], result.report()
    assert result.ok


@needs_yosys
def test_an_edit_that_differs_only_at_the_other_type_is_refuted(tmp_path):
    """P3: at the default type nothing differs."""
    _, _, result = run(tmp_path, ONLY_WIDE)
    assert leaf_records(result) == [("", "proved"), ("logic[1:0]", "refuted")], result.report()
    assert not result.ok


@needs_yosys
def test_a_module_used_only_at_another_type_is_compared_there(tmp_path):
    """P1, P3."""
    top = TOP.replace("  leaf u_narrow (.a(a), .q(z));\n", "  assign z = 1'b0;\n")
    _, _, result = run(tmp_path, ONLY_WIDE, top=top)
    assert leaf_records(result) == [("logic[1:0]", "refuted")], result.report()


@needs_yosys
@pytest.mark.parametrize(("edit", "status"), [(HARMLESS, "proved"), (ONLY_WIDE, "refuted")], ids=["harmless", "wide"])
def test_a_type_of_a_package_is_seen(tmp_path, edit, status):
    """P4."""
    top = TOP.replace("logic [1:0]", "pkg::pair_t").replace("  leaf u_narrow (.a(a), .q(z));\n", "  assign z = 1'b0;\n")
    _, _, result = run(tmp_path, edit, files={"pkg": PKG, "leaf": LEAF, "top": top})
    got = [r for r in result.equivalence if r.module == "leaf"]
    assert [r.status for r in got] == [status], result.report()
    assert "T" in dict(got[0].params), result.report()


@needs_yosys
@pytest.mark.parametrize("edit", [HARMLESS, ONLY_WIDE], ids=["harmless", "wide"])
def test_a_type_local_to_the_parent_is_never_taken_wrongly(tmp_path, edit):
    """P4, P7: leaf cannot see `pair_t` of top. Since #225 the copy gets the definition, so the answer is the real one
    (it was "error"); `test_parent_types.py` has the rules."""
    top = (
        "module top (input logic [1:0] a, output logic y);\n"
        "  typedef struct packed {logic hi; logic lo;} pair_t;\n"
        "  leaf #(.T(pair_t)) u_wide (.a(a), .q(y));\n"
        "endmodule\n"
    )
    _, _, result = run(tmp_path, edit, top=top)
    (record,) = [r for r in result.equivalence if r.module == "leaf"]
    assert record.status == ("proved" if edit is HARMLESS else "refuted"), result.report()


@needs_yosys
def test_a_type_that_the_edit_changed_is_an_error(tmp_path):
    """P5."""
    design = Design(tmp_path / "d", {"leaf": LEAF, "top": TOP})
    vet = design.vet()
    design.replace(vet, "leaf", *HARMLESS)
    design.replace(vet, "top", b".T(logic [1:0])", b".T(logic [2:0])")
    result = vet.finish()
    wide = [r for r in result.equivalence if r.module == "leaf" and "T" in dict(r.params)]
    assert [r.status for r in wide] == ["error"], result.report()
    assert "T" in wide[0].detail, wide[0].detail
    assert not result.ok


@pytest.mark.parametrize(
    "leaf",
    [
        LEAF.replace("parameter type T = logic", "parameter type T = `TYPE").replace(
            "module", "`define TYPE logic\nmodule", 1
        ),
        LEAF.replace("parameter type T = logic", "parameter type T"),
        LEAF.replace(" #(parameter type T = logic)", "").replace("  T x;", "  parameter type T = logic;\n  T x;"),
    ],
    ids=["a-macro", "no-default", "in-the-body"],
)
def test_a_default_that_cannot_be_rewritten_is_an_error(tmp_path, monkeypatch, leaf):
    """P6: the engine, if it is asked, would say "proved"."""
    asked: list[dict] = []

    def engine(gold, gate, module, **kwargs):
        asked.append(dict(kwargs.get("params") or {}))
        return equiv.Result("proved", module, "", 0.0)

    monkeypatch.setattr(equiv, "available", lambda: True)
    monkeypatch.setattr(equiv, "check", engine)
    top = TOP.replace("  leaf u_narrow (.a(a), .q(z));\n", "  assign z = 1'b0;\n")
    _, _, result = run(tmp_path, HARMLESS, top=top, files={"leaf": leaf, "top": top})
    (record,) = [r for r in result.equivalence if r.module == "leaf"]
    assert record.status == "error", result.report()
    assert "T" in record.detail, record.detail
    assert not result.ok


def test_the_engine_reads_the_type_in_the_copies_and_not_in_params(tmp_path, monkeypatch):
    """P2: no Yosys needed; the engine is a spy."""
    calls: list[tuple[str, str, dict]] = []

    def leaf_text(side) -> str:
        (path,) = [p for p in side.files if str(p).endswith("leaf.sv")]
        return open(path, encoding="utf-8").read()

    def engine(gold, gate, module, **kwargs):
        calls.append((leaf_text(gold), leaf_text(gate), dict(kwargs.get("params") or {})))
        return equiv.Result("proved", module, "", 0.0)

    monkeypatch.setattr(equiv, "available", lambda: True)
    monkeypatch.setattr(equiv, "check", engine)
    design, vet, result = run(tmp_path, HARMLESS)
    assert [r.status for r in result.equivalence if r.module == "leaf"] == ["proved", "proved"], result.report()
    wide = re.compile(r"parameter\s+type\s+T\s*=\s*logic\s*\[1:0\]")
    rewritten = [c for c in calls if wide.search(c[0])]
    assert len(rewritten) == 1 and wide.search(rewritten[0][1]), calls
    assert all("T" not in c[2] for c in calls), calls
    plain = [c for c in calls if not wide.search(c[0])]
    assert len(plain) == 1 and "parameter type T = logic)" in plain[0][1], calls
    assert "parameter type T = logic)" in design.text(vet, "leaf")


UNIT_LEAF = (
    "typedef logic my_t;\n"
    "module leaf #(parameter type T = my_t) (input logic [1:0] a, output logic q);\n"
    "  T x;\n  assign x = a;\n  assign q = ^x;\nendmodule\n"
)
UNIT_TOP = (
    "typedef logic [1:0] my_t;\n"
    "module top (input logic [1:0] a, output logic y);\n"
    "  leaf #(.T(my_t)) u (.a(a), .q(y));\n"
    "endmodule\n"
)
U_LEAF = (
    "module leaf #(parameter type T = logic, parameter type U = T) (input logic [1:0] a, output logic q);\n"
    "  U x;\n  assign x = a;\n  assign q = ^x;\nendmodule\n"
)
U_TOP = (
    "typedef logic [1:0] T;\n"
    "module top (input logic [1:0] a, output logic y);\n"
    "  leaf #(.U(T)) u (.a(a), .q(y));\n"
    "endmodule\n"
)


@needs_yosys
@pytest.mark.parametrize(
    ("leaf", "top", "edit"),
    [
        (UNIT_LEAF, UNIT_TOP, ONLY_WIDE),
        (U_LEAF, U_TOP, (b"assign q = ^x;", b"assign q = ($bits(U) == 1) ? ^x : 1'b0;")),
    ],
    ids=["a-unit-typedef-of-the-same-name", "a-default-that-names-another-parameter"],
)
def test_the_same_text_at_another_type_is_not_the_default(tmp_path, leaf, top, edit):
    """P8: the only instance is two bits wide, where the edit changes the output."""
    _, _, result = run(tmp_path, edit, files={"leaf": leaf, "top": top})
    got = [r for r in result.equivalence if r.module == "leaf"]
    assert got and all(r.status != "proved" for r in got), result.report()
    assert not result.ok


SHADOW_LEAF = (
    "typedef logic [1:0] my_t;\n"
    "module leaf #(parameter type T = my_t) (input logic [1:0] a, output logic q);\n"
    "  typedef logic my_t;\n"
    "  T x;\n  assign x = T'(a);\n  assign q = ^x;\nendmodule\n"
)
SHADOW_PKG_LEAF = (
    "package pkg;\n  typedef logic [1:0] t;\nendpackage\n"
    "import pkg::t;\n"
    "module leaf #(parameter type T = t) (input logic [1:0] a, output logic q);\n"
    "  typedef logic t;\n"
    "  T x;\n  assign x = T'(a);\n  assign q = ^x;\nendmodule\n"
)
NARROW_TOP = "module top (input logic [1:0] a, output logic y);\n  leaf #(.T(logic)) u (.a(a), .q(y));\nendmodule\n"
# At T = logic the old q is a[0] and the new one is 0; at the two-bit default nothing differs.
ONLY_TWO = (b"assign q = ^x;", b"assign q = ($bits(T) == 2) ? ^x : 1'b0;")


@needs_yosys
@pytest.mark.parametrize("leaf", [SHADOW_LEAF, SHADOW_PKG_LEAF], ids=["a-unit-typedef", "an-imported-typedef"])
def test_a_typedef_in_the_body_does_not_make_the_default(tmp_path, leaf):
    """P8."""
    _, _, result = run(tmp_path, ONLY_TWO, files={"leaf": leaf, "top": NARROW_TOP})
    got = [r for r in result.equivalence if r.module == "leaf"]
    assert got and all(r.status != "proved" for r in got), result.report()
    assert not result.ok


@needs_yosys
def test_a_default_that_the_edit_moved_is_read_on_both_sides(tmp_path):
    """P8: the input design has the default `logic [1:0]`, the edited one `logic`, the instance `logic`."""
    leaf = LEAF.replace("parameter type T = logic)", "parameter type T = logic [1:0])")
    design = Design(tmp_path / "d", {"leaf": leaf, "top": NARROW_TOP})
    vet = design.vet()
    design.replace(vet, "leaf", b"parameter type T = logic [1:0])", b"parameter type T = logic)", waiver="moved")
    design.replace(vet, "leaf", *HARMLESS)
    result = vet.finish()
    got = [(dict(r.params), r.check) for r in result.equivalence if r.module == "leaf"]
    assert got == [({"T": "logic"}, "proved")], result.report()


BODY4 = "(input logic [3:0] a, output logic q);\n  T x;\n  assign x = T'(a);\n  assign q = ^x;\nendmodule\n"
INST4 = "module top (input logic [3:0] a, output logic y);\n  leaf #(.T({t})) u (.a(a), .q(y));\nendmodule\n"
ONLY_TWO4 = (b"assign q = ^x;", b"assign q = ($bits(T) == 2) ? ^x : 1'b0;")


@needs_yosys
@pytest.mark.parametrize(
    ("leaf", "top", "edit"),
    [
        (
            "typedef logic i_t;\ntypedef struct packed {i_t m; i_t n;} s_t;\nmodule leaf #(parameter type T = s_t) "
            + BODY4,
            "typedef logic [1:0] i_t;\ntypedef struct packed {i_t m; i_t n;} s_t;\n" + INST4.format(t="s_t"),
            ONLY_TWO4,
        ),
        (
            "typedef enum logic {A, B} e_t;\nmodule leaf #(parameter type T = e_t [1:0]) " + BODY4,
            "typedef enum logic [1:0] {A, B} e_t;\n" + INST4.format(t="e_t [1:0]"),
            ONLY_TWO4,
        ),
        (
            "typedef enum logic signed [1:0] {A, B} e_t;\nmodule leaf #(parameter type T = e_t [0:0]) " + BODY4,
            "typedef enum logic [1:0] {A, B} e_t;\n" + INST4.format(t="e_t [0:0]"),
            (b"assign q = ^x;", b"assign q = ((x[0] < 0) == (x >= 2'b10)) ? ^x : ~^x;"),
        ),
        (
            "typedef logic i_t;\ntypedef struct packed {i_t m; i_t n;} s_t;\nmodule leaf #(parameter type T = logic) "
            + BODY4,
            "typedef logic [1:0] i_t;\ntypedef struct packed {i_t m; i_t n;} s_t;\n" + INST4.format(t="s_t"),
            (b"assign q = ^x;", b"assign q = ($bits(T) == 4) ? 1'b0 : ^x;"),
        ),
    ],
    ids=["a-struct-of-typedefs", "an-array-of-an-enum", "the-sign-of-an-enum-element", "a-rewritten-struct"],
)
def test_a_type_is_the_same_only_at_every_level(tmp_path, leaf, top, edit):
    """P9: at the instance's real type the edit changes q."""
    _, _, result = run(tmp_path, edit, files={"leaf": leaf, "top": top})
    got = [r for r in result.equivalence if r.module == "leaf"]
    assert got and all(r.status != "proved" for r in got), result.report()
    assert not result.ok


UNTAGGED = "typedef union packed {logic [3:0] m; logic [3:0] n;} u_t;\n"
TAGGED = "typedef union tagged packed {logic [3:0] m; logic [3:0] n;} u_t;\n"
UNION_BODY = (
    "module leaf #(parameter type T = u_t) (input logic [3:0] a, output logic q);\n"
    "  assign q = ($bits(T) == 4) ? ^a : ~^a;\nendmodule\n"
)
UNION_TOP = "module top (input logic [3:0] a, output logic y);\n  leaf #(.T(u_t)) u (.a(a), .q(y));\nendmodule\n"


@needs_yosys
@pytest.mark.parametrize(
    ("leaf_type", "top_type"),
    [
        (UNTAGGED, TAGGED),
        (
            "typedef struct packed {union packed {logic [3:0] m; logic [3:0] n;} f;} u_t;\n",
            "typedef struct packed {union tagged packed {logic [3:0] m; logic [3:0] n;} f;} u_t;\n",
        ),
    ],
    ids=["a-tagged-union", "a-tagged-union-in-a-struct"],
)
def test_a_tagged_union_is_not_the_untagged_one(tmp_path, leaf_type, top_type):
    """P9: the edit differs only where T is wider than 4 bits."""
    edit = (b"assign q = ($bits(T) == 4) ? ^a : ~^a;", b"assign q = ^a;")
    _, _, result = run(tmp_path, edit, files={"leaf": leaf_type + UNION_BODY, "top": top_type + UNION_TOP})
    got = [r for r in result.equivalence if r.module == "leaf"]
    assert got and all(r.status != "proved" for r in got), result.report()
    assert not result.ok


TWO_LABELS = "typedef enum logic [1:0] {A=0, B=1} e_t;\n"
ONE_ESCAPED = "typedef enum logic [1:0] {\\A=2'b0,B = 2'b1} e_t;\n"
ENUM_TOP = "module top (input logic [1:0] a, output logic y);\n  leaf #(.T(e_t)) u (.a(a), .q(y));\nendmodule\n"


@needs_yosys
@pytest.mark.parametrize(
    "leaf",
    [
        TWO_LABELS
        + LEAF.replace("parameter type T = logic", "parameter type T = e_t").replace(
            "assign x = a;", "assign x = T'(a);"
        ),
        TWO_LABELS
        + LEAF.replace("parameter type T = logic", "parameter type T = logic [1:0]").replace(
            "assign x = a;", "assign x = T'(a);"
        ),
    ],
    ids=["as-the-default", "in-the-rewritten-copy"],
)
def test_an_escaped_enum_label_is_not_two_labels(tmp_path, leaf):
    """P9: at the instance's enum of one label, `num()` is 1, so the edit changes q."""
    edit = (b"assign q = ^x;", b"assign q = (x.num() == 2) ? ^x : 1'b0;")
    _, _, result = run(tmp_path, edit, files={"leaf": leaf, "top": ONE_ESCAPED + ENUM_TOP})
    got = [r for r in result.equivalence if r.module == "leaf"]
    assert got and all(r.status != "proved" for r in got), result.report()
    assert not result.ok


ANON = (
    "typedef struct packed {enum logic [1:0] {A, B} e; logic z;} s_t;\n"
    "module leaf #(parameter type T = s_t) (input logic [2:0] a, output logic q);\n"
    "  T x;\n  assign x = T'(a);\n  assign q = ^x;\nendmodule\n"
)
ANON_TOP = "module top (input logic [2:0] a, output logic y);\n  leaf u (.a(a), .q(y));\nendmodule\n"


@needs_yosys
@pytest.mark.parametrize(("edit", "status"), [(HARMLESS, "proved"), (ONLY_TWO, "refuted")], ids=["harmless", "real"])
def test_a_struct_with_an_enum_in_place_is_compared(tmp_path, edit, status):
    """P10: no instance sets T; `main` gave these answers."""
    _, _, result = run(tmp_path, edit, files={"leaf": ANON, "top": ANON_TOP})
    assert [r.status for r in result.equivalence if r.module == "leaf"] == [status], result.report()
