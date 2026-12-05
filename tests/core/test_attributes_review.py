"""The attributes of a design at sign-off (#122): what the review found.

The review took the build of rules A1 to A5 (test_attributes.py), without Yosys. It found five wrong
oks and two operations that move an attribute to the next object. No crash; the snapshot of 2000
instances with 92000 attributes took 0.35 s against 0.12 s before.

RULES

A6  A non-ANSI port records the attributes of its direction declaration (`input i;`) and of the
    net or variable declaration of the same name (`wire i;`, `reg o;`), both under `port.P:N`, in
    the order of the text, joined as in A1. An explicit port `.i(x)` records those of `x` under
    `port.i:N`. Before, `(* keep = 1 *) wire i;` and `(* pa = 1 *) input x;` of `.i(x)` were read
    by nothing.
A7  A string in a value is kept as it is written: `"a b"`, `"a   b"` and `"x//y z"` differ. Only the
    white space between tokens is made single, and comments outside strings are left out.
A8  No expectation or permit that an operation registers covers `attribute-changed`.
    `replace_module` permitted every kind at its instance, which covered a raw change of
    `instance:dt`.
A9  A declaration or a port that the run adds, in an instance whose module is the same on both
    sides, reports each of its attributes (`before` None). No operation writes one, so it comes
    from a raw edit. A declaration or a port that is removed reports none (A3).
A10 An operation that removes an object takes its attributes and leaves the attributes of the next
    object where they are: `remove_port` of `(* pu = 1 *) input logic u` and `remove_instance` of
    `(* rx = 1 *) sub u_x (...)`. Before, the next port gained `pu` and lost its own, and the next
    instance gained `rx`.
A11 (second review) A port that joins several signals, `.i({x, y})`, records under `port.i:N` the
    attributes of the declarations of each signal, in the order of the text.
A12 (second review; narrows A8; A14 takes `set_param` out) `replace_module`, which permits
    `declaration-changed` at its instance and below (V7 of #123), permits in the same place, and
    does not require,
    `attribute-changed` of the instances below its instance, and the keys `module:`, `port.` and
    `decl.` of its instance. It never covers `instance:` of its own instance: the operation does not
    write the attribute text of the instance it edits.
A13 (second review) `Instance.allow_changes_below` is a call of the script, so it covers
    `attribute-changed` below the instance, as its documentation says ("any structural change").
A14 (third review) `set_param` permits no `attribute-changed`. An attribute is compared as its text,
    so a parameter changes one only by building another generate branch; the permit of A12 for
    `set_param` let a raw change of `module:dont_touch`, `port.i:pa`, `decl.h:keep` and of every
    attribute below pass after any `set_param`. A `set_param` that builds another branch whose
    attributes differ fails the sign-off, and the script permits the change.

STATED LIMITS

- An attribute on a `bind` directive is not compared.
- An attribute on a declaration in a block of a statement, a package, a modport, a clocking block
  or a genvar is not compared (the declaration itself is not compared, see #123).
- After `replace_module`, a raw change of an attribute below its instance passes, as a raw change of
  a declaration does (owner decision of 2026-12-05 for #123). The raw edit still needs a proof or a
  waiver.
- An instance that the run adds (`instance-added`) reports no attribute: its own expectation covers
  the instance as a whole.
- A space stands where the text had white space or a comment, and none where it had none, so
  `{1,2}` and `{1, 2}` differ (a wrong failure, never a wrong ok).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from hdl_vet import equiv
from hdl_vet.ops import Vet
from hdl_vet.session import Session

WHY = "covered by the test tb_top"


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


def attr_changes(result) -> list[tuple[str, str, str | None, str | None]]:
    return sorted((c.path, c.name, c.before, c.after) for c in result.changes if c.kind == "attribute-changed")


def unexpected(result) -> list[tuple[str, str, str]]:
    return sorted((c.kind, c.path, c.name) for c in result.unexpected_changes)


TOP = "module top (input logic a, output logic y);\n  sub u_s (.i(a), .o(y));\nendmodule\n"

# --- A6 ---------------------------------------------------------------------------------------------

NONANSI_NET = (
    "module sub (i, o);\n"
    "  input i;\n  output o;\n"
    "  (* keep = 1 *) wire i;\n"
    "  (* keep = 2 *) reg o;\n"
    "  always @* o = i;\n"
    "endmodule\n"
)


@pytest.mark.parametrize(("old", "key"), [(b"keep = 1", "port.i:keep"), (b"keep = 2", "port.o:keep")])
def test_the_net_of_a_non_ansi_port_records_its_attributes(tmp_path, old, key):
    vet, rtl = build(tmp_path, {"sub": NONANSI_NET, "top": TOP})
    snap = vet.session.loaded.snapshot()["top.u_s"].attrs
    assert snap.get("port.i:keep") == "1" and snap.get("port.o:keep") == "2", snap
    replace(vet, rtl / "sub.sv", old, b"keep = 9")
    result = vet.finish()
    assert unexpected(result) == [("attribute-changed", "top.u_s", key)], result.report()


EXPLICIT = (
    "module sub (.i(x), .o(z));\n  (* pa = 1 *) input x;\n  output z;\n  wire x, z;\n  assign z = x;\nendmodule\n"
)


def test_an_explicit_port_records_the_attributes_of_its_expression(tmp_path):
    vet, rtl = build(tmp_path, {"sub": EXPLICIT, "top": TOP})
    assert vet.session.loaded.snapshot()["top.u_s"].attrs.get("port.i:pa") == "1"
    replace(vet, rtl / "sub.sv", b"pa = 1", b"pa = 2")
    result = vet.finish()
    assert attr_changes(result) == [("top.u_s", "port.i:pa", "1", "2")], result.report()


# --- A7 ---------------------------------------------------------------------------------------------

STRING = (
    "module sub (input logic i, output logic o);\n"
    '  (* note = "a b" *) logic h;\n'
    "  assign h = i;\n  assign o = h;\n"
    "endmodule\n"
)


@pytest.mark.parametrize("new", [b'"a   b"', b'"a\tb"', b'"a//b"'])
def test_a_string_is_kept_as_it_is_written(tmp_path, new):
    vet, rtl = build(tmp_path, {"sub": STRING, "top": TOP})
    replace(vet, rtl / "sub.sv", b'"a b"', new)
    result = vet.finish()
    assert attr_changes(result) == [("top.u_s", "decl.h:note", '"a b"', new.decode())], result.report()


def test_white_space_between_tokens_is_still_single(tmp_path):
    vet, rtl = build(tmp_path, {"sub": STRING, "top": TOP})
    replace(vet, rtl / "sub.sv", b'note = "a b"', b'note   =   "a b" /* c */')
    result = vet.finish()
    assert attr_changes(result) == [], result.report()


# --- A8 ---------------------------------------------------------------------------------------------

SUB = "module sub (input logic i, output logic o);\n  assign o = i;\nendmodule\n"
OTHER = "module other (input logic i, output logic o);\n  assign o = ~i;\nendmodule\n"
TOP_DT = "module top (input logic a, output logic y);\n  (* dt = 2 *) sub u_s (.i(a), .o(y));\nendmodule\n"


def test_replace_module_does_not_cover_an_attribute_of_its_instance(tmp_path):
    vet, rtl = build(tmp_path, {"sub": SUB, "other": OTHER, "top": TOP_DT})
    vet.module("top").instance("u_s").replace_module("other", waiver=WHY)
    replace(vet, rtl / "top.sv", b"dt = 2", b"dt = 9")
    result = vet.finish()
    assert ("attribute-changed", "top.u_s", "instance:dt") in unexpected(result), result.report()


# --- A9 ---------------------------------------------------------------------------------------------


def test_an_attribute_on_a_declaration_that_the_run_adds_is_reported(tmp_path):
    vet, rtl = build(tmp_path, {"sub": SUB, "top": TOP})
    replace(vet, rtl / "sub.sv", b"  assign o = i;", b'  (* dont_touch = "no" *) logic nw;\n  assign o = i;')
    vet.expect("declaration-changed", "top.u_s", "nw")
    result = vet.finish()
    assert unexpected(result) == [("attribute-changed", "top.u_s", "decl.nw:dont_touch")], result.report()


def test_a_declaration_that_the_run_adds_without_attributes_reports_none(tmp_path):
    vet, _ = build(tmp_path, {"sub": SUB, "top": TOP})
    vet.module("sub").add_wire("nw")
    result = vet.finish()
    assert attr_changes(result) == [], result.report()


# --- A10 --------------------------------------------------------------------------------------------

PORTS = (
    "module sub ((* pu = 1 *) input logic u, (* pm = 3 *) input logic m,\n"
    "  (* pi = 4 *) input logic i, (* pb = 2 *) output logic o);\n"
    "  assign o = i;\n"
    "endmodule\n"
)
TOP_PORTS = "module top (input logic a, output logic y);\n  sub u_s (.u(a), .m(a), .i(a), .o(y));\nendmodule\n"


@pytest.mark.parametrize("port", ["u", "m"])
def test_remove_port_takes_its_own_attributes(tmp_path, port):
    vet, _ = build(tmp_path, {"sub": PORTS, "top": TOP_PORTS})
    vet.module("sub").remove_port(port)
    result = vet.finish()
    assert attr_changes(result) == [], result.report()
    kept = {"u": "port.u:pu", "m": "port.m:pm"}
    attrs = vet.session.loaded.snapshot()["top.u_s"].attrs
    assert kept[port] not in attrs and attrs.get("port.o:pb") == "2" and attrs.get("port.i:pi") == "4", attrs


TOP_TWO = (
    "module top (input logic a, output logic y, output logic z);\n"
    "  (* rx = 1 *) sub u_x (.i(a), .o(z));\n"
    "  sub u_t (.i(a), .o(y));\n"
    "endmodule\n"
)


def test_remove_instance_takes_its_own_attributes(tmp_path):
    vet, _ = build(tmp_path, {"sub": SUB, "top": TOP_TWO})
    vet.module("top").remove_instance("u_x")
    result = vet.finish()
    assert attr_changes(result) == [], result.report()
    assert vet.session.loaded.snapshot()["top.u_t"].attrs == {}


# --- A11 --------------------------------------------------------------------------------------------

MULTI = (
    "module sub (.i({x, y}), o);\n"
    "  (* pa = 1 *) input x;\n  (* pb = 1 *) input y;\n  output o;\n"
    "  wire x, y, o;\n"
    "  assign o = x ^ y;\n"
    "endmodule\n"
)
TOP_MULTI = "module top (input logic [1:0] a, output logic y);\n  sub u_s (.i(a), .o(y));\nendmodule\n"


@pytest.mark.parametrize("old", [b"pa = 1", b"pb = 1"])
def test_a_port_of_several_signals_records_their_attributes(tmp_path, old):
    vet, rtl = build(tmp_path, {"sub": MULTI, "top": TOP_MULTI})
    attrs = vet.session.loaded.snapshot()["top.u_s"].attrs
    assert attrs.get("port.i:pa") == "1" and attrs.get("port.i:pb") == "1", attrs
    replace(vet, rtl / "sub.sv", old, old[:-1] + b"2")
    result = vet.finish()
    assert unexpected(result) == [("attribute-changed", "top.u_s", "port.i:" + old[:2].decode())], result.report()


# --- A12 --------------------------------------------------------------------------------------------

LEAF = "module leaf (input logic i, output logic o);\n  assign o = i;\nendmodule\n"
SA = "module sa (input logic i, output logic o);\n  (* c = 1 *) leaf u_c (.i(i), .o(o));\nendmodule\n"
SB = "module sb (input logic i, output logic o);\n  (* c = 2 *) leaf u_c (.i(i), .o(o));\nendmodule\n"
TOP_M = "module top (input logic a, output logic y);\n  (* dt = 2 *) sa u_m (.i(a), .o(y));\nendmodule\n"


def test_replace_module_covers_the_attributes_below_its_instance(tmp_path):
    vet, _ = build(tmp_path, {"leaf": LEAF, "sa": SA, "sb": SB, "top": TOP_M})
    vet.module("top").instance("u_m").replace_module("sb", waiver=WHY)
    result = vet.finish()
    assert ("top.u_m.u_c", "instance:c", "1", "2") in attr_changes(result), result.report()
    assert result.ok, result.report()


BRANCH = (
    "module sub #(parameter int P = 0) (input logic i, output logic o);\n"
    "  if (P == 0) begin : g\n    (* k = 1 *) logic v;\n    (* c = 1 *) leaf u_c (.i(i), .o(v));\n  end\n"
    "  else begin : g\n    (* k = 2 *) logic v;\n    (* c = 2 *) leaf u_c (.i(i), .o(v));\n  end\n"
    "  assign o = g.v;\n"
    "endmodule\n"
)


def test_set_param_that_flips_a_branch_needs_a_permit_for_its_attributes(tmp_path):
    """A14: the change is reported and not covered; the script permits it."""
    vet, _ = build(tmp_path, {"leaf": LEAF, "sub": BRANCH, "top": TOP})
    vet.module("top").instance("u_s").set_param("P", "1", "0", waiver=WHY)
    result = vet.finish()
    assert ("attribute-changed", "top.u_s", "decl.g.v:k") in unexpected(result), result.report()
    assert ("attribute-changed", "top.u_s.g.u_c", "instance:c") in unexpected(result), result.report()


def test_a_permit_of_the_script_covers_a_flipped_branch(tmp_path):
    vet, _ = build(tmp_path, {"leaf": LEAF, "sub": BRANCH, "top": TOP})
    vet.module("top").instance("u_s").set_param("P", "1", "0", waiver=WHY)
    vet.permit("attribute-changed", "top.u_s*")
    result = vet.finish()
    assert result.ok, result.report()


SET = (
    '(* dont_touch = "yes" *)\n'
    "module sub #(parameter int W = 1) ((* pa = 1 *) input logic i, output logic o);\n"
    '  (* keep = "true" *) logic h;\n'
    "  (* c = 1 *) leaf u_l (.i(h), .o(o));\n"
    "  assign h = i;\n"
    "endmodule\n"
)


@pytest.mark.parametrize(
    ("old", "new", "path", "key"),
    [
        (b'dont_touch = "yes"', b'dont_touch = "no"', "top.u_s", "module:dont_touch"),
        (b'keep = "true"', b'keep = "false"', "top.u_s", "decl.h:keep"),
        (b"pa = 1", b"pa = 2", "top.u_s", "port.i:pa"),
        (b"c = 1", b"c = 2", "top.u_s.u_l", "instance:c"),
    ],
    ids=["module", "decl", "port", "below"],
)
def test_set_param_covers_no_raw_change_of_an_attribute(tmp_path, old, new, path, key):
    """A14: the review found each of these passing after `set_param`."""
    vet, rtl = build(tmp_path, {"leaf": LEAF, "sub": SET, "top": TOP})
    vet.module("top").instance("u_s").set_param("W", "2", "1", waiver=WHY)
    replace(vet, rtl / "sub.sv", old, new)
    result = vet.finish()
    assert ("attribute-changed", path, key) in unexpected(result), result.report()


# --- A13 --------------------------------------------------------------------------------------------


def test_allow_changes_below_covers_the_attributes_below(tmp_path):
    vet, rtl = build(tmp_path, {"leaf": LEAF, "sa": SA, "sb": SB, "top": TOP_M})
    vet.module("top").instance("u_m").allow_changes_below()
    replace(vet, rtl / "sa.sv", b"c = 1", b"c = 5")
    result = vet.finish()
    assert unexpected(result) == [], result.report()
