"""A net that several statements drive, each a part of it (phase 9, item (g), decision 33).

`override_net` and `insert_cell_on_net` refused a net with more than one driver. The phase 9 spike found
outputs of struct type driven field by field in four corpus modules (7 and 28 drivers), for example
`src_resp_o` of `axi_cdc_src`, whose fields are the output pins of five instances. These rules replace the
"split" entry of the refusals O3 (tests/ops/test_override.py) and I3 (tests/ops/test_insert_cell.py).

RULES

PD1 A net whose drivers are several statements, each driving a part of it, is accepted when each bit has
    exactly one driver and each driver is an `assign` whose left side is that part (a field, a bit or a
    range, or a part of a field) or an instance output pin connected to that part. Every driver then drives
    the same part of the kept signal: `assign r_o.d = b;` becomes `assign r_o_pre.d = b;`, and
    `.y(r_o.v)` becomes `.y(r_o_pre.v)`. The rest is as for one driver (O2): the kept signal is declared
    with the type and width of the net, and `assign net = enable ? value : keep;` drives the net.
PD2 Refused when called, with a VetError that starts with "override_net <module>: " (or
    "insert_cell_on_net <module>: ") and names the net, and nothing queued:
    - a bit with two drivers, or a bit with none;
    - a part driven in an `always` block;
    - a part driven in a generate block (a stated limit);
    - a driver that writes the part together with another signal, as `assign {q_o[3:2], x} = ...;` or
      `.y({q_o[3], x})`.
PD3 With the enable at 0 the sign-off proves the module, for a struct and for bit ranges.
PD4 A second run is skipped (O4).
PD5 `insert_cell_on_net` accepts the same nets: the partial drivers drive the kept signal, `data_in` of the
    cell reads it and `data_out` drives the net.
PD6 In the corpus, `override_net` of `src_resp_o` in `axi_cdc_src`, with a new enable tied to 0 in every
    host, signs off.

STATED LIMIT

- A part driven in a generate block is refused (PD2).
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from hdl_vet import equiv
from hdl_vet.ops import Vet, VetError
from hdl_vet.session import Session

WHY = "the reviewer looked at it"
needs_yosys = pytest.mark.skipif(not equiv.available(), reason="Yosys (hdl-vet[equiv]) is not installed")

PKG = "package pkg;\n  typedef struct packed {\n    logic       v;\n    logic [1:0] d;\n  } r_t;\nendpackage\n"
SRC = "module src (input logic a, output logic y);\n  assign y = ~a;\nendmodule\n"
ISO = (
    "module iso (input logic [3:0] d_i, input logic en_i, output logic [3:0] q_o);\n"
    "  assign q_o = en_i ? 4'h0 : d_i;\nendmodule\n"
)
PORTS = "input logic a, input logic [1:0] b, output pkg::r_t r_o, output wire [3:0] q_o"
BODY = "  src u_v (.a(a), .y(r_o.v));\n  assign r_o.d = b;\n  assign q_o[1:0] = b;\n  assign q_o[3:2] = ~b;\n"


def vet_of(tmp_path: Path, body: str = BODY) -> tuple[Vet, Path]:
    root = tmp_path / "design"
    (root / "rtl").mkdir(parents=True)
    files = {"pkg": PKG, "src": SRC, "iso": ISO, "m": f"module m ({PORTS});\n{body}endmodule\n"}
    for name, text in files.items():
        (root / "rtl" / f"{name}.sv").write_bytes(text.encode())
    (root / "design.f").write_bytes("".join(f"rtl/{n}.sv\n" for n in files).encode())
    return Vet(Session(root / "design.f", top="m")), root / "rtl" / "m.sv"


def m_of(vet: Vet):
    """The module `m`, with the enable that the run adds."""
    m = vet.module("m")
    m.add_port("test_en_i", "input")  # skipped when it is there
    return m


def text(vet: Vet, path: Path) -> str:
    vet.session.refresh()
    return vet.text(path).decode()


@pytest.fixture
def no_yosys(monkeypatch):
    monkeypatch.setattr(equiv, "available", lambda: False)


# --- PD1 -------------------------------------------------------------------------------------------


def test_the_fields_of_a_struct_drive_the_kept_signal(tmp_path, no_yosys):
    vet, path = vet_of(tmp_path)
    m_of(vet).override_net("r_o", "'0", enable="test_en_i", waiver=WHY)
    t = text(vet, path)
    assert re.search(r"pkg::r_t\s+r_o_pre;", t), t
    assert "src u_v (.a(a), .y(r_o_pre.v));" in t, t
    assert "assign r_o_pre.d = b;" in t, t
    assert "assign r_o = test_en_i ? '0 : r_o_pre;" in t, t
    assert "assign r_o.d" not in t and ".y(r_o.v)" not in t, t


def test_bit_ranges_drive_the_kept_signal(tmp_path, no_yosys):
    vet, path = vet_of(tmp_path)
    m_of(vet).override_net("q_o", "4'h0", enable="test_en_i", waiver=WHY)
    t = text(vet, path)
    assert "assign q_o_pre[1:0] = b;" in t and "assign q_o_pre[3:2] = ~b;" in t, t
    assert "assign q_o = test_en_i ? 4'h0 : q_o_pre;" in t, t


def test_a_part_of_a_field_is_a_part(tmp_path, no_yosys):
    body = (
        "  src u_v (.a(a), .y(r_o.v));\n  assign r_o.d[0] = b[0];\n  assign r_o.d[1] = b[1];\n  assign q_o = {b, b};\n"
    )
    vet, path = vet_of(tmp_path, body)
    m_of(vet).override_net("r_o", "'0", enable="test_en_i", waiver=WHY)
    t = text(vet, path)
    assert "assign r_o_pre.d[0] = b[0];" in t and "assign r_o_pre.d[1] = b[1];" in t, t


# --- PD2 -------------------------------------------------------------------------------------------

Q = "  assign r_o = '0;\n"
R = "  assign q_o = {b, b};\n"
REFUSED = {
    "a bit with two drivers": ("q_o", Q + "  assign q_o[1:0] = b;\n  assign q_o[2:1] = b;\n  assign q_o[3] = a;\n"),
    "a bit with no driver": ("q_o", Q + "  assign q_o[1:0] = b;\n"),
    "a part in an always block": ("r_o", R + "  assign r_o.d = b;\n  always_comb r_o.v = a;\n"),
    "a part in a generate block": (
        "q_o",
        Q + "  for (genvar i = 0; i < 4; i++) begin : g\n    assign q_o[i] = a;\n  end\n",
    ),
    "a part written with another signal": (
        "q_o",
        Q + "  logic x;\n  assign q_o[1:0] = b;\n  assign {q_o[3:2], x} = {b, a};\n",
    ),
    "a pin written with another signal": (
        "q_o",
        Q + "  logic x;\n  assign q_o[2:0] = {b, a};\n  src u_w (.a(a), .y({q_o[3], x}));\n",
    ),
}


@pytest.mark.parametrize(("net", "body"), REFUSED.values(), ids=list(REFUSED))
def test_a_net_that_cannot_be_split_is_refused(tmp_path, no_yosys, net, body):
    vet, path = vet_of(tmp_path, body)
    m = m_of(vet)
    before = text(vet, path)
    with pytest.raises(VetError) as caught:
        m.override_net(net, "'0", enable="test_en_i", waiver=WHY)
    message = str(caught.value)
    assert message.startswith("override_net m: ") and net in message, message
    assert text(vet, path) == before


def test_a_bit_with_two_drivers_is_refused_by_insert_cell_on_net_too(tmp_path, no_yosys):
    vet, _ = vet_of(
        tmp_path, Q + "  logic [1:0] h;\n  assign q_o[1:0] = b;\n  assign q_o[3:2] = b;\n  assign q_o[2] = a;\n"
    )
    with pytest.raises(VetError) as caught:
        m_of(vet).insert_cell_on_net(
            "q_o", "iso", name="u_iso", data_in="d_i", data_out="q_o", enable_pin="en_i", enable="test_en_i", waiver=WHY
        )
    assert str(caught.value).startswith("insert_cell_on_net m: "), caught.value


# --- PD3 -------------------------------------------------------------------------------------------


@needs_yosys
@pytest.mark.equiv
@pytest.mark.parametrize(("net", "value"), [("r_o", "'0"), ("q_o", "4'h0")])
def test_the_sign_off_proves_the_module(tmp_path, net, value):
    vet, _ = vet_of(tmp_path)
    m_of(vet).override_net(net, value, enable="test_en_i")
    result = vet.finish()
    assert result.ok, result.report()
    assert [(r.module, r.status) for r in result.equivalence] == [("m", "proved")], result.report()


# --- PD4 -------------------------------------------------------------------------------------------


def test_a_second_run_is_skipped(tmp_path, no_yosys):
    vet, path = vet_of(tmp_path)
    m_of(vet).override_net("r_o", "'0", enable="test_en_i", waiver=WHY)
    once = text(vet, path)
    m_of(vet).override_net("r_o", "'0", enable="test_en_i", waiver=WHY)
    assert text(vet, path) == once
    assert [(r.op, r.status) for r in vet.log][-1] == ("override_net", "skipped"), vet.log


# --- PD5 -------------------------------------------------------------------------------------------


def test_insert_cell_on_net_moves_the_parts(tmp_path, no_yosys):
    vet, path = vet_of(tmp_path)
    m_of(vet).insert_cell_on_net(
        "q_o", "iso", name="u_iso", data_in="d_i", data_out="q_o", enable_pin="en_i", enable="test_en_i", waiver=WHY
    )
    t = text(vet, path)
    assert "assign q_o_pre[1:0] = b;" in t and "assign q_o_pre[3:2] = ~b;" in t, t
    assert re.search(r"iso\s+u_iso\s*\(", t), t
    assert re.search(r"\.d_i\s*\(\s*q_o_pre\s*\)", t) and re.search(r"\.q_o\s*\(\s*q_o\s*\)", t), t


@needs_yosys
@pytest.mark.equiv
def test_insert_cell_on_net_of_parts_is_proved(tmp_path):
    vet, _ = vet_of(tmp_path)
    m_of(vet).insert_cell_on_net(
        "q_o", "iso", name="u_iso", data_in="d_i", data_out="q_o", enable_pin="en_i", enable="test_en_i"
    )
    result = vet.finish()
    assert result.ok, result.report()
    assert [(r.module, r.status) for r in result.equivalence] == [("m", "proved")], result.report()


# --- PD6 -------------------------------------------------------------------------------------------


def hosts(vet: Vet, name: str) -> list[tuple[str, str]]:
    """(host module, block-qualified instance name) of every instance of `name`."""
    out = []
    snap = vet._snap()
    for p in vet.module_paths(name):
        parts = p.split(".")
        for k in range(len(parts) - 1, 0, -1):
            parent = ".".join(parts[:k])
            if parent in snap:
                out.append((snap[parent].module, ".".join(parts[k:])))
                break
    return sorted(set(out))


@pytest.mark.corpus
@needs_yosys
@pytest.mark.equiv
def test_a_struct_output_of_the_corpus_signs_off():
    import corpus  # tests/support

    (d,) = [d for d in corpus.designs() if d.id == "demo_ss-flat"]
    built = d.build(Path(__file__).resolve().parents[2] / ".corpus")
    vet = Vet(Session(built.filelist, top=built.top))

    def mod(name: str):
        return vet.module(name, instances=len(vet.module_paths(name)) or None)

    mod("axi_cdc_src").add_port("test_en_i", "input")
    counts: dict[tuple[str, str], int] = {}
    for host, inst in hosts(vet, "axi_cdc_src"):
        key = (host, re.sub(r"\[\d+\]", "", inst))
        counts[key] = counts.get(key, 0) + 1
    for (host, inst), n in counts.items():
        mod(host).instance(inst, copies=n).connect("test_en_i", "1'b0")
    mod("axi_cdc_src").override_net("src_resp_o", "'0", enable="test_en_i")
    result = vet.finish()
    assert result.ok, result.report()
