"""A read-only helper that turns hdl-bag names into names and indices of the generated design (phase 7c, #45).

The owner decided on 2026-12-25: the helper is read-only and used inside a script; it adds no operation. hdl-vet does
not import hdl-bag. The generated package and `bag_outputs.json` hold no table from a slave name to its index, so
the helper reads the index from the elaborated design, through slang.

hdl-bag places each bus as an instance `u_<bus>` of a bus template and connects slave port i of it in the wrapper
around it: `assign wdt0_apb4_psel = u_aon_apb_m_psel[0];`. The left side is a signal of the wrapper whose name starts
with the name of the slave and `_`, or, for a bridge, with `<bus>_2_<slave>_` (`ahb_bus_2_br_ahb2aon_hsel`), or,
for a slave behind an adapter, with `<bus>_<adapter>_2_<slave>_` (`main_xbar_cut_2_ddr0_awaddr`, one adapter part).
After the prefix the name has at most one more part and then the last part of the bus net's name (`apb4_psel` for
`u_aon_apb_m_psel`), so the slave `timer` does not match `timer_hi_apb4_psel`. The right
side selects element i of a net that an output port of the bus instance drives, maybe with more selects after it
(`u_ahb_bus_m_haddr[0][15:0]`).

BG1 `Bag(vet)` gives the helper. `bag.buses()` gives the names of the buses: each instance `u_<bus>` in the design
    whose output port drives a net that a continuous assignment of the wrapper selects with a constant index.
BG2 `bag.bus_path(bus)` gives the hierarchical path of the instance of the bus.
BG3 `bag.slave_index(slave, bus=None)` gives the index of the slave port that `slave` is connected to. Every such
    assignment of the slave on that bus must name the same index.
BG4 Refused with `BagError` (a `VetError`), with a message that starts with `bag: `: a bus or a slave that is not
    found, a slave on more than one bus when `bus` is not given, and a slave whose assignments name two indices.
BG5 The helper reads the design that the session was started on, and changes nothing: the edits of the script do
    not change its answers, and it queues no edit.
BG6 On the corpus designs demo_ss-flat and demo_ss-sv-interface, the answers equal the "Index | Port" tables of the
    generated `doc/port_map.md` for every slave of every bus, and each master of a bus that is not also its slave is
    refused for that bus.
"""

from __future__ import annotations

import os
import re

import pytest

import corpus
from hdl_vet.bag import Bag, BagError
from hdl_vet.ops import Vet
from hdl_vet.ops.common import VetError
from hdl_vet.session import Session
from override_design import Design
from repo import REPO

MUX = (
    "module mux #(parameter int N = 2, parameter int NoSlaves = N) (input logic [7:0] a, output logic [N-1:0] m_psel, "
    "output logic [N-1:0][7:0] m_data);\n"
    "  for (genvar i = 0; i < N; i++) begin : g\n    assign m_psel[i] = a[i];\n    assign m_data[i] = a;\n  end\n"
    "endmodule\n"
)
TOP = (
    "module top (input logic [7:0] a, output logic wdt0_apb_psel, output logic [7:0] wdt0_apb_data,\n"
    "            output logic rtc0_apb_psel, output logic [7:0] rtc0_apb_data, output logic tmr0_axi_psel,\n"
    "            output logic per_2_br0_psel, output logic [3:0] per_2_br0_data, output logic aon_cut_2_cut0_psel,\n"
    "            output logic wdt0_hi_apb_psel);\n"
    "  logic [1:0] u_aon_m_psel;\n  logic [1:0][7:0] u_aon_m_data;\n  logic [1:0] u_per_m_psel;\n"
    "  mux #(.N(2)) u_aon (.a(a), .m_psel(u_aon_m_psel), .m_data(u_aon_m_data));\n"
    "  logic [1:0][7:0] u_per_m_data;\n  mux #(.N(2)) u_per (.a(a), .m_psel(u_per_m_psel), .m_data(u_per_m_data));\n"
    "  assign wdt0_apb_psel = u_aon_m_psel[1];\n  assign wdt0_apb_data = u_aon_m_data[1];\n"
    "  assign rtc0_apb_psel = u_aon_m_psel[0];\n  assign rtc0_apb_data = u_aon_m_data[0];\n"
    "  assign tmr0_axi_psel = u_per_m_psel[1];\n"
    "  assign aon_cut_2_cut0_psel = u_aon_m_psel[1];\n  assign wdt0_hi_apb_psel = u_aon_m_psel[0];\n"
    "  assign per_2_br0_psel = u_per_m_psel[0];\n  assign per_2_br0_data = u_per_m_data[0][3:0];\n"
    "endmodule\n"
)


def bag_of(tmp_path, top=TOP):
    v = Design(tmp_path / "d", {"mux": MUX, "top": top}).vet()
    return v, Bag(v)


def test_the_buses_are_found(tmp_path):
    """BG1, BG2."""
    _, bag = bag_of(tmp_path)
    assert sorted(bag.buses()) == ["aon", "per"]
    assert bag.bus_path("aon") == "top.u_aon"


