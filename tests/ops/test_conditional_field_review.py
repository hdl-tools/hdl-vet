"""A field of one configuration that an expression reaches: what the review found (issue #178).

The review took the build of rules D36 to D41 (test_conditional_field.py), without Yosys. Each
wrong acceptance was checked by a load of the edited text without the define. It found four
wrong acceptances, four wrong refusals and one crash.

RULES

D42 Every assignment pattern counts, not only one with names as keys. A pattern with values in
    order (`s_t'{x, y}`) or with a count (`s_t'{2{x}}`) writes every field of its struct too.
    The fields of a struct inside the struct and of the elements of an array count with it.
    A pattern whose only key is `default` writes no field by name and is taken as before.
D43 Each member access that needs the compiler, and each assignment pattern, is bound by
    itself, so that its place in the text hides nothing: inside a `type(...)` operator, in the
    width of a cast (`(spkg::PS.b + 1)'(x)`), in a text that is a type.
D44 The compiler is asked for the size of the part (`$bits`), so the kind of its value does not
    matter: a struct that is not packed is bound as any other.
D45 The probe is the instance that the adapter made, inside the module of the call, and no
    other instance of that name. A module whose name must be escaped (`\\core-x `) is bound as
    any other. When the probe is not found, the call is refused (rule D39).
D46 A field is judged by the place of its own declaration only. An import that stands inside
    a directive does not make the fields of a struct of that package conditional: the names
    that the import brings are judged by rule D12.
D47 No text makes the call raise something else than a refusal.
D48 (second review) A path of names that the module cannot follow from its own body goes to the
    compiler too: a path that starts at the top (`top.u_core.s.b`), at `$root`, or at the name
    of an instance above the module. The path check of D16 finds nothing for it.
D49 (second review) The body of a `let` is bound for the arguments of each call, so
    `let lb(x) = x.b;` compiles in both configurations until a call of it is written with a
    struct of one configuration. A text that calls a `let` whose body holds a member access,
    an assignment pattern, or a call of another such `let`, is refused as one that cannot be
    typed. A `let` without any of these is taken as before (rule M3 of
    test_logic_ops_review.py).
D50 (second review) A part is given to the compiler as it is written: the space that ends an
    escaped name (`(o).\\inner .b`) belongs to it.
D51 (third review) Every member access in a part counts, wherever it stands in what the compiler
    made of the part: at its root, under a select (`spkg::PW.w[0]`), and each step of a path
    (`top.u_core.o2.inner.a` counts `inner` and `a`).
D52 (third review) The body of a method of a class with parameters is bound for the types of
    the call. A text that names such a class is refused as one that cannot be typed.
D53 (third review) A path whose head nothing declares is refused with the name of the path. The
    message does not speak of a field or of a `let`.
D54 (fourth review) A field that has the name of the variable it belongs to (`v.v`) is a field.
    The path check of D16 asked the compiler for `v.v`, got the variable `v`, and took it for
    the field because the names are the same.
D55 (fourth review) A path that goes to the compiler (D48) can end at a signal that only one
    configuration declares (`top.u_core.cv`). Every name that the compiler found for a part is
    judged by the place of its declaration, not only the fields.
D56 (fifth review) A dotted path that the path check of D16 cannot follow to its last step goes
    to the compiler. `ls.b` with `let ls = s;` stops at the `let`, which has no type and is no
    scope. The check judged nothing and took the text.
D57 (fifth review) The step behind a value is a field of the type of that value. It is not what
    the compiler gives for the whole path: for `x2.m.x2` that is the variable `x2`, which has
    the name of the last step.
D58 (fifth review) Every step of a hierarchical path that the compiler bound is judged by the
    place of its declaration: the instances and the blocks on the way, not only the end.

STATED LIMITS

From the sixth review, with 12500 generated texts. Each wrong acceptance here is one that
`main` has too.
- WRONG ACCEPTANCE. A path from above the module that goes through an interface port, where
  only one configuration declares the port (`top.u_m.p.l`). The compiler gives the path of the
  interface instance, and the port is not a step of it. A test pins that.
- WRONG ACCEPTANCE. A text whose names all stand outside a directive, where a value of one
  configuration decides that a thing exists: `gl[1].v` for a generate loop with a length of
  one configuration. A test pins that.
- WRONG ACCEPTANCE, not pinned. A module with a type parameter, placed with two struct types
  that are equal field for field in the loaded configuration. The compiler makes one body
  for both, and only the type of that body is judged (`tv.b`).
- WRONG REFUSAL, not pinned. A call of a function by a path from above (`top.u_x.fx()`). A
  signal of a module that each configuration defines in its own branch. A built-in method on
  an array of structs (`sq.size()`). A key of a pattern that has the name of a signal of one
  configuration. An escaped name of a block with a dot in it.

- A text that reads no field and depends on the size of a struct with a field of one
  configuration is taken: `($bits(spkg::s_t) - 1)'(x)` is a cast to no bits at all in the other
  configuration. A test pins that.
- A typed pattern whose only key is a type (`spkg::s_t'{logic: '0}`) writes no field by name
  and is refused all the same (D42).

- An assignment pattern without a type before it (`'{a: x, c: y}`) takes its type from the
  place where it is written, and the probe does not have that place. It is refused, unless its
  only key is `default`. The script can write the type: `spkg::k_t'{a: x, c: y}`. Such a call
  was accepted before this part.
- A name that nothing declares is no error in the connection of a `bind`: the compiler makes
  a net of it. So an undeclared name as the argument of a call (`spkg::f(nope).a`) does not make
  the text one that cannot be typed. The field is still typed, and the sign-off reports the name.
- D49 refuses the call of a `let` whose body reads a field, also a field of every configuration.
- D52 refuses every text that names a class with parameters, also for types of every
  configuration. The last test pins that.
- A module that is an interface, and a module that only a `bind` of the design places, cannot
  hold the probe. Every text there that needs the compiler is refused (rule D39).
- Not attacked by the review: `ifndef`, `elsif`, an include or a macro that holds the directive
  (the place test is the one of D11 to D14), unions, classes, a struct type that differs
  between the instances of a module, `insert_cell_on_net`, the port map of `replace_module`.
- Found in older code, not part of this change: a text with 2000 terms in one expression makes
  the compiler binding run out of stack when the design is loaded again. Issue #193.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from hdl_vet import equiv
from hdl_vet.ops import Vet, VetError
from hdl_vet.session import Session
from override_design import CORE, FILES, TOP, Design, statuses

WHY = "covered by the test tb_core"
FLOATING = "  logic       floating;\n"
SPKG = (
    "package spkg;\n"
    "  typedef struct packed {\n    logic a;\n`ifdef E\n    logic b;\n`endif\n  } s_t;\n"
    "  typedef struct packed {\n    logic a;\n    logic c;\n  } k_t;\n"
    "  typedef s_t [1:0] sa_t;\n"
    "  typedef struct packed {\n    s_t inner;\n    logic z;\n  } o_t;\n"
    "  typedef struct {\n    k_t inner;\n    logic z;\n  } u_t;\n"
    "  localparam s_t PS = '0;\n"
    "  localparam k_t PK = '0;\n"
    "endpackage\n"
)
VARS = (
    "  spkg::s_t s;\n  spkg::k_t k;\n  spkg::sa_t arr;\n  spkg::u_t uo;\n  spkg::k_t uk;\n"
    "  assign s = '0;\n  assign k = '0;\n  assign arr = '0;\n  assign uo = '{default: '0};\n"
)


@pytest.fixture(autouse=True)
def no_yosys(monkeypatch):
    monkeypatch.setattr(equiv, "available", lambda: False)


def design(tmp_path: Path, extra: str = "", **other: str) -> Design:
    core = CORE.replace(FLOATING, FLOATING + extra + VARS)
    made = Design(tmp_path / "design", {"spkg": SPKG, **FILES, "core": core, **other})
    made.filelist.write_bytes(b"+define+E\n" + made.filelist.read_bytes())
    return made


def assign(expr: str, target: str = "floating"):
    return lambda vet: vet.module("core").add_assign(target, expr, waiver=WHY)


def refused(made: Design, call, op: str = "add_assign", module: str = "core") -> str:
    vet = Vet(Session(made.filelist, top="top"))
    with pytest.raises(VetError) as caught:
        call(vet)
    message = str(caught.value)
    assert message.startswith(f"{op} {module}"), message
    assert "configuration" in message, message
    assert made.changed(vet) == set()
    return message


def taken(made: Design, call, op: str = "add_assign") -> None:
    vet = Vet(Session(made.filelist, top="top"))
    call(vet)
    assert [(done, status) for done, _, status in statuses(vet)] == [(op, "applied")]


# --- D42 --------------------------------------------------------------------------------------------

PATTERNS = [
    "spkg::s_t'{1'b0, 1'b1} == s",
    "spkg::s_t'{2{1'b0}} == s",
    "spkg::sa_t'{spkg::s_t'{1'b0, 1'b1}, '0} == arr",
    "spkg::sa_t'{0: spkg::PS, default: '0} == arr",
    "spkg::o_t'{inner: '0, z: 1'b0} == '0",
    "spkg::sa_t'{default: spkg::s_t'{1'b0, 1'b1}} == arr",
]


@pytest.mark.parametrize("expr", PATTERNS)
def test_a_pattern_that_writes_a_field_of_one_configuration_is_refused(tmp_path, expr):
    """The review saw each of the first three accepted: `WrongNumberAssignmentPatterns` without `E`."""
    assert "`ifdef E" in refused(design(tmp_path), assign(expr))


@pytest.mark.parametrize(
    "expr",
    [
        "spkg::k_t'{1'b0, 1'b1} == k",
        "spkg::k_t'{2{1'b0}} == k",
        "spkg::s_t'{default: 1'b0} == s",
        "spkg::k_t'{a: en_i[0], c: en_i[1]} == k",
    ],
)
def test_a_pattern_for_a_struct_of_every_configuration_is_taken(tmp_path, expr):
    taken(design(tmp_path), assign(expr))


def test_a_pattern_whose_only_key_is_default_is_taken_without_a_type(tmp_path):
    taken(design(tmp_path), assign("'{default: '0}", "uk"))


# --- D43 --------------------------------------------------------------------------------------------

HIDDEN = [
    "type((s).b)'(en_i[0])",
    "$bits(type((s).b)) == 1",
    "$bits(type(spkg::PS.b)) == 1",
    "(spkg::PS.b + 1)'(en_i) == 2'b0",
]


@pytest.mark.parametrize("expr", HIDDEN)
def test_a_field_inside_a_type_operator_or_the_width_of_a_cast_is_refused(tmp_path, expr):
    """The review saw each accepted: `UnknownMember` without `E`."""
    message = refused(design(tmp_path), assign(expr))
    assert "'b'" in message and "`ifdef E" in message, message


def test_a_width_with_such_a_field_is_refused(tmp_path):
    call = lambda vet: vet.module("core").add_wire("nw", width="$bits(type(spkg::PS.b))")  # noqa: E731
    assert "`ifdef E" in refused(design(tmp_path), call, "add_wire")


@pytest.mark.parametrize("text", ["type((k).c)", "logic [$bits(spkg::PK.c)-1:0]"])
def test_a_type_text_with_a_field_of_every_configuration_is_taken(tmp_path, text):
    """The review saw each refused: a type cannot be the connection of a port."""
    taken(design(tmp_path), lambda vet: vet.module("core").add_wire("nw", type=text), "add_wire")


def test_a_type_text_with_a_field_of_one_configuration_is_refused(tmp_path):
    call = lambda vet: vet.module("core").add_wire("nw", type="type((s).b)")  # noqa: E731
    assert "`ifdef E" in refused(design(tmp_path), call, "add_wire")


@pytest.mark.parametrize(
    "expr", ["$bits(type((k).c)) == 1", "(spkg::PK.c + 1)'(en_i) == 2'b0", "type((k).c)'(en_i[0])"]
)
def test_such_a_text_with_a_field_of_every_configuration_is_taken(tmp_path, expr):
    taken(design(tmp_path), assign(expr))


# --- D44 --------------------------------------------------------------------------------------------


def test_a_part_of_a_struct_that_is_not_packed_is_taken(tmp_path):
    """The review saw it refused: the port of the probe was a `logic`."""
    taken(design(tmp_path), assign("(uo).inner", "uk"))


# --- D45 --------------------------------------------------------------------------------------------

ESCAPED = CORE.replace("module core (", "module \\core-x  (", 1)
ESCAPED_TOP = TOP.replace("core u_core", "\\core-x  u_core")
STRAY = "module dummy (input logic p);\nendmodule\n"


def escaped(tmp_path: Path, stray: bool) -> Design:
    core = ESCAPED.replace(FLOATING, FLOATING + VARS)
    top = ESCAPED_TOP.replace("endmodule", "  dummy _hv_p (.p(1'b0));\nendmodule") if stray else ESCAPED_TOP
    assert top != TOP and core != CORE
    made = Design(tmp_path / "design", {"spkg": SPKG, "dummy": STRAY, **FILES, "core": core, "top": top})
    made.filelist.write_bytes(b"+define+E\n" + made.filelist.read_bytes())
    return made


def named(expr: str):
    return lambda vet: vet.module("core-x").add_assign("floating", expr, waiver=WHY)


@pytest.mark.parametrize("stray", [False, True], ids=["alone", "beside-an-instance-of-the-probe-name"])
def test_a_field_of_one_configuration_in_a_module_with_an_escaped_name_is_refused(tmp_path, stray):
    """The review saw it accepted beside `dummy _hv_p` in `top`: that instance stood in for the probe."""
    message = refused(escaped(tmp_path, stray), named("(s).b"), module="core-x")
    assert "`ifdef E" in message, message


@pytest.mark.parametrize("stray", [False, True], ids=["alone", "beside-an-instance-of-the-probe-name"])
def test_a_field_of_every_configuration_in_such_a_module_is_taken(tmp_path, stray):
    """The review saw it refused: the `bind` did not parse."""
    taken(escaped(tmp_path, stray), named("(k).c"))


# --- D46 --------------------------------------------------------------------------------------------


@pytest.mark.parametrize("expr", ["(k).c", "spkg::PK.c"])
def test_an_import_inside_a_directive_does_not_make_a_field_conditional(tmp_path, expr):
    """The review saw `'c' is declared inside `ifdef E`. `spkg::PK.c` was taken before this part."""
    taken(design(tmp_path, "`ifdef E\n  import spkg::*;\n`endif\n"), assign(expr))


# --- D47 --------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "expr",
    [
        "spkg::sa_t'{IDX: spkg::PK, default: '0} == arr",
        "spkg::sa_t'{0: spkg::s_t'{a: 1'b0, b: 1'b1}, default: '0} == arr",
    ],
)
def test_a_pattern_for_an_array_raises_nothing_else_than_a_refusal(tmp_path, expr):
    """The review saw `TypeError: 'PackedArrayType' object is not iterable`."""
    made = design(tmp_path, "  localparam int IDX = 0;\n")
    vet = Vet(Session(made.filelist, top="top"))
    with pytest.raises(VetError):
        assign(expr)(vet)


# --- the stated limit -------------------------------------------------------------------------------


def test_a_pattern_without_a_type_is_refused(tmp_path):
    """Stated limit: the text is valid, and every configuration has the fields `a` and `c`."""
    message = refused(design(tmp_path), assign("'{a: en_i[0], c: en_i[1]}", "uk"))
    assert "cannot be typed" in message, message


# --- D48, D49, D50: what the second review found ----------------------------------------------------

UPWARD = ["$root.top.u_core.s.b", "top.u_core.s.b", "u_core.s.b", "u_core.arr[0].b", "top.u_core.o.inner.b"]
O_VAR = "  spkg::o_t o;\n  assign o = '0;\n"


@pytest.mark.parametrize("expr", UPWARD)
def test_a_field_behind_a_path_that_starts_above_the_module_is_refused(tmp_path, expr):
    """The review saw each accepted: the path check of D16 cannot find `top` from inside `core`."""
    message = refused(design(tmp_path, O_VAR), assign(expr))
    assert "'b'" in message and "`ifdef E" in message, message


