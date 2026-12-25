"""Rules for the hdl-bag helper from its review (phase 7c, #45). The worst result is a wrong index given as an answer.

BG7 Only a net that the bus instance connects to an output port whose name starts with `m_` (the side of the bus
    that drives its slaves) gives a slave index. A master of the bus, connected through `s_` ports, is not a slave:
    `slave_index` of a master name is refused.
BG8 Between the slave name and the last part of the net's name, the left name has at most one more part, and that
    part is one of the protocol words `ahb`, `apb`, `apb3`, `apb4`, `axi` and `axil`. So `uart_0_psel` is not a
    signal of the slave `uart`, and `aon_2_br_ahb2aon_psel` is not a signal of the slave `br`.
BG9 The index is a position only when the select is plain: the instance connects the whole net (a name, not a slice
    or a concatenation) to the port, and both the net and the port have a packed outermost range `[N-1:0]`. A tap
    in any other form makes `slave_index` refuse the slave it names, and `buses()` does not count its bus.
BG10 A constant index that is written with a size (`[1'b1]`) or through a sized parameter is read by its value.
BG11 Every read of a net that the bus instance drives through an `m_` output port counts, wherever it is in the
    module of the instance and in whatever form: the connection to the bus port itself is the only read that is
    not a tap. A read that is not a plain tap (a member or a part of the left side, a cast, a condition, an alias, an
    `always` block, a variable index, a hierarchical name of the port) makes every slave of that bus refused, and
    the bus is not in `buses()`. Found in the second review: such reads were skipped, so the index of a slave was
    checked only over the taps that could be read.
BG12 An instance is a bus only when its module has an integer parameter `NoSlaves`, as the hdl-bag bus templates
    have, and each `m_` output port that gives a tap has the outermost range `[NoSlaves-1:0]`. An `m_` port of
    another width gives no slave index. Found in the second review: a 32-bit `m_` output of an adapter or a shared
    bus signal was read as 32 slave ports.
BG13 Without `bus`, `slave_index` is refused when any bus of the design is unreadable (BG9, BG11): the slave could
    be on that bus too, and its index there is not known.
BG14 A bus net that is also a port of its module, or that another module reads by a hierarchical name, makes the
    bus unreadable: it is read where the helper does not look.
BG15 The reads of BG11 are counted over the whole elaborated design, by the symbol of the net: nested modules and
    programs, checker instances, port expressions of a module header (`.p(expr)`), every body. Found in the third
    review: reads in a nested module, a program and an explicit port expression were not counted.
BG16 A tap counts only when its left side is declared directly in the module of the bus instance, not in a generate
    block or other scope inside it. A bus with a tap whose left side is declared elsewhere is unreadable. Found in
    the third review: a net in a generate block with the name of the slave's signal was read as the slave.
BG17 A tap counts only when its left side is a variable that nothing else writes: not a net (a `wire`, `wor` or
    `tri` can have a second driver, a strength or an `alias`), and no other write to it anywhere in the design (a
    procedural assignment, a `force`, a hierarchical write, an instance output). Otherwise the bus is unreadable.
BG18 The parent of a bus has no header port of the form `.name(expr)`. Otherwise the bus is unreadable: the outside
    sees `name`, and it can carry another signal than the variable of that name.
BG19 The plain form `<slave>_<protocol>_<signal>` has exactly one protocol part. The bridge forms `<bus>_2_<slave>_`
    and `<bus>_<adapter>_2_<slave>_` have none, or exactly one (the nested form that hdl-bag writes,
    `ahb_bus_2_br_ahb2aon_ahb_hsel`). Found in the fourth review: `xbar_2_periph_apb_psel` answered for a slave
    `periph`.
BG20 Each left name is read in every form of BG19. A left name with more than one reading names no slave, and every
    slave that it could name is refused on that bus. Found in the fifth review: `ahb_bus_2_br_ahb_psel` reads as
    the bridge slave `br_ahb` and as the nested-bridge slave `br`, and one was answered with the index of the other.
BG21 A module of a bus with a `specify` block makes its buses unreadable: a timing check writes its notifier, which
    the count of BG17 does not see.
BG22 Every tap of a bus whose left name does not start with `unused_` (the sinks that hdl-bag writes) has at least one
    reading. A tap with none makes the bus unreadable: its slave is named in a form the helper does not know, and
    another name could be read as that slave. Found in the sixth review: with the protocol-first names that hdl-bag
    also writes (`apb3_p0_psel`), `apb3_ctl_apb_psel` answered for the slave of `apb3_apb3_ctl_psel`.
BG23 The signal part of a name is the name of the `m_` port without `m_` and without a final `_o` (`p_sel` for
    `m_p_sel`, `psel` for the hdl-bag port `m_psel_o`), not the last part of the net name.

The index is the port of the bus whose signal in the wrapper has the name of the slave. hdl-bag connects the slave
outside the wrapper; what the outside does with that signal is not checked.
"""

