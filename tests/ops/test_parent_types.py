"""A module compared at a type that only the parent knows (#225). It extends `test_type_params.py` (P1 to P10).

The copy that Yosys reads had the name of the type as the default. A typedef that is local to the parent means
nothing in the module, so the answer was "error". On 2026-12-19 this was the one cause of "error" for 39 of 61
measured modules of demo_ss. The owner chose on 2026-12-19 to write the definition of the type into the copies.

Q1  A type parameter that an instance sets to a typedef of the parent is compared at that type: a harmless change is
    "proved", and a change that differs at that type is "refuted".
Q2  The definition is written as a typedef in a package of its own file, which only the temporary copies have. Both
    sides have the same text. The files that hdl-vet writes and the text of the edited design do not name it. It is
    used only where the name of the type alone does not mean the same type inside the module (P4).
Q3  The sets of a module are separated by the full type (P9), not by the printed name: two instances of one parent
    with other parameter values print their typedef alike. Where one printed name stands for several types in the
    records of a module, the record names them `name #1`, `name #2`, in the order of the instance paths.
    An answer of the engine is never used again for another full type.
Q4  A type that the edit changed makes the record of the set "error" also when its printed name is the same (P5).
    The full types of each instance in the two designs decide, not whether some other instance has the type.
Q5  A typedef in a package has the same bits and is another type. A module that can see this stays "error" when the
    definition is written: one that uses `$typename`, `type(...)` outside of a declaration, or an assignment pattern
    with a type as its key. The same holds for a module below it, and for a function of a package.
    Both sides count. The detail names the parameter.
Q6  The labels of an enum do not become visible in the module.
Q7  A type that cannot be written with the same meaning stays an "error": an unpacked type, a tagged union, a name
    that must be escaped.
Q8  Two type parameters that have one type at the instance have one type in the copy, so an enum can be assigned
    from one to the other.
Q9  The sign of an array is part of a type at every level. `s_t [1:0]` with `typedef logic signed [1:0] s_t` is
    unsigned with signed elements; `logic signed [1:0][1:0]` is signed. The key did not hold this, so an instance at
    the one was taken for the default at the other, and an edit was "proved" wrongly (also before #225).
Q10 A package or a file of the design with the name that the copy would use is neither hidden nor overwritten.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from hdl_vet import equiv
from override_design import Design, needs_yosys
from parent_types import ENUM, HEAD, LEAF, OLD, ONE, PAIR, PKG, SAME, judge, only, top

MID = (
    "module mid #(parameter int W = 1) (input logic [3:0] a, output logic q);\n"
    "  typedef struct packed {logic [W-1:0] f;} p_t;\n  leaf #(.T(p_t)) u (.a(a), .q(q));\nendmodule\n"
)


def two(first: int, second: int) -> str:
    return (
        "module top (input logic [3:0] a, output logic y, output logic z);\n"
        f"  mid #(.W({first})) u0 (.a(a), .q(y));\n  mid #(.W({second})) u1 (.a(a), .q(z));\nendmodule\n"
    )


def answers(records):
    return [(dict(r.params).get("T", ""), r.status) for r in records]


@needs_yosys
@pytest.mark.parametrize(
    ("edit", "status"),
    [(SAME, "proved"), (only("$bits(T) == 3"), "refuted"), ((OLD, b"assign q = ^x.hi;"), "refuted")],
    ids=["harmless", "by-the-width", "by-a-member"],
)
def test_a_typedef_of_the_parent_is_compared(tmp_path, edit, status):
    """Q1."""
    got, result = judge(tmp_path, {"leaf": LEAF, "top": ONE}, ("leaf", *edit))
    assert answers(got) == [("top.p_t", status)], result.report()


@needs_yosys
@pytest.mark.parametrize(
    ("types", "condition"),
    [
        (
            "typedef struct packed {logic signed [1:0] s; logic v;} i_t;\n"
            "  typedef struct packed {bit b; i_t [0:0] m;} p_t;",
            "x.m[0].s < 0",
        ),
        ("typedef union packed {logic [2:0] w; struct packed {logic [1:0] h; logic l;} s;} p_t;", "x.s.l"),
        ("typedef struct packed signed {logic [2:0] f;} p_t;", "x < 0"),
        ("typedef logic [0:2] i_t;\n  typedef struct packed {i_t f;} p_t;", "x.f[0]"),
        ("typedef struct packed {byte b; int unsigned n;} p_t;", "x.n[0]"),
    ],
    ids=["nested", "a-union", "a-signed-struct", "an-ascending-range", "integer-types"],
)
def test_the_definition_means_the_same(tmp_path, types, condition):
    """Q1: the condition can be true at the type of the instance."""
    files = {"leaf": LEAF, "top": top(types)}
    for number, (edit, status) in enumerate(((SAME, "proved"), (only(condition), "refuted"))):
        got, result = judge(tmp_path / str(number), files, ("leaf", *edit))
        assert [r.status for r in got] == [status], result.report()


def test_only_the_copies_have_the_definition(tmp_path, monkeypatch):
    """Q2: the engine is a spy."""
    seen: list[tuple[dict[str, str], dict[str, str], dict]] = []

    def texts(side) -> dict[str, str]:
        return {str(p).replace("\\", "/").rsplit("/", 1)[-1]: Path(p).read_text(encoding="utf-8") for p in side.files}

    def engine(gold, gate, module, **kwargs):
        seen.append((texts(gold), texts(gate), dict(kwargs.get("params") or {})))
        return equiv.Result("proved", module, "", 0.0)

    monkeypatch.setattr(equiv, "available", lambda: True)
    monkeypatch.setattr(equiv, "check", engine)
    design = Design(tmp_path / "d", {"leaf": LEAF, "top": ONE})
    vet = design.vet()
    design.replace(vet, "leaf", *SAME)
    result = vet.finish()
    ((gold, gate, params),) = seen
    (extra,) = set(gold) - {"leaf.sv", "top.sv"}
    assert "package" in gold[extra] and gold[extra] == gate[extra]
    assert "T" not in params
    assert "parameter type T = logic)" not in gold["leaf.sv"] and "parameter type T = logic)" not in gate["leaf.sv"]
    assert "parameter type T = logic)" in design.text(vet, "leaf")
    assert "hdl_vet" not in design.text(vet, "leaf") + design.text(vet, "top")
    assert [r.status for r in result.equivalence] == ["proved"], result.report()


def test_a_type_that_the_module_can_name_needs_no_definition(tmp_path, monkeypatch):
    """Q2."""
    files: list[set[str]] = []

    def engine(gold, gate, module, **kwargs):
        files.append({str(p).replace("\\", "/").rsplit("/", 1)[-1] for p in gold.files})
        return equiv.Result("proved", module, "", 0.0)

    monkeypatch.setattr(equiv, "available", lambda: True)
    monkeypatch.setattr(equiv, "check", engine)
    judge(tmp_path, {"pkg": PKG, "leaf": LEAF, "top": top("", ".T(pkg::pair_t)")}, ("leaf", *SAME))
    assert files == [{"pkg.sv", "leaf.sv", "top.sv"}]


@needs_yosys
@pytest.mark.parametrize(
    ("edit", "want"),
    [
        (SAME, ["proved", "proved"]),
        (only("$bits(T) == 2"), ["refuted", "proved"]),
        (only("$bits(T) == 3"), ["proved", "refuted"]),
    ],
    ids=["harmless", "the-first", "the-second"],
)
def test_one_name_for_two_types_is_two_sets(tmp_path, edit, want):
    """Q3: an answer for the first type that is used for the second one would be a wrong "proved"."""
    got, result = judge(tmp_path, {"leaf": LEAF, "mid": MID, "top": two(2, 3)}, ("leaf", *edit))
    assert answers(got) == [("mid.p_t #1", want[0]), ("mid.p_t #2", want[1])], result.report()


@needs_yosys
def test_one_type_at_two_instances_is_one_set(tmp_path):
    """Q3."""
    got, result = judge(tmp_path, {"leaf": LEAF, "mid": MID, "top": two(2, 2)}, ("leaf", *SAME))
    assert answers(got) == [("mid.p_t", "proved")], result.report()


@needs_yosys
def test_an_answer_is_not_used_again_for_a_type_with_the_same_name(tmp_path):
    """Q3: `check` keeps its answers and `finish` uses them again."""
    design = Design(tmp_path / "d", {"leaf": LEAF, "mid": MID, "top": two(2, 3)})
    vet = design.vet()
    design.replace(vet, "leaf", *only("$bits(T) == 3"))
    for result in (vet.check(), vet.finish()):
        records = [r for r in result.equivalence if r.module == "leaf"]
        assert [r.status for r in records] == ["proved", "refuted"]


@needs_yosys
def test_a_typedef_that_the_edit_changed_is_an_error(tmp_path):
    """Q4: both designs print `top.p_t`."""
    got, result = judge(
        tmp_path, {"leaf": LEAF, "top": ONE}, ("leaf", *SAME), ("top", b"logic [1:0] hi", b"logic [2:0] hi")
    )
    assert [r.status for r in got] == ["error"], result.report()
    assert "T" in got[0].detail and not result.ok


@needs_yosys
def test_an_instance_moved_to_the_type_of_another_instance_is_an_error(tmp_path):
    """Q4: `u1.u` has the 3-bit type in the input design and the 2-bit type in the edited one, as `u0.u` has in both."""
    got, result = judge(
        tmp_path, {"leaf": LEAF, "mid": MID, "top": two(2, 3)}, ("leaf", *SAME), ("top", b".W(3)", b".W(2)")
    )
    assert got and all(r.status == "error" for r in got), result.report()
    assert not result.ok


CHILD = (
    'module child #(parameter type C = logic) (output logic s);\n  assign s = $typename(C) == "top.p_t";\nendmodule\n'
)
FUNCTION = (
    "package util;\n  class names #(parameter type C = logic);\n    static function automatic bit top_type();\n"
    '      return $typename(C) == "top.p_t";\n    endfunction\n  endclass\nendpackage\n'
)
KEYED = (
    "module leaf import pkg::*; #(parameter type T = logic) (input logic [3:0] a, output logic q);\n"
    "  T x;\n  assign x = '{pair_t: 3'b000, default: '1};\n  assign q = ^a;\nendmodule\n"
)


@needs_yosys
@pytest.mark.parametrize(
    ("files", "edit"),
    [
        ({"leaf": LEAF, "top": ONE}, only('$typename(T) == "top.p_t"')),
        ({"pkg": PKG, "leaf": LEAF, "top": top("typedef pkg::pair_t p_t;")}, only("type(T) == type(pkg::pair_t)")),
        (
            {"pkg": PKG, "leaf": KEYED, "top": top("typedef struct packed {pkg::pair_t f; logic [1:0] g;} p_t;")},
            (b"assign q = ^a;", b"assign q = (x.f.lo == 0) ? ~^a : ^a;"),
        ),
        (
            {
                "child": CHILD,
                "leaf": LEAF.replace("  T x;\n", "  T x;\n  logic s;\n  child #(.C(T)) c (.s(s));\n"),
                "top": ONE,
            },
            only("s"),
        ),
        ({"util": FUNCTION, "leaf": LEAF, "top": ONE}, only("util::names#(T)::top_type()")),
        (
            {
                "leaf": "`define NAME(X) $typename(X)\n"
                + LEAF.replace("  T x;\n", '  T x;\n  localparam bit S = `NAME(T) == "top.p_t";\n'),
                "top": ONE,
            },
            only("S"),
        ),
        (
            {"pkg": PKG, "leaf": LEAF, "top": top("typedef pkg::pair_t p_t;")},
            (
                OLD,
                b"generate case (type(T)) type(pkg::pair_t): begin : g\n assign q = ~^x; end\n"
                b"  default: begin : h\n assign q = ^x; end endcase endgenerate",
            ),
        ),
    ],
    ids=["typename", "type-operator", "type-key", "in-a-child", "in-a-package", "in-a-macro", "case-of-a-type"],
)
def test_a_module_that_sees_the_identity_of_a_type_is_never_proved(tmp_path, files, edit):
    """Q5: each edit changes q at the instance, and the copy would not show it."""
    got, result = judge(tmp_path, files, ("leaf", *edit))
    assert got and all(r.status != "proved" for r in got), result.report()
    assert not result.ok


@needs_yosys
def test_the_side_that_lost_the_use_counts_too(tmp_path):
    """Q5: only the input design has the `$typename`."""
    old = only('$typename(T) == "top.p_t"')[1]
    leaf = LEAF.replace(OLD.decode(), old.decode())
    got, result = judge(tmp_path, {"leaf": leaf, "top": ONE}, ("leaf", old, OLD))
    assert [r.status for r in got] == ["error"], result.report()
    assert "T" in got[0].detail


@needs_yosys
def test_harmless_uses_do_not_count(tmp_path):
    """Q5: a pattern with members and `default`, and `type(...)` in a declaration."""
    leaf = HEAD + (
        "  T x;\n  var type(x) w;\n  assign w = T'(a);\n  assign x = '{hi: w.hi, default: w.lo};\n"
        "  assign q = ^x;\nendmodule\n"
    )
    got, result = judge(tmp_path, {"leaf": leaf, "top": ONE}, ("leaf", *SAME))
    assert [r.status for r in got] == ["proved"], result.report()


@needs_yosys
def test_the_use_in_another_module_does_not_count(tmp_path):
    """Q5: `child` is not below `leaf`."""
    body = top(PAIR + "p_t;\n  logic s;\n  child #(.C(p_t)) c (.s(s));")
    got, result = judge(tmp_path, {"child": CHILD, "leaf": LEAF, "top": body}, ("leaf", *SAME))
    assert [r.status for r in got] == ["proved"], result.report()


@needs_yosys
@pytest.mark.parametrize(
    ("edit", "status"),
    [(SAME, "proved"), (only("K == 3"), "refuted"), (only("x.first() == 1"), "refuted")],
    ids=["harmless", "the-label-of-the-module", "the-label-of-the-type"],
)
def test_the_labels_of_an_enum_stay_out_of_the_module(tmp_path, edit, status):
    """Q6: in the module `K` is 3."""
    leaf = "typedef enum logic [1:0] {K = 2'd3} other_t;\n" + LEAF
    got, result = judge(tmp_path, {"leaf": leaf, "top": top(ENUM)}, ("leaf", *edit))
    assert [r.status for r in got] == [status], result.report()


@needs_yosys
@pytest.mark.parametrize(
    ("leaf", "types"),
    [
        (HEAD + "  T x;\n  assign x.f = a[0];\n  assign q = x.f;\nendmodule\n", "typedef struct {logic f;} p_t;"),
        (LEAF, "typedef union tagged packed {logic [2:0] m; logic [2:0] n;} p_t;"),
        (LEAF, "typedef struct packed {logic [2:0] \\a+b ;} p_t;"),
    ],
    ids=["unpacked", "tagged-union", "escaped-name"],
)
def test_a_type_that_cannot_be_written_is_an_error(tmp_path, leaf, types):
    """Q7."""
    old = OLD if OLD.decode() in leaf else b"assign q = x.f;"
    new = old.replace(b";", b" & 1'b1;")
    got, result = judge(tmp_path, {"leaf": leaf, "top": top(types)}, ("leaf", old, new))
    assert [r.status for r in got] == ["error"], result.report()
    assert "T" in got[0].detail, got[0].detail


@needs_yosys
def test_one_type_for_two_parameters_stays_one_type(tmp_path):
    """Q8: the assignment of an enum to another enum type is an error of the language."""
    leaf = (
        "module leaf #(parameter type T = logic, parameter type U = logic) (input logic [3:0] a, output logic q);\n"
        "  T x;\n  U u;\n  assign u = U'(a[1:0]);\n  assign x = u;\n  assign q = ^x;\nendmodule\n"
    )
    files = {"leaf": leaf, "top": top(ENUM, ".T(p_t), .U(p_t)")}
    got, result = judge(tmp_path, files, ("leaf", *SAME))
    assert [r.status for r in got] == ["proved"], result.report()


ARRAYS = "package pkg;\n  typedef logic signed [1:0] s_t;\n  typedef s_t [1:0] v_t;\nendpackage\n"
SIGNED = "logic signed [1:0][1:0]"


@needs_yosys
@pytest.mark.parametrize(
    ("default", "instance", "condition"),
    [(SIGNED, "pkg::v_t", "x[1] < 0"), ("pkg::v_t", SIGNED, "x < 0")],
    ids=["the-element-is-signed", "the-array-is-signed"],
)
def test_the_sign_of_an_array_is_part_of_the_default(tmp_path, default, instance, condition):
    """Q9: wrong "proved" before #225. The condition can be true at the instance and never at the default."""
    leaf = LEAF.replace("type T = logic)", f"type T = {default})")
    got, result = judge(
        tmp_path, {"pkg": ARRAYS, "leaf": leaf, "top": top("", f".T({instance})")}, ("leaf", *only(condition))
    )
    assert got and all(r.status != "proved" for r in got), result.report()
    assert not result.ok