@pytest.mark.parametrize("expr", ["top.u_core.k.c", "u_core.s.a", "$root.top.u_core.k.c"])
def test_such_a_path_to_a_field_of_every_configuration_is_taken(tmp_path, expr):
    taken(design(tmp_path, O_VAR), assign(expr))


@pytest.mark.parametrize(("let", "call"), [("let lb(x) = x.b;", "lb(s)"), ("let lb(x) = x.b;", "lb((s))")])
def test_a_call_of_a_let_is_refused(tmp_path, let, call):
    """The review saw it accepted: the body of a `let` is bound where it is used, and it reads `b`."""
    refused(design(tmp_path, f"  {let}\n"), assign(call))


@pytest.mark.parametrize(("let", "call"), [("let lp(x) = x & en_i[0];", "lp(en_i[1])"), ("let l0 = en_i[0];", "l0")])
def test_a_let_that_reads_no_field_is_taken(tmp_path, let, call):
    """The full run of the build of D49 failed three tests of rule M3: every `let` was refused."""
    taken(design(tmp_path, f"  {let}\n"), assign(call))


def test_a_let_that_calls_a_let_that_reads_a_field_is_refused(tmp_path):
    lets = "  let lb(x) = x.b;\n  let outer(x) = lb(x);\n"
    refused(design(tmp_path, lets), assign("outer(s)"))