from __future__ import annotations

import pytest

from hdl_vet.bag import Bag, BagError
from override_design import Design

MUX = (
    "module mux #(parameter int N = 2, parameter int NoSlaves = N) (input logic [7:0] a, output logic [N-1:0] m_psel,\n"
    "                                   output logic [N-1:0] s_rdata);\n"
    "  assign m_psel = a[N-1:0];\n  assign s_rdata = a[N-1:0];\nendmodule\n"
)


def bag_of(tmp_path, body, ports="output logic x0, output logic x1, output logic x2", mux=MUX):
    top = f"module top (input logic [7:0] a, {ports});\n{body}endmodule\n"
    return Bag(Design(tmp_path / "d", {"mux": mux, "top": top}).vet())


INST = "  logic [1:0] u_aon_m_psel;\n  logic [1:0] u_aon_s_rdata;\n" + (
    "  mux #(.N(2)) u_aon (.a(a), .m_psel(u_aon_m_psel), .s_rdata(u_aon_s_rdata));\n"
)


def test_a_master_is_not_a_slave(tmp_path):
    """BG7."""
    bag = bag_of(
        tmp_path,
        INST + "  assign mcu0_ahb_hrdata = u_aon_s_rdata[0];\n  assign wdt0_apb_psel = u_aon_m_psel[1];\n",
        "output logic mcu0_ahb_hrdata, output logic wdt0_apb_psel",
    )
    assert bag.slave_index("wdt0") == 1
    with pytest.raises(BagError, match=r"^bag: .*mcu0"):
        bag.slave_index("mcu0")
    with pytest.raises(BagError, match=r"^bag: .*mcu0"):
        bag.slave_index("mcu0", bus="aon")


@pytest.mark.parametrize(
    ("left", "asked"),
    [("uart_0_psel", "uart"), ("aon_2_br_ahb2aon_psel", "br"), ("aon_cut_2_ddr_0_psel", "ddr")],
)
def test_a_prefix_of_a_slave_name_is_not_the_slave(tmp_path, left, asked):
    """BG8."""
    bag = bag_of(tmp_path, INST + f"  assign {left} = u_aon_m_psel[1];\n", f"output logic {left}")
    with pytest.raises(BagError, match=rf"^bag: .*{asked}"):
        bag.slave_index(asked)


def test_the_full_slave_name_with_a_protocol_part_is_found(tmp_path):
    """BG8."""
    bag = bag_of(tmp_path, INST + "  assign uart_0_apb3_psel = u_aon_m_psel[1];\n", "output logic uart_0_apb3_psel")
    assert bag.slave_index("uart_0") == 1


@pytest.mark.parametrize(
    ("decl", "connect", "select"),
    [
        ("logic [2:1] u_aon_m_psel;", "u_aon_m_psel", "u_aon_m_psel[1]"),
        ("logic [0:1] u_aon_m_psel;", "u_aon_m_psel", "u_aon_m_psel[0]"),
        ("logic [1:-1] u_aon_m_psel;", "u_aon_m_psel[1:0]", "u_aon_m_psel[0]"),
        ("logic u_aon_m_psel [1:0];", "{u_aon_m_psel[1], u_aon_m_psel[0]}", "u_aon_m_psel[1]"),
        ("logic [3:0] u_aon_m_psel;", "u_aon_m_psel[3:2]", "u_aon_m_psel[2]"),
        ("logic [0:0] u_aon_hi; logic [0:0] u_aon_m_psel;", "{u_aon_hi, u_aon_m_psel}", "u_aon_m_psel[0]"),
    ],
    ids=["low_bound", "ascending", "negative", "unpacked", "slice", "concat"],
)
def test_a_select_that_is_not_a_position_is_refused(tmp_path, decl, connect, select):
    """BG9."""
    body = (
        f"  {decl}\n  mux #(.N(2)) u_aon (.a(a), .m_psel({connect}), .s_rdata());\n  assign wdt0_apb_psel = {select};\n"
    )
    bag = bag_of(tmp_path, body, "output logic wdt0_apb_psel")
    with pytest.raises(BagError, match=r"^bag: .*wdt0"):
        bag.slave_index("wdt0")
    assert "aon" not in bag.buses()


