"""The net kind of a port and the net type of an implicit net at sign-off (#197).

The structural snapshot compared a port by its direction, its width and its type text. The net kind
of the port was not part of it, so a raw edit from `output wire logic y` to `output wand logic y`
passed the sign-off with no change, also on a port with two drivers, where the resolution of the
value changes. A non-ANSI `wire y;` to `logic y;` or `tri y;` passed too. An implicit net was not
recorded at all, so `` `default_nettype wand `` before a module changed the type of its implicit
nets with no change reported.

OWNER DECISIONS, 2026-12-05

- The net kind goes into the type text of the port, so a change is a `port-type-changed`.
- Implicit nets are in scope: they are recorded among the declarations of #123.

Measured by the planner (pyslang 12.1.0): `PortSymbol.internalSymbol` is a `Net`, whose
`netType.name` is `wire`, `wand`, `tri`, `uwire` and so on, or a `Variable`. An implicit net is a
`Net` member of the body with `isImplicit` set, and its net type follows `default_nettype`.

RULES

K1 `port_types` of a port whose internal symbol is a net is `"<net type name> <type>"`, such as
   `wire logic` or `wand logic [3:0]`. A port whose internal symbol is a variable is
   `"var <type>"`. A port with no internal symbol, a multiport and an interface port keep their text.
K2 An ANSI port whose net kind changes (`wire` to `wand`, net to variable) is a `port-type-changed`
   with the two texts. The sign-off fails without an expectation, and `Vet.expect` covers it.
K3 The same holds for a port of a non-ANSI list whose declaration in the body changes (`wire y;` to
   `logic y;` or `tri y;`).
K4 An implicit net of a body (also one in a built generate block) is in `InstanceSnap.decls` under
   its name, as `"implicit net <net type name> <type>"`. An implicit net that is there on both sides
   with another text is a `declaration-changed`. So a `` `default_nettype `` that changes before a
   module reports each of its implicit nets, and each port that takes the default kind (K2).
K5 An implicit net that is there on one side only is not compared: it comes and goes with a
   connection, and the `connection-changed` reports it. A declaration that replaces an implicit net
   of the same name (`wire imp;` written in) is a `declaration-changed`.
K6 (review) A multiport `.p({a, b})` has the kinds of its parts in front of its type, in order:
   `{wire, wire} logic[1:0]`, `var` for a variable, an empty text for a part with no symbol. So a
   part that changes kind is a `port-type-changed` of the multiport. Its parts stay out of `decls`.
K7 (review) A user-defined nettype is named with its package or scope, `p::mynet`, in the type of a
   port and in the text of a declaration (`net p::mynet logic`). So a header `import p::*;` that
   becomes `import q::*;`, where `q` has a nettype of the same name, is a change.
K8 (second review) A nettype declared in the body of a module (or in a built generate block of it)
   is in `decls` under its name, as `nettype <type>` with ` with <function>` when it has a resolve
   function, or as `nettype alias <target>` for an alias (the target named as in K7). So a resolve
   function that is added and an alias that is pointed at another nettype are each a
   `declaration-changed`.

STATED LIMITS

- `Instance.replace_module` permits every change at the path of the instance, and it compares the
  resolved types of the ports, which carry no net kind. A replacement whose port has another net
  kind passes, as it did before.
- An implicit net is compared only when it is there on both sides. One that a raw splice makes or
  removes (by a connection or an assignment) is judged with that splice, by its proof or waiver.
- A nettype declared in a package or in `$unit` is outside the modules: a new resolve function or
  alias target there is not compared, as no splice outside the modules is.
- The body of a resolve function is not in the text of a nettype. A change of it is judged with the
  splice, by its proof or waiver.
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


def unexpected(result) -> list[tuple[str, str, str]]:
    return sorted((c.kind, c.path, c.name) for c in result.unexpected_changes)


def changes(result, kind: str) -> list[tuple[str, str, str | None, str | None]]:
    return sorted((c.path, c.name, c.before, c.after) for c in result.changes if c.kind == kind)


ANSI = (
    "module leaf (output wire logic y, output wand logic [3:0] w, output var logic v, output logic l,\n"
    "             input tri t);\n"
    "  assign y = t; assign w = 4'h0; assign v = 1'b0; assign l = 1'b0;\n"
    "endmodule\n"
)
NONANSI = (
    "module old (y, z);\n  output y;\n  output z;\n  wire y;\n  logic z;\n"
    "  assign y = 1'b0;\n  assign z = 1'b0;\nendmodule\n"
)
TOP = "module top (input logic a, output logic o);\n  leaf u_l (.t(a));\n  old u_o ();\n  assign o = a;\nendmodule\n"
FILES = {"leaf": ANSI, "old": NONANSI, "top": TOP}


# --- K1 ---------------------------------------------------------------------------------------------


def test_the_type_of_a_port_has_its_net_kind(tmp_path):
    vet, _ = build(tmp_path, FILES)
    snap = vet.session.loaded.snapshot()
    assert snap["top.u_l"].port_types == {
        "y": "wire logic",
        "w": "wand logic[3:0]",
        "v": "var logic",
        "l": "var logic",
        "t": "tri logic",
    }
    assert snap["top.u_o"].port_types == {"y": "wire logic", "z": "var logic"}


# --- K2 ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("old", "new", "port", "before", "after"),
    [
        (b"output wire logic y", b"output wand logic y", "y", "wire logic", "wand logic"),
        (b"output logic l", b"output wire logic l", "l", "var logic", "wire logic"),
        (b"input tri t", b"input wire t", "t", "tri logic", "wire logic"),
    ],
    ids=["wire-wand", "var-wire", "tri-wire"],
)
def test_a_new_net_kind_of_an_ansi_port_is_a_port_type_change(tmp_path, old, new, port, before, after):
    vet, rtl = build(tmp_path, FILES)
    replace(vet, rtl / "leaf.sv", old, new)
    result = vet.finish()
    assert not result.ok
    assert changes(result, "port-type-changed") == [("top.u_l", port, before, after)], result.report()
    assert unexpected(result) == [("port-type-changed", "top.u_l", port)]


def test_an_expectation_covers_the_change_of_the_net_kind(tmp_path):
    vet, rtl = build(tmp_path, FILES)
    replace(vet, rtl / "leaf.sv", b"output wire logic y", b"output wand logic y")
    vet.expect("port-type-changed", "top.u_l", "y")
    result = vet.finish()
    assert result.ok, result.report()


# --- K3 ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("old", "new", "port", "before", "after"),
    [
        (b"  wire y;\n", b"  logic y;\n", "y", "wire logic", "var logic"),
        (b"  wire y;\n", b"  tri y;\n", "y", "wire logic", "tri logic"),
        (b"  logic z;\n", b"  wire z;\n", "z", "var logic", "wire logic"),
    ],
    ids=["wire-logic", "wire-tri", "logic-wire"],
)
def test_a_new_net_kind_of_a_non_ansi_port_is_a_port_type_change(tmp_path, old, new, port, before, after):
    vet, rtl = build(tmp_path, FILES)
    replace(vet, rtl / "old.sv", old, new)
    result = vet.finish()
    assert changes(result, "port-type-changed") == [("top.u_o", port, before, after)], result.report()
    assert not result.ok


# --- K4, K5 -----------------------------------------------------------------------------------------

IMPLICIT = (
    "`default_nettype wand\n"
    "module imp (input i, output logic o);\n"
    "  assign n1 = i;\n"
    "  sub s (.x(n2));\n"
    "  if (1) begin : g\n"
    "    sub s2 (.x(n3));\n"
    "  end\n"
    "  assign o = n1 & n2;\n"
    "endmodule\n"
    "`default_nettype wire\n"
)
SUB = "module sub (output logic x);\n  assign x = 1'b0;\nendmodule\n"
TOP_IMP = "module top (input logic a, output logic o);\n  imp u_i (.i(a), .o(o));\nendmodule\n"
FILES_IMP = {"sub": SUB, "imp": IMPLICIT, "top": TOP_IMP}


def test_an_implicit_net_is_recorded_with_its_net_type(tmp_path):
    vet, _ = build(tmp_path, FILES_IMP)
    decls = vet.session.loaded.snapshot()["top.u_i"].decls
    assert decls["n1"] == "implicit net wand logic"
    assert decls["n2"] == "implicit net wand logic"
    assert decls["g.n3"] == "implicit net wand logic"


def test_a_new_default_nettype_reports_each_implicit_net_and_port(tmp_path):
    vet, rtl = build(tmp_path, FILES_IMP)
    replace(vet, rtl / "imp.sv", b"`default_nettype wand\n", b"`default_nettype wire\n")
    result = vet.finish()
    assert not result.ok
    assert changes(result, "declaration-changed") == [
        ("top.u_i", n, "implicit net wand logic", "implicit net wire logic") for n in ("g.n3", "n1", "n2")
    ], result.report()
    assert changes(result, "port-type-changed") == [("top.u_i", "i", "wand logic", "wire logic")]


def test_an_implicit_net_that_comes_with_a_connection_is_only_a_connection_change(tmp_path):
    vet, rtl = build(tmp_path, FILES_IMP)
    replace(vet, rtl / "imp.sv", b"sub s (.x(n2));", b"sub s (.x(n4));")
    result = vet.finish()
    assert [k for k, _, _ in unexpected(result)] == ["connection-changed"], result.report()
    assert changes(result, "declaration-changed") == []


def test_a_declaration_that_replaces_an_implicit_net_is_a_change(tmp_path):
    vet, rtl = build(tmp_path, FILES_IMP)
    replace(vet, rtl / "imp.sv", b"  assign n1 = i;\n", b"  wire n1;\n  assign n1 = i;\n")
    result = vet.finish()
    assert changes(result, "declaration-changed") == [("top.u_i", "n1", "implicit net wand logic", "net wire logic")], (
        result.report()
    )
    assert not result.ok


# --- K6 ---------------------------------------------------------------------------------------------

MULTI = (
    "module leaf (.i(i), .p({a, b}));\n  input i;\n  output a, b;\n  wire a, b;\n"
    "  assign a = i;\n  assign b = i;\nendmodule\n"
)
TOP_MULTI = "module top (input logic a, output logic [1:0] o);\n  leaf u_l (.i(a), .p(o));\nendmodule\n"


def test_a_multiport_has_the_kinds_of_its_parts(tmp_path):
    vet, _ = build(tmp_path, {"leaf": MULTI, "top": TOP_MULTI})
    snap = vet.session.loaded.snapshot()["top.u_l"]
    assert snap.port_types["p"] == "{wire, wire} logic[1:0]"
    assert "a" not in snap.decls and "b" not in snap.decls


@pytest.mark.parametrize(
    ("new", "after"),
    [(b"  wand a, b;\n", "{wand, wand} logic[1:0]"), (b"  logic a, b;\n", "{var, var} logic[1:0]")],
    ids=["wand", "var"],
)
def test_a_part_of_a_multiport_that_changes_kind_is_a_change(tmp_path, new, after):
    vet, rtl = build(tmp_path, {"leaf": MULTI, "top": TOP_MULTI})
    replace(vet, rtl / "leaf.sv", b"  wire a, b;\n", new)
    result = vet.finish()
    assert changes(result, "port-type-changed") == [("top.u_l", "p", "{wire, wire} logic[1:0]", after)], result.report()
    assert not result.ok


# --- K7 ---------------------------------------------------------------------------------------------

PKGS = (
    "package p;\n  nettype logic mynet;\nendpackage\n"
    "package q;\n"
    "  function automatic logic r(input logic d[]);\n    return 1'b1;\n  endfunction\n"
    "  nettype logic mynet with r;\nendpackage\n"
)
NT_LEAF = (
    "module leaf import p::*; (input logic i, output mynet y);\n  mynet n;\n  assign n = i;\n"
    "  assign y = n;\nendmodule\n"
)
TOP_NT = "module top (input logic a);\n  leaf u_l (.i(a));\nendmodule\n"


def test_a_user_nettype_is_named_with_its_package(tmp_path):
    vet, _ = build(tmp_path, {"pkgs": PKGS, "leaf": NT_LEAF, "top": TOP_NT})
    snap = vet.session.loaded.snapshot()["top.u_l"]
    assert snap.port_types["y"] == "p::mynet logic"
    assert snap.decls["n"] == "net p::mynet logic"


def test_a_nettype_of_another_package_is_a_change(tmp_path):
    vet, rtl = build(tmp_path, {"pkgs": PKGS, "leaf": NT_LEAF, "top": TOP_NT})
    replace(vet, rtl / "leaf.sv", b"import p::*;", b"import q::*;")
    result = vet.finish()
    assert changes(result, "port-type-changed") == [("top.u_l", "y", "p::mynet logic", "q::mynet logic")], (
        result.report()
    )
    assert changes(result, "declaration-changed") == [("top.u_l", "n", "net p::mynet logic", "net q::mynet logic")]
    assert not result.ok


# --- K8 ---------------------------------------------------------------------------------------------

LOCAL_NT = (
    "module leaf (input logic i, output y);\n"
    "  function automatic logic r(input logic d[]);\n    return 1'b1;\n  endfunction\n"
    "  nettype logic n1;\n"
    "  nettype logic n2 with r;\n"
    "  nettype n1 al;\n"
    "  al n;\n"
    "  assign n = i;\n"
    "  assign y = n;\n"
    "endmodule\n"
)
TOP_LOCAL = "module top (input logic a, output logic o);\n  leaf u_l (.i(a), .y(o));\nendmodule\n"


def test_a_nettype_of_a_module_is_a_declaration(tmp_path):
    vet, _ = build(tmp_path, {"leaf": LOCAL_NT, "top": TOP_LOCAL})
    decls = vet.session.loaded.snapshot()["top.u_l"].decls
    assert decls["n1"] == "nettype logic"
    assert decls["n2"] == "nettype logic with r"
    assert decls["al"].startswith("nettype alias ") and decls["al"].endswith("n1")


def test_a_resolve_function_that_is_added_is_a_change(tmp_path):
    vet, rtl = build(tmp_path, {"leaf": LOCAL_NT, "top": TOP_LOCAL})
    replace(vet, rtl / "leaf.sv", b"nettype logic n1;", b"nettype logic n1 with r;")
    result = vet.finish()
    assert changes(result, "declaration-changed") == [("top.u_l", "n1", "nettype logic", "nettype logic with r")], (
        result.report()
    )
    assert not result.ok


def test_an_alias_pointed_at_another_nettype_is_a_change(tmp_path):
    vet, rtl = build(tmp_path, {"leaf": LOCAL_NT, "top": TOP_LOCAL})
    replace(vet, rtl / "leaf.sv", b"nettype n1 al;", b"nettype n2 al;")
    result = vet.finish()
    assert [(p, n) for p, n, _, _ in changes(result, "declaration-changed")] == [("top.u_l", "al")], result.report()
    assert not result.ok