def test_a_call_of_a_let_of_a_package_is_refused(tmp_path):
    spkg = SPKG.replace("endpackage", "  let lb(x) = x.b;\nendpackage")
    refused(design(tmp_path, spkg=spkg), assign("spkg::lb(s)"))


def test_a_part_that_ends_in_an_escaped_name_is_bound(tmp_path):
    """The review saw `cannot be typed`: the space that ends `\\inner ` was cut off."""
    message = refused(design(tmp_path, O_VAR), assign("(o).\\inner .b"))
    assert "`ifdef E" in message, message
    taken(design(tmp_path / "second", O_VAR), assign("(o).\\inner .a"))
    taken(design(tmp_path / "third", O_VAR), assign("(k).\\c "))


# --- the stated limits of the second review ---------------------------------------------------------


def test_a_let_that_reads_a_field_of_every_configuration_is_refused_too(tmp_path):
    """Stated limit of D49."""
    message = refused(design(tmp_path, "  let lc(x) = x.c;\n"), assign("lc(k)"))
    assert "cannot be typed" in message, message


# --- D51, D52, D53: what the third review found -----------------------------------------------------

MORE = (
    "  typedef struct packed {\n    logic a;\n`ifdef E\n    logic [1:0] w;\n`endif\n  } w_t;\n"
    "  typedef struct packed {\n`ifdef E\n    k_t inner;\n`endif\n    logic z;\n  } o2_t;\n"
    "  typedef struct packed {\n    logic a;\n    logic b;\n  } full_t;\n"
    "  localparam w_t PW = '0;\n"
    "  localparam w_t [1:0] PA2 = '0;\n"
    "  class C #(type T = full_t);\n"
    "    static function logic g(T x);\n      return x.b;\n    endfunction\n"
    "  endclass\n"
)
SPKG2 = SPKG.replace("endpackage", MORE + "endpackage")
MORE_VARS = (
    "  spkg::w_t ww;\n  spkg::w_t [1:0] wa;\n  spkg::o2_t o2;\n"
    "  assign ww = '0;\n  assign wa = '0;\n  assign o2 = '0;\n"
)


