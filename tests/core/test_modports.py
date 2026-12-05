"""The modport of a connection and the type of an interface port at sign-off (#124).

An interface port was recorded as `("interface", 0)` and its connection as the name of the interface
instance alone. So a raw edit that swapped the modport passed the sign-off (reproduced on `main` at
`f218b6a`):

    uses u_u (.p(bi.src), .o(y));       // -> .p(bi.snk)

    sign-off ok = True    changes = []    new diagnostics = 0

A modport reverses directions, so the edit changes which side drives which signal.

OWNER DECISION, 2026-11-29

Record the modport of the connection in its own field, with its own kind (`modport-changed`), and
record the interface type of the port in place of `("interface", 0)`. Both gaps in one part.

Measured by the planner (pyslang 12.1.0): the connection of an interface port gives `ifaceConn`, a
pair of the interface instance and the modport, also when the modport comes from the declaration of
the port (`bus_if.snk q` connected to `bj`). An `InterfacePort` gives `interfaceDef` (None for a
generic `interface` port) and `modport` (the name written in the port declaration, or "").

RULES

M1 The snapshot of an instance (`InstanceSnap.modports`) maps each interface port to the name of the
   modport of its connection, "" when the connection has none.
M2 A modport that differs is a change of the kind `modport-changed`, with the port in `name` and the
   two modport names in `before` and `after`. The sign-off fails without an expectation, and
   `Vet.expect("modport-changed", ...)` covers it. A port that is added or removed reports no
   `modport-changed` (the change of the port is reported). M5 of the review: a changed module does
   not hide it.
M3 The type of an interface port is recorded in `port_types` as `interface NAME`, or
   `interface NAME.MODPORT` when the declaration names a modport, or `interface` for a generic port.
   `ports` keeps `("interface", 0)`, which the operations read. Another type is a
   `port-type-changed`.
M4 `Instance.connect` that changes the modport of an interface port is covered for
   `modport-changed` of that port (M8 of the review: a permit, decided by no text).

STATED LIMITS

- The parameters of the interface instance that is connected are not part of the type of the port.
  Another instance is a `connection-changed` (M6 of the review).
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
    "interface other_if;\n"
    "  logic v, w;\n"
    "  modport src (output v, input w);\n"
    "endinterface\n"
)
USES = "module uses (bus_if p, bus_if.snk q, interface g, output logic o);\n  assign o = p.w;\nendmodule\n"
TOP = (
    "module top (output logic y);\n"
    "  bus_if bi ();\n"
    "  bus_if bj ();\n"
    "  bus_if bk ();\n"
    "  assign bi.v = 1'b1;\n"
    "  assign bi.w = 1'b0;\n"
    "  uses u_u (.p(bi.src), .q(bj), .g(bk.snk), .o(y));\n"
    "endmodule\n"
)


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


def changes(result, kind: str) -> list[tuple[str, str, str | None, str | None]]:
    return sorted((c.path, c.name, c.before, c.after) for c in result.changes if c.kind == kind)


def unexpected(result) -> list[tuple[str, str, str]]:
    return sorted((c.kind, c.path, c.name) for c in result.unexpected_changes)


FILES = {"ifc": IFC, "uses": USES, "top": TOP}

# --- M1, M3 -----------------------------------------------------------------------------------------


def test_the_snapshot_records_the_modports_and_the_interface_types(tmp_path):
    vet, _ = build(tmp_path, FILES)
    snap = vet.session.loaded.snapshot()["top.u_u"]
    assert snap.modports == {"p": "src", "q": "snk", "g": "snk"}
    assert snap.ports["p"] == ("interface", 0)
    assert {p: snap.port_types[p] for p in ("p", "q", "g")} == {
        "p": "interface bus_if",
        "q": "interface bus_if.snk",
        "g": "interface",
    }


# --- M2 ---------------------------------------------------------------------------------------------


def test_a_swapped_modport_is_reported_and_needs_an_expectation(tmp_path):
    """The issue: `.p(bi.src)` to `.p(bi.snk)` passed with no change."""
    vet, rtl = build(tmp_path, FILES)
    replace(vet, rtl / "top.sv", b".p(bi.src)", b".p(bi.snk)")
    result = vet.finish()
    assert changes(result, "modport-changed") == [("top.u_u", "p", "src", "snk")], result.report()
    assert unexpected(result) == [("modport-changed", "top.u_u", "p")]
    assert not result.ok


def test_a_modport_that_is_dropped_is_reported(tmp_path):
    vet, rtl = build(tmp_path, FILES)
    replace(vet, rtl / "top.sv", b".g(bk.snk)", b".g(bk)")
    result = vet.finish()
    assert changes(result, "modport-changed") == [("top.u_u", "g", "snk", "")], result.report()


def test_an_expectation_covers_the_change(tmp_path):
    vet, rtl = build(tmp_path, FILES)
    replace(vet, rtl / "top.sv", b".p(bi.src)", b".p(bi.snk)")
    vet.expect("modport-changed", "top.u_u", "p")
    result = vet.finish()
    assert result.ok, result.report()


def test_an_unchanged_design_reports_nothing(tmp_path):
    vet, rtl = build(tmp_path, FILES)
    replace(vet, rtl / "top.sv", b".p(bi.src)", b".p( bi.src )")
    result = vet.finish()
    assert changes(result, "modport-changed") == [], result.report()


# --- M3 ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("old", "new", "port", "before", "after"),
    [
        (b"bus_if.snk q", b"bus_if q", "q", "interface bus_if.snk", "interface bus_if"),
        (b"interface g", b"bus_if g", "g", "interface", "interface bus_if"),
    ],
    ids=["modport", "generic"],
)
def test_another_interface_type_is_a_port_type_change(tmp_path, old, new, port, before, after):
    vet, rtl = build(tmp_path, FILES)
    replace(vet, rtl / "uses.sv", old, new)
    result = vet.finish()
    assert ("top.u_u", port, before, after) in changes(result, "port-type-changed"), result.report()


# --- M4 ---------------------------------------------------------------------------------------------


def test_connect_that_changes_the_modport_expects_it(tmp_path):
    vet, _ = build(tmp_path, FILES)
    vet.module("top").instance("u_u").connect("p", "bi.snk", "bi.src", waiver=WHY)
    result = vet.finish()
    assert changes(result, "modport-changed") == [("top.u_u", "p", "src", "snk")], result.report()
    assert unexpected(result) == [], result.report()
    assert result.ok, result.report()