def test_a_port_with_a_low_bound_is_refused(tmp_path):
    """BG9."""
    mux = MUX.replace("output logic [N-1:0] m_psel", "output logic [N:1] m_psel").replace(
        "assign m_psel = a[N-1:0];", "assign m_psel = a[N:1];"
    )
    body = "  logic [1:0] u_aon_m_psel;\n  mux #(.N(2)) u_aon (.a(a), .m_psel(u_aon_m_psel), .s_rdata());\n"
    bag = bag_of(tmp_path, body + "  assign wdt0_apb_psel = u_aon_m_psel[1];\n", "output logic wdt0_apb_psel", mux)
    with pytest.raises(BagError, match=r"^bag: .*wdt0"):
        bag.slave_index("wdt0")


@pytest.mark.parametrize("index", ["1'b1", "P", "Q"])
def test_a_sized_constant_index_is_read_by_its_value(tmp_path, index):
    """BG10."""
    body = (
        "  localparam logic [1:0] P = 2'd1;\n  localparam int Q = 1;\n"
        + INST
        + f"  assign wdt0_apb_psel = u_aon_m_psel[{index}];\n"
    )
    bag = bag_of(tmp_path, body, "output logic wdt0_apb_psel")
    assert bag.slave_index("wdt0") == 1
    assert "aon" in bag.buses()


@pytest.mark.parametrize(
    "read",
    [
        "  assign wdt0_apb.psel = u_aon_m_psel[0];\n",
        "  assign wdt0_apb_data[0] = u_aon_m_psel[0];\n",
        "  assign spare = 1'(u_aon_m_psel[0]);\n",
        "  assign spare = a[0] ? u_aon_m_psel[0] : 1'b0;\n",
        "  always_comb spare = u_aon_m_psel[0];\n",
        "  assign spare = u_aon_m_psel[a[0]];\n",
        "  assign spare = u_aon.m_psel[0];\n",
        "  assign spare = u_aon_m_psel[0] & a[1];\n",
    ],
    ids=["member", "part", "cast", "condition", "always", "variable", "hierarchical", "expression"],
)
def test_a_read_that_is_not_a_tap_refuses_the_bus(tmp_path, read):
    """BG11: wdt0 has a plain tap at 1; one other read of the bus net makes the bus unreadable."""
    body = (
        "  typedef struct packed { logic psel; } s_t;\n  s_t wdt0_apb;\n  logic [1:0] wdt0_apb_data;\n  logic spare;\n"
        + INST
        + "  assign wdt0_apb_psel = u_aon_m_psel[1];\n"
        + read
    )
    bag = bag_of(tmp_path, body, "output logic wdt0_apb_psel")
    with pytest.raises(BagError, match=r"^bag: .*wdt0"):
        bag.slave_index("wdt0")
    assert "aon" not in bag.buses()


def test_the_connection_itself_is_not_a_tap(tmp_path):
    """BG11."""
    bag = bag_of(tmp_path, INST + "  assign wdt0_apb_psel = u_aon_m_psel[1];\n", "output logic wdt0_apb_psel")
    assert bag.slave_index("wdt0") == 1
    assert "aon" in bag.buses()


def test_an_instance_without_no_slaves_is_not_a_bus(tmp_path):
    """BG12."""
    mux = MUX.replace(", parameter int NoSlaves = N", "")
    bag = bag_of(tmp_path, INST + "  assign wdt0_apb_psel = u_aon_m_psel[1];\n", "output logic wdt0_apb_psel", mux)
    assert bag.buses() == []
    with pytest.raises(BagError, match=r"^bag: .*wdt0"):
        bag.slave_index("wdt0")