def more(tmp_path: Path) -> Design:
    return design(tmp_path, MORE_VARS, spkg=SPKG2)


SELECTED = [
    "spkg::PW.w[0]",
    "spkg::PW.w[1:0] == 2'b0",
    "spkg::PA2[0].w[0]",
    "top.u_core.ww.w[0]",
    "top.u_core.ww.w[1:0] == 2'b0",
    "u_core.wa[0].w[0]",
    "$bits(type(spkg::PW.w[0])) == 1",
]


@pytest.mark.parametrize("expr", SELECTED)
def test_a_select_behind_the_field_hides_nothing(tmp_path, expr):
    """The review saw each accepted: only a member access at the root of a part was counted."""
    message = refused(more(tmp_path), assign(expr))
    assert "'w'" in message and "`ifdef E" in message, message


def test_a_width_with_a_select_behind_the_field_is_refused(tmp_path):
    call = lambda vet: vet.module("core").add_wire("nw", width="$bits(spkg::PW.w[1:0])")  # noqa: E731
    assert "`ifdef E" in refused(more(tmp_path), call, "add_wire")


@pytest.mark.parametrize("expr", ["top.u_core.o2.inner.a", "$root.top.u_core.o2.inner.a", "u_core.o2.inner.a"])
def test_a_member_in_the_middle_of_a_path_counts(tmp_path, expr):
    """The review saw each accepted: only the last member of the path was counted."""
    message = refused(more(tmp_path), assign(expr))
    assert "'inner'" in message and "`ifdef E" in message, message