@pytest.mark.parametrize(
    ("slave", "bus", "index"),
    [("wdt0", None, 1), ("rtc0", "aon", 0), ("tmr0", None, 1), ("br0", None, 0), ("cut0", None, 1)],
)
def test_a_slave_index_is_read_from_the_design(tmp_path, slave, bus, index):
    """BG3."""
    _, bag = bag_of(tmp_path)
    assert bag.slave_index(slave, bus=bus) == index


def test_a_slave_on_two_buses_needs_the_bus(tmp_path):
    """BG3, BG4."""
    top = TOP.replace("output logic tmr0_axi_psel,", "output logic tmr0_axi_psel, output logic wdt0_axi_psel,").replace(
        "endmodule\n", "  assign wdt0_axi_psel = u_per_m_psel[0];\nendmodule\n"
    )
    _, bag = bag_of(tmp_path, top)
    with pytest.raises(BagError, match=r"^bag: .*wdt0"):
        bag.slave_index("wdt0")
    assert bag.slave_index("wdt0", bus="aon") == 1
    assert bag.slave_index("wdt0", bus="per") == 0


@pytest.mark.parametrize(
    "call",
    [lambda b: b.slave_index("nosuch"), lambda b: b.slave_index("wdt0", bus="nosuch"), lambda b: b.bus_path("nosuch")],
    ids=["slave", "bus_of_slave", "bus"],
)
def test_what_is_not_found_is_refused(tmp_path, call):
    """BG4."""
    _, bag = bag_of(tmp_path)
    with pytest.raises(BagError, match=r"^bag: .*nosuch"):
        call(bag)


def test_two_indices_for_one_slave_are_refused(tmp_path):
    """BG4: the data of wdt0 goes to element 0, its select to element 1."""
    _, bag = bag_of(
        tmp_path, TOP.replace("assign wdt0_apb_data = u_aon_m_data[1];", "assign wdt0_apb_data = u_aon_m_data[0];")
    )
    with pytest.raises(BagError, match=r"^bag: .*wdt0"):
        bag.slave_index("wdt0")


def test_a_bag_error_is_a_vet_error():
    """BG4."""
    assert issubclass(BagError, VetError)


def test_the_helper_reads_the_start_and_queues_nothing(tmp_path):
    """BG5."""
    d = Design(tmp_path / "d", {"mux": MUX, "top": TOP})
    v = d.vet()
    bag = Bag(v)
    v.module("top").add_port("p_i", "input")
    assert bag.slave_index("wdt0") == 1
    assert sorted(d.changed(v)) == ["top"]
    e = Design(tmp_path / "e", {"mux": MUX, "top": TOP})
    v2 = e.vet()
    Bag(v2).slave_index("wdt0")
    assert e.changed(v2) == set()


# BG6: corpus


def _port_map(path):
    """Per (bus, is the slave table), the port names by index, from the generated doc/port_map.md."""
    out: dict[tuple[str | None, bool], dict[str, int]] = {}
    bus = None
    slaves = False
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("## "):
            bus, slaves = line[3:].strip(), False
        elif line.startswith("### "):
            slaves = line.strip() == "### Slave ports"
        elif line.startswith("| ") and (m := re.match(r"\| (\d+) \| (\S+) \|", line)):
            out.setdefault((bus, slaves), {})[m.group(2)] = int(m.group(1))
    return out


@pytest.mark.corpus
@pytest.mark.skipif(
    not corpus.bag_available() and os.environ.get("HDL_VET_REQUIRE_CORPUS") != "1",
    reason="hdl-bag CLI (`bag`) not installed",
)
@pytest.mark.parametrize("design_id", ["demo_ss-flat", "demo_ss-sv-interface"])
def test_the_indices_match_the_port_map_of_hdl_bag(design_id):
    """BG6."""
    (d,) = [d for d in corpus.designs() if d.id == design_id]
    built = d.build(REPO / ".corpus")
    bag = Bag(Vet(Session(built.filelist, top=built.top)))
    want = _port_map(built.filelist.parent / "doc" / "port_map.md")
    assert want
    for (bus, slave_table), ports in want.items():
        for name, index in ports.items():
            if slave_table:
                assert bag.slave_index(name, bus=bus) == index, (bus, name)
            elif name not in want.get((bus, True), {}):
                with pytest.raises(BagError):
                    bag.slave_index(name, bus=bus)


def test_the_path_of_a_bus_with_two_instances_is_refused(tmp_path):
    """BG2, BG4: the wrapper `top` of the bus `aon` is placed twice."""
    outer = (
        "module outer (input logic [7:0] a, output logic [1:0] w);\n"
        "  top u_a (.a(a), .wdt0_apb_psel(w[0]));\n  top u_b (.a(a), .wdt0_apb_psel(w[1]));\nendmodule\n"
    )
    d = Design(tmp_path / "d", {"mux": MUX, "top": TOP, "outer": outer})
    bag = Bag(Vet(Session(d.filelist, top="outer")))
    with pytest.raises(BagError, match=r"^bag: .*aon"):
        bag.bus_path("aon")