def test_an_m_port_of_another_width_gives_no_index(tmp_path):
    """BG12: `m_bcast` is 8 bits wide on a bus of two slaves."""
    mux = MUX.replace(
        "output logic [N-1:0] s_rdata);", "output logic [N-1:0] s_rdata, output logic [7:0] m_bcast);"
    ).replace("endmodule", "  assign m_bcast = a;\nendmodule")
    body = (
        "  logic [1:0] u_aon_m_psel;\n  logic [7:0] u_aon_m_bcast;\n"
        "  mux #(.N(2)) u_aon (.a(a), .m_psel(u_aon_m_psel), .s_rdata(), .m_bcast(u_aon_m_bcast));\n"
        "  assign gpio_apb_bcast = u_aon_m_bcast[3];\n  assign wdt0_apb_psel = u_aon_m_psel[1];\n"
    )
    bag = bag_of(tmp_path, body, "output logic gpio_apb_bcast, output logic wdt0_apb_psel", mux)
    with pytest.raises(BagError, match=r"^bag: .*gpio"):
        bag.slave_index("gpio")


def test_without_the_bus_an_unreadable_bus_refuses(tmp_path):
    """BG13: wdt0 is plain on `aon`, and `per` has a read that is not a tap."""
    body = (
        INST
        + "  logic [1:0] u_per_m_psel;\n  logic spare;\n"
        + "  mux #(.N(2)) u_per (.a(a), .m_psel(u_per_m_psel), .s_rdata());\n"
        + "  assign wdt0_apb_psel = u_aon_m_psel[1];\n  assign spare = 1'(u_per_m_psel[0]);\n"
    )
    bag = bag_of(tmp_path, body, "output logic wdt0_apb_psel")
    with pytest.raises(BagError, match=r"^bag: .*wdt0"):
        bag.slave_index("wdt0")
    assert bag.slave_index("wdt0", bus="aon") == 1


def test_a_bus_net_that_is_a_port_makes_the_bus_unreadable(tmp_path):
    """BG14."""
    body = (
        "  mux #(.N(2)) u_aon (.a(a), .m_psel(u_aon_m_psel), .s_rdata());\n  assign wdt0_apb_psel = u_aon_m_psel[1];\n"
    )
    bag = bag_of(tmp_path, body, "output logic wdt0_apb_psel, output logic [1:0] u_aon_m_psel")
    with pytest.raises(BagError, match=r"^bag: .*wdt0"):
        bag.slave_index("wdt0", bus="aon")


def test_a_hierarchical_read_from_another_module_makes_the_bus_unreadable(tmp_path):
    """BG14: `probe` reads `top.u_aon_m_psel` by its hierarchical name."""
    top = (
        "module top (input logic a_i, output logic wdt0_apb_psel, output logic p);\n"
        "  logic [7:0] a;\n  assign a = {8{a_i}};\n"
        + INST
        + "  assign wdt0_apb_psel = u_aon_m_psel[1];\n  probe u_probe (.p(p));\nendmodule\n"
    )
    probe = "module probe (output logic p);\n  assign p = top.u_aon_m_psel[0];\nendmodule\n"
    bag = Bag(Design(tmp_path / "d", {"mux": MUX, "probe": probe, "top": top}).vet())
    with pytest.raises(BagError, match=r"^bag: .*wdt0"):
        bag.slave_index("wdt0", bus="aon")


def _top(extra_ports, body):
    return (
        f"module top (input logic [7:0] a{extra_ports});\n"
        + INST
        + "  assign wdt0_apb_psel = u_aon_m_psel[1];\n"
        + body
        + "endmodule\n"
    )


@pytest.mark.parametrize(
    ("ports", "body"),
    [
        (
            ", output logic wdt0_apb_psel, output logic o",
            "  module inner (output logic y); assign y = u_aon_m_psel[0]; endmodule\n"
            "  logic p0;\n  inner u_in (.y(p0));\n  assign o = p0;\n",
        ),
        (
            ", output logic wdt0_apb_psel, output logic o",
            "  logic p0;\n  program pg; initial forever #1 p0 = u_aon_m_psel[0]; endprogram\n  assign o = p0;\n",
        ),
        (", output .x(u_aon_m_psel[0]), output logic wdt0_apb_psel", ""),
        (
            ", output logic wdt0_apb_psel",
            "  checker ck(logic x); endchecker\n  ck u_ck(u_aon_m_psel[0] & a[1]);\n",
        ),
    ],
    ids=["nested_module", "program", "explicit_port", "checker"],
)
def test_a_read_anywhere_in_the_design_counts(tmp_path, ports, body):
    """BG15."""
    bag = Bag(Design(tmp_path / "d", {"mux": MUX, "top": _top(ports, body)}).vet())
    with pytest.raises(BagError, match=r"^bag: .*wdt0"):
        bag.slave_index("wdt0", bus="aon")
    assert "aon" not in bag.buses()