@pytest.mark.parametrize(
    "expr", ["spkg::PW.a", "top.u_core.ww.a", "top.u_core.o2.z", "spkg::PA2[0].a", "u_core.wa[1].a"]
)
def test_such_texts_with_fields_of_every_configuration_are_taken(tmp_path, expr):
    taken(more(tmp_path), assign(expr))


def test_a_method_of_a_class_with_parameters_is_refused(tmp_path):
    """The review saw it accepted: the body is bound for `T = s_t` when the call is written."""
    message = refused(more(tmp_path), assign("spkg::C#(spkg::s_t)::g(s)"))
    assert "cannot be typed" in message, message


def test_a_path_whose_head_nothing_declares_is_refused_with_its_name(tmp_path):
    """The review saw a message about a field and a `let`. There is neither."""
    message = refused(more(tmp_path), assign("nope.x"))
    assert "nope" in message and "let" not in message, message


# --- the stated limit of the third review -----------------------------------------------------------


def test_a_method_of_such_a_class_for_a_struct_of_every_configuration_is_refused_too(tmp_path):
    """Stated limit of D52."""
    message = refused(more(tmp_path), assign("spkg::C#(spkg::full_t)::g(2'b00)"))
    assert "cannot be typed" in message, message


# --- D54, D55: what the fourth review found, with 6800 generated texts ------------------------------