@needs_yosys
@pytest.mark.parametrize(
    ("types", "condition"),
    [
        ("typedef logic signed [1:0] s_t;\n  typedef struct packed {s_t [1:0] f;} p_t;", "x.f[1] < 0"),
        ("typedef struct packed {logic signed [1:0][1:0] f;} p_t;", "x.f < 0"),
    ],
    ids=["the-element-is-signed", "the-array-is-signed"],
)
def test_the_sign_of_an_array_is_written(tmp_path, types, condition):
    """Q9."""
    got, result = judge(tmp_path, {"leaf": LEAF, "top": top(types)}, ("leaf", *only(condition)))
    assert [r.status for r in got] == ["refuted"], result.report()


@needs_yosys
@pytest.mark.parametrize(
    ("edit", "status"), [(SAME, "proved"), (only("F::K == 1"), "refuted")], ids=["harmless", "real"]
)
def test_a_package_of_the_design_with_the_same_name_is_kept(tmp_path, monkeypatch, edit, status):
    """Q10: the names are read from a first run, then the design uses them for a package and for its file."""
    names: list[tuple[str, str]] = []
    real = equiv.check

    def spy(gold, gate, module, **kwargs):
        for p in gold.files:
            base = str(p).replace("\\", "/").rsplit("/", 1)[-1]
            if base not in ("leaf.sv", "top.sv"):
                names.append((base, Path(p).read_text(encoding="utf-8").split("package ", 1)[1].split(";")[0].strip()))
        return real(gold, gate, module, **kwargs)

    monkeypatch.setattr(equiv, "check", spy)
    judge(tmp_path / "first", {"leaf": LEAF, "top": ONE}, ("leaf", *SAME))
    monkeypatch.setattr(equiv, "check", real)
    ((file, package),) = names
    files = {
        file.removesuffix(".sv"): f"package {package};\n  localparam int K = 1;\nendpackage\n",
        "leaf": LEAF,
        "top": ONE,
    }
    old, new = edit
    got, result = judge(tmp_path / "second", files, ("leaf", old, new.replace(b"F::", package.encode() + b"::")))
    assert [r.status for r in got] == [status], result.report()