def test_a_tap_in_a_generate_block_is_not_the_slave(tmp_path):
    """BG16: the dead `g.wdt0_apb_psel` takes element 1; the port takes element 0."""
    top = (
        "module top (input logic [7:0] a, output logic wdt0_apb_psel);\n"
        + INST
        + "  logic spare;\n  assign spare = u_aon_m_psel[0];\n  assign wdt0_apb_psel = spare;\n"
        "  if (1) begin : g\n    logic wdt0_apb_psel;\n    assign wdt0_apb_psel = u_aon_m_psel[1];\n  end\n"
        "endmodule\n"
    )
    bag = Bag(Design(tmp_path / "d", {"mux": MUX, "top": top}).vet())
    with pytest.raises(BagError, match=r"^bag: .*wdt0"):
        bag.slave_index("wdt0", bus="aon")


@pytest.mark.parametrize(
    ("ports", "body"),
    [
        (
            ", output logic o",
            "  wire wdt0_apb_psel;\n  logic tmp;\n  assign tmp = u_aon_m_psel[0];\n"
            "  assign (weak0, weak1) wdt0_apb_psel = u_aon_m_psel[1];\n  assign wdt0_apb_psel = tmp;\n"
            "  assign o = wdt0_apb_psel;\n",
        ),
        (
            ", output logic o",
            "  wor wdt0_apb_psel;\n  assign wdt0_apb_psel = u_aon_m_psel[1];\n"
            "  assign wdt0_apb_psel = u_aon_m_psel[0];\n"
            "  assign o = wdt0_apb_psel;\n",
        ),
        (
            ", output logic o",
            "  logic wdt0_apb_psel;\n  assign wdt0_apb_psel = u_aon_m_psel[1];\n"
            "  initial force wdt0_apb_psel = a[0];\n  assign o = wdt0_apb_psel;\n",
        ),
    ],
    ids=["strength", "wor", "force"],
)
def test_a_left_side_with_another_writer_is_not_a_tap(tmp_path, ports, body):
    """BG17."""
    top = f"module top (input logic [7:0] a{ports});\n" + INST + body + "endmodule\n"
    bag = Bag(Design(tmp_path / "d", {"mux": MUX, "top": top}).vet())
    with pytest.raises(BagError, match=r"^bag: .*wdt0"):
        bag.slave_index("wdt0", bus="aon")


def test_a_named_header_port_makes_the_bus_unreadable(tmp_path):
    """BG18: outside, `.wdt0_apb_psel` carries element 0."""
    top = (
        "module top (input logic [7:0] a, output .wdt0_apb_psel(x0));\n"
        + INST
        + "  logic wdt0_apb_psel, x0;\n  assign wdt0_apb_psel = u_aon_m_psel[1];\n  assign x0 = u_aon_m_psel[0];\n"
        "endmodule\n"
    )
    bag = Bag(Design(tmp_path / "d", {"mux": MUX, "top": top}).vet())
    with pytest.raises(BagError, match=r"^bag: .*wdt0"):
        bag.slave_index("wdt0", bus="aon")


@pytest.mark.parametrize("asked", ["periph_apb", "periph", "aon_2_periph"])
def test_a_name_with_two_readings_names_no_slave(tmp_path, asked):
    """BG19, BG20: `aon_2_periph_apb_psel` reads as the bridge slave `periph_apb`, the nested-bridge slave `periph`
    and the plain slave `aon_2_periph`."""
    left = "aon_2_periph_apb_psel"
    bag = bag_of(tmp_path, INST + f"  assign {left} = u_aon_m_psel[1];\n", f"output logic {left}")
    with pytest.raises(BagError, match=rf"^bag: .*{asked}"):
        bag.slave_index(asked, bus="aon")


def test_an_ambiguous_name_refuses_the_slave_it_could_name(tmp_path):
    """BG20: `aon_2_br_ahb_psel` could be `br_ahb`, so the clean tap of `br_ahb` does not answer."""
    body = INST + "  assign aon_2_br_ahb_ahb_psel = u_aon_m_psel[0];\n  assign aon_2_br_ahb_psel = u_aon_m_psel[1];\n"
    bag = bag_of(tmp_path, body, "output logic aon_2_br_ahb_ahb_psel, output logic aon_2_br_ahb_psel")
    for asked in ("br_ahb", "br"):
        with pytest.raises(BagError, match=rf"^bag: .*{asked}"):
            bag.slave_index(asked, bus="aon")