SAME = "  typedef struct packed {\n    logic a;\n`ifdef E\n    logic v;\n`endif\n  } v_t;\n  v_t v;\n  assign v = '0;\n"
ONE = "`ifdef E\n  logic cv;\n  assign cv = 1'b0;\n`endif\n"


@pytest.mark.parametrize("expr", ["v.v", "{2{v.v}} == 2'b0", "en_i[v.v]"])
def test_a_field_with_the_name_of_its_variable_is_refused(tmp_path, expr):
    """The review saw it accepted: the path check took the variable `v` for the field `v`."""
    message = refused(design(tmp_path, SAME), assign(expr))
    assert "'v'" in message and "`ifdef E" in message, message


def test_the_other_field_of_such_a_variable_is_taken(tmp_path):
    taken(design(tmp_path, SAME), assign("v.a"))


@pytest.mark.parametrize("expr", ["u_core.cv", "top.u_core.cv", "$root.top.u_core.cv", "(top.u_core.cv)"])
def test_a_name_of_one_configuration_behind_a_path_from_above_is_refused(tmp_path, expr):
    """The review saw each accepted: `CouldNotResolveHierarchicalPath` without `E`."""
    message = refused(design(tmp_path, ONE), assign(expr))
    assert "'cv'" in message and "`ifdef E" in message, message


@pytest.mark.parametrize("expr", ["top.u_core.cnt[0]", "u_core.seen", "$root.top.u_core.irq_raw"])
def test_a_name_of_every_configuration_behind_such_a_path_is_taken(tmp_path, expr):
    taken(design(tmp_path, ONE), assign(expr))


# --- the stated limits of the fourth review ---------------------------------------------------------


def test_a_pattern_with_a_type_as_its_only_key_is_refused(tmp_path):
    """Stated limit of D42: the text compiles in both configurations."""
    assert "`ifdef E" in refused(design(tmp_path), assign("spkg::s_t'{logic: 1'b0} == s"))


def test_a_text_that_depends_on_the_size_of_a_struct_is_taken(tmp_path):
    """Stated limit: without `E` the struct has one bit, and the cast to zero bits does not compile."""
    taken(design(tmp_path), assign("($bits(spkg::s_t) - 1)'(en_i[0])"))


# --- D56, D57, D58: what the fifth review found, with 6000 generated texts --------------------------

