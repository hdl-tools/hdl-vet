"""The modport of a connection at sign-off (#124): what the review found.

The review took the build of rules M1 to M4 (test_modports.py), without Yosys. It found two wrong oks
(one older), and two kinds of wrong failure. No crash.

RULES

M5 The modport of a port that is on both sides is compared also when the module of the instance
   changed. `uses u_u (.p(bi.src))` to `uses2 u_u (.p(bi.snk))` with an expected `module-changed`
   passed; the connections were compared, the modports not. (Replaces the module part of M2.)
M6 The connection of an interface port is recorded as the path of the interface instance from the
   instance that holds the connection, as the design names it: `arr[1]`, `g[0].bi`, `o_a.bi`. It was
   the name of the instance alone (`arr`, `bi`), so `.p(arr[1].src)` to `.p(arr[0].src)` passed
   (older). The modport is not part of the connection text: it is M1.
M7 `connect` that changes only the modport of an interface port passes the sign-off: it expects no
   `connection-changed` when the connection text stays.
M8 `connect` on an interface port permits, and does not require, `modport-changed` of that port at
   each of its paths. It does not read the modport from the text (`arr[0].src`, `(bi.src)`, `bi.s` of a
   nested interface were read wrongly). A raw edit of the port after the connect is caught by the
   check of the connection.
M9 (second review) M6 holds outside the scope of the holder. A connection to an interface port of
   the holder (a pass-through, `.p(x)`) is recorded as the name of that port, `x`, so `.p(x)` to
   `.p(z)` is a change and a new binding above is reported only above. Any other interface instance
   outside the scope (`$root.top.o_a.bi`, an upward name `top.o_a.bi`) is recorded as its full path,
   `top.o_a.bi`. The fallback to the bare name gave `bi` for both `o_a.bi` and `o_b.bi`, and "" for an
   array element.

STATED LIMITS

- A pass-through is recorded as its text. With an index by a parameter, `.p(x[I])`, a new value of
  `I` binds another instance and the record stays `x[I]`: it passes behind the expected
  `param-changed`, as the text of an ordinary connection does.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from hdl_vet import equiv
from hdl_vet.ops import Vet
from hdl_vet.session import Session

WHY = "covered by the test tb_top"

IFC = (
    "interface bus_if;\n"
    "  logic v, w;\n"
    "  modport src (output v, input w);\n"
    "  modport snk (input v, output w);\n"
    "endinterface\n"
)
USES = "module uses (bus_if p, output logic o);\n  assign o = p.w;\nendmodule\n"
USES2 = "module uses2 (bus_if p, output logic o);\n  assign o = ~p.w;\nendmodule\n"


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


def top(body: str, conn: str) -> str:
    return f"module top (output logic y);\n{body}  uses u_u (.p({conn}), .o(y));\nendmodule\n"


PLAIN = "  bus_if bi ();\n  bus_if bj ();\n"
ARRAY = "  bus_if arr [2] ();\n"
GEN = "  for (genvar k = 0; k < 2; k++) begin : g\n    bus_if bi ();\n  end\n"


# --- M5 ---------------------------------------------------------------------------------------------


def test_a_changed_module_does_not_hide_a_swapped_modport(tmp_path):
    vet, rtl = build(tmp_path, {"ifc": IFC, "uses": USES, "uses2": USES2, "top": top(PLAIN, "bi.src")})
    replace(vet, rtl / "top.sv", b"uses u_u (.p(bi.src)", b"uses2 u_u (.p(bi.snk)")
    vet.expect("module-changed", "top.u_u")
    result = vet.finish()
    assert ("modport-changed", "top.u_u", "p") in unexpected(result), result.report()


# --- M6 ---------------------------------------------------------------------------------------------

OTHER = "module holder (output logic d);\n  bus_if bi ();\n  assign bi.w = 1'b0;\n  assign d = bi.w;\nendmodule\n"


@pytest.mark.parametrize(
    ("body", "old", "new", "before", "after"),
    [
        (ARRAY, "arr[1].src", "arr[0].src", "arr[1]", "arr[0]"),
        (GEN, "g[0].bi.src", "g[1].bi.src", "g[0].bi", "g[1].bi"),
        (
            "  holder o_a (.d());\n  holder o_b (.d());\n",
            "o_a.bi.src",
            "o_b.bi.src",
            "o_a.bi",
            "o_b.bi",
        ),
    ],
    ids=["array", "generate", "path"],
)
def test_another_interface_instance_is_a_connection_change(tmp_path, body, old, new, before, after):
    vet, rtl = build(tmp_path, {"ifc": IFC, "uses": USES, "holder": OTHER, "top": top(body, old)})
    assert vet.session.loaded.snapshot()["top.u_u"].connections["p"] == before
    replace(vet, rtl / "top.sv", f".p({old})".encode(), f".p({new})".encode())
    result = vet.finish()
    found = [(c.before, c.after) for c in result.changes if c.kind == "connection-changed" and c.name == "p"]
    assert found == [(before, after)], result.report()
    assert ("connection-changed", "top.u_u", "p") in unexpected(result)


# --- M7, M8 -----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("body", "was", "new"),
    [
        (PLAIN, "bi.src", "bi.snk"),
        (PLAIN, "bi.src", "(bi.snk)"),
        (ARRAY, "arr[0].src", "arr[0].snk"),
        (GEN, "g[1].bi.src", "g[1].bi.snk"),
    ],
    ids=["plain", "parenthesised", "array", "generate"],
)
def test_connect_that_changes_only_the_modport_passes(tmp_path, body, was, new):
    vet, _ = build(tmp_path, {"ifc": IFC, "uses": USES, "top": top(body, was)})
    vet.module("top").instance("u_u").connect("p", new, was, waiver=WHY)
    result = vet.finish()
    assert [c.name for c in result.changes if c.kind == "modport-changed"] == ["p"], result.report()
    assert result.ok, result.report()


def test_connect_to_another_instance_and_modport_passes(tmp_path):
    vet, _ = build(tmp_path, {"ifc": IFC, "uses": USES, "top": top(PLAIN, "bi.src")})
    vet.module("top").instance("u_u").connect("p", "bj.snk", "bi.src", waiver=WHY)
    result = vet.finish()
    assert result.ok, result.report()


def test_connect_that_keeps_the_modport_reports_no_modport_change(tmp_path):
    vet, _ = build(tmp_path, {"ifc": IFC, "uses": USES, "top": top(PLAIN, "bi.src")})
    vet.module("top").instance("u_u").connect("p", "bj.src", "bi.src", waiver=WHY)
    result = vet.finish()
    assert [c for c in result.changes if c.kind == "modport-changed"] == []
    assert result.ok, result.report()


# --- M9 ---------------------------------------------------------------------------------------------

OTH = "module oth;\n  bus_if bi ();\nendmodule\n"
MID = "module mid (bus_if x, bus_if z, output logic o);\n  uses u (.p(x), .o(o));\nendmodule\n"


def top_mid(bind_x: str, bind_z: str) -> str:
    return (
        "module top (output logic y);\n  oth o_a ();\n  oth o_b ();\n  bus_if arr [2] ();\n"
        f"  mid m (.x({bind_x}), .z({bind_z}), .o(y));\nendmodule\n"
    )


@pytest.mark.parametrize(("bind_x", "bind_z"), [("o_a.bi", "o_b.bi"), ("arr[0]", "arr[1]")], ids=["path", "array"])
def test_a_pass_through_to_another_port_is_a_change(tmp_path, bind_x, bind_z):
    files = {"ifc": IFC, "uses": USES, "oth": OTH, "mid": MID, "top": top_mid(bind_x, bind_z)}
    vet, rtl = build(tmp_path, files)
    assert vet.session.loaded.snapshot()["top.m.u"].connections["p"] == "x"
    replace(vet, rtl / "mid.sv", b".p(x)", b".p(z)")
    result = vet.finish()
    assert ("connection-changed", "top.m.u", "p") in unexpected(result), result.report()


def test_a_new_binding_above_is_reported_only_above(tmp_path):
    files = {"ifc": IFC, "uses": USES, "oth": OTH, "mid": MID, "top": top_mid("o_a.bi", "o_b.bi")}
    vet, rtl = build(tmp_path, files)
    replace(vet, rtl / "top.sv", b".x(o_a.bi)", b".x(arr[0])")
    result = vet.finish()
    assert [(k, p) for k, p, _ in unexpected(result)] == [("connection-changed", "top.m")], result.report()


@pytest.mark.parametrize("prefix", ["$root.top.", "top."], ids=["root", "upward"])
def test_a_name_outside_the_scope_is_recorded_as_its_full_path(tmp_path, prefix):
    mid = MID.replace(".p(x)", f".p({prefix}o_a.bi)")
    files = {"ifc": IFC, "uses": USES, "oth": OTH, "mid": mid, "top": top_mid("o_a.bi", "o_b.bi")}
    vet, rtl = build(tmp_path, files)
    assert vet.session.loaded.snapshot()["top.m.u"].connections["p"] == "top.o_a.bi"
    replace(vet, rtl / "mid.sv", f"{prefix}o_a.bi".encode(), f"{prefix}o_b.bi".encode())
    result = vet.finish()
    assert ("connection-changed", "top.m.u", "p") in unexpected(result), result.report()