def test_a_bridge_name_with_one_reading_is_found(tmp_path):
    """BG19, BG20: `ahb2aon` is no protocol word, so the bridge name has one reading."""
    left = "aon_2_br_ahb2aon_psel"
    bag = bag_of(tmp_path, INST + f"  assign {left} = u_aon_m_psel[1];\n", f"output logic {left}")
    assert bag.slave_index("br_ahb2aon", bus="aon") == 1


def test_a_specify_block_makes_the_bus_unreadable(tmp_path):
    """BG21: the notifier of `$setuphold` writes `wdt0_apb_psel`."""
    body = (
        "  logic tmp;\n" + INST + "  assign wdt0_apb_psel = u_aon_m_psel[1];\n  assign tmp = u_aon_m_psel[0];\n"
        "  specify\n    $setuphold(posedge a[0], tmp, 1, 1, wdt0_apb_psel);\n  endspecify\n"
    )
    bag = bag_of(tmp_path, body, "output logic wdt0_apb_psel")
    with pytest.raises(BagError, match=r"^bag: .*wdt0"):
        bag.slave_index("wdt0", bus="aon")


def test_the_plain_form_needs_its_protocol_part(tmp_path):
    """BG19: `uart_psel` has no protocol part, so it names no slave."""
    bag = bag_of(tmp_path, INST + "  assign uart_psel = u_aon_m_psel[1];\n", "output logic uart_psel")
    with pytest.raises(BagError, match=r"^bag: .*uart"):
        bag.slave_index("uart", bus="aon")


def test_a_tap_with_no_reading_makes_the_bus_unreadable(tmp_path):
    """BG22: protocol-first names; the true slave `apb3_ctl` of port 1 has no reading."""
    body = INST + "  assign apb3_ctl_apb_psel = u_aon_m_psel[0];\n  assign apb3_apb3_ctl_psel = u_aon_m_psel[1];\n"
    bag = bag_of(tmp_path, body, "output logic apb3_ctl_apb_psel, output logic apb3_apb3_ctl_psel")
    for asked in ("apb3_ctl", "ctl_apb"):
        with pytest.raises(BagError, match=rf"^bag: .*{asked}"):
            bag.slave_index(asked, bus="aon")
    assert "aon" not in bag.buses()


def test_an_unused_sink_needs_no_reading(tmp_path):
    """BG22."""
    body = (
        INST
        + "  logic unused_u_aon_x;\n  assign unused_u_aon_x = u_aon_m_psel[0];\n"
        + "  assign wdt0_apb_psel = u_aon_m_psel[1];\n"
    )
    bag = bag_of(tmp_path, body, "output logic wdt0_apb_psel")
    assert bag.slave_index("wdt0", bus="aon") == 1


def test_the_signal_part_is_the_port_name(tmp_path):
    """BG23: the port `m_p_sel`; `aon_2_wdt0_p_sel` is the slave `wdt0`."""
    mux = MUX.replace("m_psel", "m_p_sel")
    body = (
        "  logic [1:0] u_aon_m_p_sel;\n  mux #(.N(2)) u_aon (.a(a), .m_p_sel(u_aon_m_p_sel), .s_rdata());\n"
        "  assign aon_2_wdt0_p_sel = u_aon_m_p_sel[1];\n  assign aon_2_wdt0_p_p_sel = u_aon_m_p_sel[0];\n"
    )
    bag = bag_of(tmp_path, body, "output logic aon_2_wdt0_p_sel, output logic aon_2_wdt0_p_p_sel", mux)
    assert bag.slave_index("wdt0", bus="aon") == 1
    assert bag.slave_index("wdt0_p", bus="aon") == 0


def test_a_final_o_of_the_port_is_not_part_of_the_signal(tmp_path):
    """BG23: hdl-bag names the port `m_psel_o`."""
    mux = MUX.replace("m_psel", "m_psel_o")
    body = (
        "  logic [1:0] u_aon_m_psel;\n  mux #(.N(2)) u_aon (.a(a), .m_psel_o(u_aon_m_psel), .s_rdata());\n"
        "  assign wdt0_apb_psel = u_aon_m_psel[1];\n"
    )
    bag = bag_of(tmp_path, body, "output logic wdt0_apb_psel", mux)
    assert bag.slave_index("wdt0", bus="aon") == 1