LETS = "  spkg::s_t s2;\n  spkg::k_t k2;\n  assign s2 = '0;\n  assign k2 = '0;\n  let ls = s2;\n  let lk = k2;\n"
NEST = (
    "  typedef struct packed {\n    logic a;\n`ifdef E\n    logic x2;\n`endif\n  } ix_t;\n"
    "  typedef struct packed {\n    ix_t m;\n    logic z;\n  } ox_t;\n"
)
X2 = "  spkg::ox_t x2;\n  assign x2 = '0;\n"
INST = (
    "`ifdef E\n  logic rst_cv_n;\n"
    "  rst_sync #(.STAGES(2)) u_cv (.clk_i(clk_i), .rst_ni(rst_ni), .rst_no(rst_cv_n));\n`endif\n"
)


@pytest.mark.parametrize("expr", ["ls.b", "$bits(ls.b) == 1", "en_i[ls.b]"])
def test_a_field_behind_the_name_of_a_let_is_refused(tmp_path, expr):
    """The review saw it accepted: the path check stopped at the `let` and judged nothing."""
    message = refused(design(tmp_path, LETS), assign(expr))
    assert "'b'" in message and "`ifdef E" in message, message


def test_a_field_of_every_configuration_behind_the_name_of_a_let_is_taken(tmp_path):
    taken(design(tmp_path, LETS), assign("lk.c"))


@pytest.mark.parametrize("expr", ["x2.m.x2", "$bits(x2.m.x2) == 1"])
def test_a_later_step_with_the_name_of_the_variable_is_a_field(tmp_path, expr):
    """The review saw it accepted: the lookup of the whole path gave the variable `x2` again."""
    made = design(tmp_path, X2, spkg=SPKG.replace("endpackage", NEST + "endpackage"))
    message = refused(made, assign(expr))
    assert "'x2'" in message and "`ifdef E" in message, message


def test_the_other_field_behind_such_a_step_is_taken(tmp_path):
    made = design(tmp_path, X2, spkg=SPKG.replace("endpackage", NEST + "endpackage"))
    taken(made, assign("x2.m.a"))


@pytest.mark.parametrize("expr", ["top.u_core.u_cv.rst_no", "u_core.u_cv.rst_no", "$root.top.u_core.u_cv.clk_i"])
def test_an_instance_of_one_configuration_in_a_path_from_above_is_refused(tmp_path, expr):
    """The review saw each accepted: only the signal at the end of the path was judged."""
    message = refused(design(tmp_path, INST), assign(expr))
    assert "'u_cv'" in message and "`ifdef E" in message, message


@pytest.mark.parametrize("expr", ["top.u_core.u_sync.rst_no", "u_core.u_timer.irq_o"])
def test_an_instance_of_every_configuration_in_such_a_path_is_taken(tmp_path, expr):
    taken(design(tmp_path, INST), assign(expr))


# --- the stated limits of the sixth review ----------------------------------------------------------

LOOP = (
    "`ifdef E\n  localparam int NL = 2;\n`else\n  localparam int NL = 1;\n`endif\n"
    "  for (genvar i = 0; i < NL; i++) begin : gl\n    logic v;\n    assign v = 1'b0;\n  end\n"
)
IFC = "interface ifc;\n  logic l;\n  assign l = 1'b0;\nendinterface\n"
M = "module m (\n`ifdef E\n  ifc p,\n`endif\n  input logic clk\n);\nendmodule\n"
TOP_M = TOP.replace(
    "endmodule",
    "  ifc i ();\n`ifdef E\n  m u_m (.p(i), .clk(clk_i));\n`else\n  m u_m (.clk(clk_i));\n`endif\nendmodule",
)


def test_a_block_of_a_loop_that_one_configuration_makes_longer_is_taken(tmp_path):
    """Stated limit: no name in `gl[1].v` stands inside a directive. Only the value `NL` does."""
    taken(design(tmp_path, LOOP), assign("gl[1].v"))


def test_a_path_from_above_through_a_port_of_one_configuration_is_taken(tmp_path):
    """Stated limit: the compiler gives the path of the interface, and the port `p` is not in it."""
    taken(design(tmp_path, ifc=IFC, m=M, top=TOP_M), assign("top.u_m.p.l"))
