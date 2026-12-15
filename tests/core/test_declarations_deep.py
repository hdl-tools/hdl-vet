"""The declarations inside a module compared at every level of their type (#217).

`declaration-changed` (#123) compares a text per net and variable: the printed canonical
type. That form names a typedef inside a type by its name only. A raw edit outside the
module that changes the member typedef `i_t` of a struct from `logic` to `bit` left the text
of a variable of that struct as it was. No change was reported and the sign-off passed,
reproduced on `main` at `e0f7fd6`:

    typedef logic [1:0] i_t;              // -> typedef bit [1:0] i_t;
    typedef struct packed {logic a; i_t m;} s_t;
    module top (...);  s_t x;  always_ff @(posedge clk) x <= d;  ...

    sign-off ok = True    changes = []

The same edit on a flat type (`typedef logic [2:0] s_t` -> `bit`) is a `declaration-changed`.
Yosys has no four-state value, so only this check can see it.

Rules
    D1  A declaration is compared at every level of its type: a member of a struct or union,
        an element of an array and the base of an enum. A change inside the type is a
        `declaration-changed`, as a change at the top is: two-state against four-state, signed
        against unsigned, a width inside.
    D2  The change names the declaration, and its texts tell the two sides apart: when the
        printed types are the same text, `after` says that the type differs inside.
    D3  A design whose types did not change reports no `declaration-changed`, also when each
        file declares a typedef of the same name and the same type.
    D4  The cost stays within the cost test of the declarations (`tests/perf`).
    D5  A port is compared by the type behind its name too, at every level (found in review;
        older than D1). A port is compared by its written type text, and a typedef name stays
        when the typedef changes: `typedef logic [2:0] s_t` -> `bit`, with `output s_t q`, gave
        sign-off ok with no change and no comparison. When the written texts agree but the
        types behind them differ, it is a `port-type-changed` whose `after` says so.
    D6  A port written as a concatenation of members (`.q({qa, qb})`) is compared member by
        member (second review; older than D5). Its type is the joined packed type, which stays
        four-state while one member is, and which loses the sign of each member.

STATED LIMIT
- A level of a type that the deep key cannot expand (a class, an associative array, an event)
  is compared by its kind only, so that such a declaration does not change on every run. A
  change inside such a level is seen only when the printed type changes. Hardware types do
  not have such a level.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from hdl_vet import equiv
from hdl_vet.ops import Vet
from hdl_vet.session import Session

WHY = "a raw edit of a typedef, for the test"


@pytest.fixture(autouse=True)
def no_yosys(monkeypatch):
    monkeypatch.setattr(equiv, "available", lambda: False)


def build(root: Path, files: dict[str, str]) -> tuple[Vet, Path]:
    (root / "rtl").mkdir(parents=True)
    for name, text in files.items():
        (root / "rtl" / f"{name}.sv").write_bytes(text.encode())
    fl = root / "design.f"
    fl.write_bytes("".join(f"rtl/{n}.sv\n" for n in files).encode())
    return Vet(Session(fl, top="top")), root / "rtl"


def replace(vet: Vet, path: Path, old: bytes, new: bytes) -> None:
    data = vet.text(path)
    at = data.index(old)
    vet.splice(path, at, at + len(old), new, old=old, waiver=WHY)


def declared(result) -> list[tuple[str, str, str | None, str | None]]:
    return [(c.path, c.name, c.before, c.after) for c in result.changes if c.kind == "declaration-changed"]


BODY = (
    "module top (input logic clk, input logic [2:0] d, output logic [2:0] q);\n"
    "  s_t x;\n  always_ff @(posedge clk) x <= d;\n  assign q = x;\nendmodule\n"
)
STRUCT = "typedef logic [1:0] i_t;\ntypedef struct packed {logic a; i_t m;} s_t;\n" + BODY
ARRAY = "typedef logic [0:0] i_t;\ntypedef struct packed {logic a; i_t [1:0] m;} s_t;\n" + BODY
ENUM = "typedef enum logic [1:0] {A, B} i_t;\ntypedef struct packed {logic a; i_t m;} s_t;\n" + BODY

INSIDE = {
    "member-two-state": (STRUCT, b"typedef logic [1:0] i_t;", b"typedef bit [1:0] i_t;"),
    "member-signed": (STRUCT, b"typedef logic [1:0] i_t;", b"typedef logic signed [1:0] i_t;"),
    "element-two-state": (ARRAY, b"typedef logic [0:0] i_t;", b"typedef bit [0:0] i_t;"),
    "enum-base-two-state": (ENUM, b"enum logic [1:0]", b"enum bit [1:0]"),
}


@pytest.mark.parametrize("case", list(INSIDE))
def test_a_change_inside_a_declared_type_is_reported(tmp_path, case):
    """D1."""
    text, old, new = INSIDE[case]
    vet, rtl = build(tmp_path, {"top": text})
    replace(vet, rtl / "top.sv", old, new)
    r = vet.finish()
    got = declared(r)
    assert [(p, n) for p, n, _, _ in got] == [("top", "x")], r.report()
    assert not r.ok


def test_the_change_tells_the_two_sides_apart(tmp_path):
    """D2: both sides print `struct packed{logic a;i_t m;}s`."""
    vet, rtl = build(tmp_path, {"top": STRUCT})
    replace(vet, rtl / "top.sv", b"typedef logic [1:0] i_t;", b"typedef bit [1:0] i_t;")
    [(_, _, before, after)] = declared(vet.finish())
    assert before != after and "inside" in (after or ""), (before, after)


def test_an_unchanged_type_is_no_change(tmp_path):
    """D3: a comment edit outside the module; a second file declares the same `i_t` again."""
    other = (
        "typedef logic [1:0] i_t;\nmodule leaf (input logic a, output logic y);\n"
        "  i_t z;\n  assign z = {a, a};\n  assign y = z[0];\nendmodule\n"
    )
    vet, rtl = build(tmp_path, {"top": STRUCT, "leaf": other})
    replace(vet, rtl / "top.sv", b"typedef logic [1:0] i_t;", b"typedef logic [1:0] i_t; // same")
    r = vet.finish()
    assert declared(r) == [], r.report()


PORT_BODY = (
    "module top (input logic clk, input logic [2:0] d, output s_t q);\n  always_ff @(posedge clk) q <= d;\nendmodule\n"
)
CHILD = (
    "module leaf (input logic clk, input logic [2:0] d, output s_t q);\n"
    "  always_ff @(posedge clk) q <= d;\nendmodule\n"
    "module top (input logic clk, input logic [2:0] d, output logic [2:0] y);\n"
    "  leaf u (.clk(clk), .d(d), .q(y));\nendmodule\n"
)
PORTS = {
    "flat-top": (
        "typedef logic [2:0] s_t;\n" + PORT_BODY,
        b"typedef logic [2:0] s_t;",
        b"typedef bit [2:0] s_t;",
        "top",
    ),
    "inside-top": (
        "typedef logic [1:0] i_t;\ntypedef struct packed {logic a; i_t m;} s_t;\n" + PORT_BODY,
        b"typedef logic [1:0] i_t;",
        b"typedef bit [1:0] i_t;",
        "top",
    ),
    "flat-child": (
        "typedef logic [2:0] s_t;\n" + CHILD,
        b"typedef logic [2:0] s_t;",
        b"typedef bit [2:0] s_t;",
        "top.u",
    ),
    "signed-child": (
        "typedef logic [2:0] s_t;\n" + CHILD,
        b"typedef logic [2:0] s_t;",
        b"typedef logic signed [2:0] s_t;",
        "top.u",
    ),
}


@pytest.mark.parametrize("case", list(PORTS))
def test_a_port_is_compared_by_the_type_behind_its_name(tmp_path, case):
    """D5."""
    text, old, new, path = PORTS[case]
    vet, rtl = build(tmp_path, {"top": text})
    replace(vet, rtl / "top.sv", old, new)
    r = vet.finish()
    got = [(c.path, c.name, c.before, c.after) for c in r.changes if c.kind == "port-type-changed"]
    assert [(p, n) for p, n, _, _ in got] == [(path, "q")], r.report()
    [(_, _, before, after)] = got
    assert before != after, (before, after)
    assert not r.ok


def test_a_port_whose_type_did_not_change_is_no_change(tmp_path):
    """D5, D3: a comment edit beside the typedef of a port."""
    vet, rtl = build(tmp_path, {"top": "typedef logic [2:0] s_t;\n" + CHILD})
    replace(vet, rtl / "top.sv", b"typedef logic [2:0] s_t;", b"typedef logic [2:0] s_t; // same")
    r = vet.finish()
    assert [c for c in r.changes if c.kind.startswith("port")] == [], r.report()


MULTI = (
    "module leaf (.clk(c), .d(dd), .q({qa, qb}));\n"
    "  input logic c;\n  input logic [2:0] dd;\n  output s_t qa;\n  output logic qb;\n"
    "  always_ff @(posedge c) begin qa <= dd[1:0]; qb <= dd[2]; end\nendmodule\n"
    "module top (input logic clk, input logic [2:0] d, output logic [2:0] y);\n"
    "  leaf u (.clk(clk), .d(d), .q(y));\nendmodule\n"
)
MULTI_CASES = {
    "typedef-two-state": ("typedef logic [1:0] s_t;\n" + MULTI, b"typedef logic [1:0] s_t;", b"typedef bit [1:0] s_t;"),
    "typedef-signed": (
        "typedef logic [1:0] s_t;\n" + MULTI,
        b"typedef logic [1:0] s_t;",
        b"typedef logic signed [1:0] s_t;",
    ),
    "written-two-state": (
        "typedef logic [1:0] s_t;\n" + MULTI,
        b"  output logic qb;",
        b"  output bit qb;",
    ),
}


@pytest.mark.parametrize("case", list(MULTI_CASES))
def test_a_port_of_members_is_compared_member_by_member(tmp_path, case):
    """D6: one member of `q` changes; the other stays four-state."""
    text, old, new = MULTI_CASES[case]
    vet, rtl = build(tmp_path, {"top": text})
    replace(vet, rtl / "top.sv", old, new)
    r = vet.finish()
    got = [(c.path, c.name) for c in r.changes if c.kind == "port-type-changed"]
    assert got == [("top.u", "q")], r.report()
    assert not r.ok
