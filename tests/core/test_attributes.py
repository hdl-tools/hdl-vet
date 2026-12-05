"""The attributes of a design at sign-off (#122).

An attribute (`(* keep = "true" *)`) often carries the intent of synthesis: `keep`, `dont_touch`,
`async_reg`, `ram_style`. The structural snapshot recorded none, so a raw edit that changed only an
attribute passed the sign-off (reproduced on `main` at `f218b6a`):

    (* dont_touch = "yes" *) sub u_s (.i(held), .o(y));     // "yes" -> "no"

    sign-off ok = True    changes = []

OWNER DECISION, 2026-11-29

Compare the attributes on instances, on the declarations of ports, nets and variables, and on the
module itself. New change kind `attribute-changed`, with the attribute in the `name` field. An
attribute on a statement or an expression stays a stated limit. Measure first what the elaborated
design gives.

Measured by the planner (pyslang 12.1.0): `Compilation.getAttributes(symbol)` gives the attributes of
an instance, a gate primitive, the definition of a module, a port, a net and a variable, also in a
generate block. Each has `name`, `value` (a constant: `"yes"` reads `24'd7955827`) and `syntax` (the
text as written: `dont_touch = "yes"`). Reading them for 106000 symbols took 0.07 s.

RULES

A1 The snapshot of an instance (`InstanceSnap.attrs`) maps a key to the text of the value. The key is
   the object, a colon and the name of the attribute:
     `instance:NAME`  on the instance itself (a module, interface or gate instance),
     `module:NAME`    on the module (the definition of the instance),
     `port.P:NAME`    on the port P of its module,
     `decl.D:NAME`    on the declaration D, with D as in `InstanceSnap.decls` (`decl.gb[0].v:keep`).
   The text is what is written after `=`, with its white space made single and comments left out;
   an attribute with no value has the text "". So `"yes"` and `24'd7955827` differ: a tool of
   synthesis reads the text. When one object carries the same name twice, the texts are joined, in
   order, with ", ".
A2 A key whose text differs, one that is added and one that is removed, is a change of the kind
   `attribute-changed` with the key in `name`; `before` and `after` are the texts (None for the side
   that has none). The sign-off fails without an expectation, and `Vet.expect("attribute-changed",
   ...)` covers it.
A3 An attribute goes with its object. When the port or the declaration is added or removed, its
   attributes are not reported (the change of the object is). When the module of the instance
   changed (`module-changed`), the keys `module:`, `port.` and `decl.` are not reported; `instance:`
   still is.
A4 No operation of the library writes an attribute, so none registers an expectation for one. An
   operation that rewrites an instance keeps its attributes: `set_param` and `connect` report no
   `attribute-changed`.
A5 The attributes are read in the same walk over the instances as the rest of the snapshot.

STATED LIMITS

- An attribute on a statement, an expression, a `generate` block, a parameter or an operator is not
  compared.
- The same value spelled in two ways (`1` and `1'b1`) is a change.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from hdl_vet import equiv
from hdl_vet.ops import Vet
from hdl_vet.session import Session

WHY = "covered by the test tb_top"

SUB = (
    '(* top_attr = "m" *)\n'
    "module sub #(parameter int W = 1) ((* port_attr *) input logic i, output logic o);\n"
    '  (* keep = "true" *) logic held;\n'
    '  (* async_reg = 1, ram_style = "block" *) logic [1:0] r;\n'
    "  for (genvar g = 0; g < 2; g++) begin : gb\n    (* in_gen = 3 *) logic v;\n"
    "    assign v = i;\n  end\n"
    "  assign held = i;\n"
    "  assign r = {i, i};\n"
    "  assign o = held;\n"
    "endmodule\n"
)
TOP = (
    "module top (input logic a, input logic b, output logic y, output logic z);\n"
    '  (* dont_touch = "yes" *) sub u_s (.i(a), .o(y));\n'
    "  (* keep *) and g1 (z, a, b);\n"
    "endmodule\n"
)
OTHER = "module other (input logic i, output logic o);\n  assign o = i;\nendmodule\n"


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
    return [(c.kind, c.path, c.name) for c in result.unexpected_changes]


# --- A1 ---------------------------------------------------------------------------------------------


def test_the_snapshot_records_the_attributes(tmp_path):
    vet, _ = build(tmp_path, {"sub": SUB, "top": TOP})
    snap = vet.session.loaded.snapshot()
    assert snap["top.u_s"].attrs == {
        "instance:dont_touch": '"yes"',
        "module:top_attr": '"m"',
        "port.i:port_attr": "",
        "decl.held:keep": '"true"',
        "decl.r:async_reg": "1",
        "decl.r:ram_style": '"block"',
        "decl.gb[0].v:in_gen": "3",
        "decl.gb[1].v:in_gen": "3",
    }
    assert vet.session.loaded.gate_snapshot()["top.g1"].attrs == {"instance:keep": ""}
    assert snap["top"].attrs == {}


NONANSI = "module sub (i, o);\n  (* port_attr = 5 *) input i;\n  output o;\n  wire i, o;\n  assign o = i;\nendmodule\n"


def test_a_port_declared_in_the_body_records_its_attributes(tmp_path):
    vet, rtl = build(
        tmp_path, {"sub": NONANSI, "top": TOP.replace("  (* keep *) and g1 (z, a, b);\n", "  assign z = b;\n")}
    )
    assert vet.session.loaded.snapshot()["top.u_s"].attrs.get("port.i:port_attr") == "5"
    replace(vet, rtl / "sub.sv", b"port_attr = 5", b"port_attr = 6")
    result = vet.finish()
    assert attr_changes(result) == [("top.u_s", "port.i:port_attr", "5", "6")], result.report()


def test_the_same_name_twice_is_joined(tmp_path):
    sub = SUB.replace('(* keep = "true" *) logic held;', '(* keep = "a" *) (* keep = "b" *) logic held;')
    vet, _ = build(tmp_path, {"sub": sub, "top": TOP})
    assert vet.session.loaded.snapshot()["top.u_s"].attrs["decl.held:keep"] == '"a", "b"'


# --- A2 ---------------------------------------------------------------------------------------------

EDITS = {
    "instance value": ("top", b'dont_touch = "yes"', b'dont_touch = "no"', "instance:dont_touch", '"yes"', '"no"'),
    "instance removed": ("top", b'(* dont_touch = "yes" *) ', b"", "instance:dont_touch", '"yes"', None),
    "gate added": ("top", b"(* keep *) and", b"(* keep *) (* dont_touch *) and", "instance:dont_touch", None, ""),
    "module": ("sub", b'top_attr = "m"', b'top_attr = "n"', "module:top_attr", '"m"', '"n"'),
    "port": ("sub", b"(* port_attr *) input", b"(* port_attr = 2 *) input", "port.i:port_attr", "", "2"),
    "net": ("sub", b'keep = "true"', b'keep = "false"', "decl.held:keep", '"true"', '"false"'),
    "spelling": ("sub", b"async_reg = 1,", b"async_reg = 1'b1,", "decl.r:async_reg", "1", "1'b1"),
    "added": ("sub", b'keep = "true" *)', b'keep = "true", mark *)', "decl.held:mark", None, ""),
}


@pytest.mark.parametrize("edit", sorted(EDITS))
def test_a_changed_attribute_is_reported_and_needs_an_expectation(tmp_path, edit):
    file, old, new, key, before, after = EDITS[edit]
    vet, rtl = build(tmp_path, {"sub": SUB, "top": TOP})
    replace(vet, rtl / f"{file}.sv", old, new)
    result = vet.finish()
    path = "top.g1" if key == "instance:dont_touch" and edit == "gate added" else "top.u_s"
    assert attr_changes(result) == [(path, key, before, after)], result.report()
    assert ("attribute-changed", path, key) in unexpected(result)
    assert not result.ok


def test_a_generate_declaration_reports_each_built_copy(tmp_path):
    vet, rtl = build(tmp_path, {"sub": SUB, "top": TOP})
    replace(vet, rtl / "sub.sv", b"in_gen = 3", b"in_gen = 4")
    result = vet.finish()
    assert attr_changes(result) == [
        ("top.u_s", "decl.gb[0].v:in_gen", "3", "4"),
        ("top.u_s", "decl.gb[1].v:in_gen", "3", "4"),
    ], result.report()


def test_an_expectation_covers_the_change(tmp_path):
    vet, rtl = build(tmp_path, {"sub": SUB, "top": TOP})
    replace(vet, rtl / "top.sv", b'dont_touch = "yes"', b'dont_touch = "no"')
    vet.expect("attribute-changed", "top.u_s", "instance:dont_touch")
    result = vet.finish()
    assert result.ok, result.report()


def test_an_unchanged_design_reports_nothing(tmp_path):
    vet, rtl = build(tmp_path, {"sub": SUB, "top": TOP})
    replace(vet, rtl / "sub.sv", b"  assign o = held;", b"  assign o = held; // note")
    result = vet.finish()
    assert attr_changes(result) == [], result.report()


# --- A3 ---------------------------------------------------------------------------------------------


def test_a_removed_declaration_takes_its_attributes(tmp_path):
    vet, rtl = build(tmp_path, {"sub": SUB, "top": TOP})
    replace(vet, rtl / "sub.sv", b'  (* async_reg = 1, ram_style = "block" *) logic [1:0] r;\n', b"")
    replace(vet, rtl / "sub.sv", b"  assign r = {i, i};\n", b"")
    vet.expect("declaration-changed", "top.u_s", "r")
    result = vet.finish()
    assert attr_changes(result) == [], result.report()
    assert result.ok, result.report()


def test_a_changed_module_reports_only_the_attributes_of_the_instance(tmp_path):
    vet, rtl = build(tmp_path, {"sub": SUB, "other": OTHER, "top": TOP})
    replace(vet, rtl / "top.sv", b'(* dont_touch = "yes" *) sub u_s', b'(* dont_touch = "no" *) other u_s')
    result = vet.finish()
    assert attr_changes(result) == [("top.u_s", "instance:dont_touch", '"yes"', '"no"')], result.report()


# --- A4 ---------------------------------------------------------------------------------------------


def test_operations_that_rewrite_an_instance_keep_its_attributes(tmp_path):
    vet, _ = build(tmp_path, {"sub": SUB, "top": TOP})
    vet.module("top").instance("u_s").set_param("W", "2", "1", waiver=WHY)
    vet.module("top").instance("u_s").connect("i", "b", "a", waiver=WHY)
    result = vet.finish()
    assert attr_changes(result) == [], result.report()
