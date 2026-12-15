"""What the review of the proof of an enable pin found (#52). The rules E1 to E5 are in test_enable_proof.py.

E6  The proof holds only when its constraints can be met: a `sat` with no goal must find a model, as the
    first step of `hdl_vet.equiv` checks. A net with two drivers anywhere in the parent made the
    constraints impossible, and then every pin was "off", also one that is a plain input. Any pin of such a
    parent is "not off".
E7  A free value is any value. The proof holds for every defined value of each flop and each child output,
    and also when they are x. The review found `q === 1'b0` on a flop "off": the flop started at x, and
    `===` gives a defined 0 for x, although in the hardware `q` can be 0 and the pin 1.
E8  The free values are free each on its own: some can be x while others hold a defined value. The second
    review found `(q0 === 1'b0) & (q1 === 1'bx)` "off": the proof tried every flop at x, and every flop and
    child output defined, but never a mix. After one clock with `en_i` at 0 the pin is 1 in a simulation.
E9  A net with more than one driver anywhere in the parent, after the child boxes became ports, makes every
    pin of that parent "not off". Yosys joins the drivers into one net, so two inputs on one `wire` became
    one value and `en_i[0] & ~en_i[1]` was "off" (third review). An input and a constant on one wire made the
    input that constant (found by the planner after the first fix, which matched the text of a warning). The
    no-goal `sat` of E6 does not see it: such a model exists. The check counts the drivers of each bit in the
    netlist.
E10 The count of E9 tells the drivers apart by the elaborated instance, not by the place in the text: two
    iterations of a generate loop that run one `assign` are two drivers (fourth review: they counted as
    one, and `q` with a constant in the other iteration was "off"). A parent with an interface instance, or
    with a net that the count cannot answer for, is not given to the proof: the nets of an interface instance
    were not looked at, and a child and the parent driving `u_if.s` with 1 and 0 gave "off".

E11 One continuous assign that writes one bit twice through a concatenation on its left side is two
    drivers. slang gives it as one driver, so `assign {w, w} = {1'b0, q};` was "off" (fifth review). A parent
    with a concatenation on the left side of a continuous assign, or on an output or inout port of a child,
    is not given to the proof.

E12 A parent whose output port is a net, and which reads that port, is not given to the proof. A net port
    joins the net inside with the net outside, so the design above can drive it too. The proof reads the
    parent alone: `assign ow = 1'b0;` with `top` driving 1 on the same net was "off" (sixth review). An
    output that is a variable does not join the nets.

E13 A child that drives its own input port of net type turns that port into an inout (slang warns `InputPortCoercion`),
    so it drives the net of the parent too. The count of E9 did not see it and `w` with `assign w = 1'b0;` and
    such a child was "off" (seventh review). A design with a coerced input port gets no proof. Two outputs of one
    instance on one net are two drivers. Some designs with two drivers are safe only because the pinned Yosys
    refuses them (`alias`, a `tri0` net, `force`); a test keeps each of them "not off" for a later Yosys.

E14 A child that lists one port twice (`module jn (a, a);`) joins the two nets of the parent that the two
    connections name, so `w1` with `assign w1 = 1'b0;` and `w2` driven 1 was "off" (eighth review). A drive
    strength other than strong or supply (`assign (highz0, strong1) w = 1'b0;`) puts a z on the net, and Yosys
    drops the strength. A parent with a child of such ports, or with such a strength, gets no proof.

E15 A parent whose instance sets a type parameter to another type than its default gets no proof. The proof
    reads the parent with its values only, so at the default type (kept when `main` gained the comparison at
    other types, #50: the planner's merge).

STATED LIMIT

- The input ports of the parent are taken as defined (0 or 1), as in the comparison of `hdl_vet.equiv`. A
  pin such as `en_i[0] === 1'bz`, with `top` driving that bit with `1'bz`, is "off".
"""

from __future__ import annotations

import pytest

from override_design import CORE, FILES, TOP, Design, needs_yosys

pytestmark = [pytest.mark.equiv]

AFTER = "  logic       floating;\n"


def run(tmp_path, connection: str, lines: str = "", top: str = TOP):
    """`lines` go into `core` after its declarations; the enable pin of `u_timer` is connected to `connection`."""
    design = Design(tmp_path / "d", {**FILES, "core": CORE.replace(AFTER, AFTER + lines), "top": top})
    vet = design.vet()
    vet.punch_port("test_en_i", "input", to="top.u_core")
    vet.module("timer").add_port("test_en_i", "input")
    vet.module("timer").override_net("irq_o", "1'b0", enable="test_en_i")
    vet.module("core").instance("u_timer").connect("test_en_i", connection)
    result = vet.finish()
    return result, {(e.module, e.instance): e.status for e in result.enables}


TWO_DRIVERS = "  wire junk;\n  assign junk = en_i[0];\n  assign junk = ~en_i[0];\n"
PIN_TWO_DRIVERS = "  wire md;\n  assign md = en_i[0];\n  assign md = ~en_i[0];\n"
FLOP = "  logic q0;\n  always_ff @(posedge clk_i) q0 <= en_i[0];\n"


@needs_yosys
@pytest.mark.parametrize(
    ("connection", "lines"),
    [("en_i[1]", TWO_DRIVERS), ("md", PIN_TWO_DRIVERS)],
    ids=["two-drivers-elsewhere", "two-drivers-on-the-pin"],
)
def test_constraints_that_cannot_be_met_prove_nothing(tmp_path, connection, lines):
    """E6."""
    result, pins = run(tmp_path, connection, lines)
    assert pins[("core", "u_timer")] == "not off", result.report()
    assert not result.ok


@needs_yosys
@pytest.mark.parametrize(
    ("connection", "lines"),
    [
        ("md", FLOP + "  wire md;\n  assign md = (q0 === 1'b0);\n"),
        ("q0 === 1'b0", FLOP),
        ("md", "  wire md;\n  assign md = (rst_sync_n === 1'b0);\n"),
        ("md", FLOP + "  wire md;\n  assign md = (q0 !== 1'b1);\n"),
    ],
    ids=["eqx-flop-through-a-wire", "eqx-flop", "eqx-child-output", "nex-flop"],
)
def test_a_free_value_can_be_any_defined_value(tmp_path, connection, lines):
    """E7: the pin can be 1 when the flop or the child output is 0."""
    result, pins = run(tmp_path, connection, lines)
    assert pins[("core", "u_timer")] == "not off", result.report()
    assert not result.ok


@needs_yosys
def test_a_pin_that_is_0_for_every_value_is_still_off(tmp_path):
    """E7, the other side: `!==` of a value with itself is 0 for every value, x included."""
    result, pins = run(tmp_path, "en_i[0] !== en_i[0]")
    assert pins[("core", "u_timer")] == "off", result.report()


@needs_yosys
def test_an_input_is_taken_as_defined(tmp_path):
    """Stated limit: `top` drives bit 0 of `en_i` with z, so the pin is 1 in a simulation, yet it is "off"."""
    top = TOP.replace("    .en_i    (en_i),\n", "    .en_i    ({en_i[1], 1'bz}),\n")
    assert top != TOP
    result, pins = run(tmp_path, "en_i[0] === 1'bz", top=top)
    assert pins[("core", "u_timer")] == "off", result.report()


TWO_FLOPS = (
    "  logic q0, q1;\n"
    "  always_ff @(posedge clk_i) q0 <= en_i[0];\n"
    "  always_ff @(posedge clk_i) if (en_i[1]) q1 <= 1'b1;\n"
)


@needs_yosys
@pytest.mark.parametrize(
    "lines",
    [
        TWO_FLOPS + "  wire md;\n  assign md = (q0 === 1'b0) & (q1 === 1'bx);\n",
        TWO_FLOPS + "  wire md;\n  assign md = (q0 === 1'b0) & (rst_slow_n === 1'bx);\n",
        "  logic [1:0] qw;\n  always_ff @(posedge clk_i) qw <= en_i;\n"
        "  wire md;\n  assign md = (qw[0] === 1'b0) & (qw[1] === 1'bx);\n",
    ],
    ids=["two-flops", "a-flop-and-a-child-output", "two-bits-of-one-flop"],
)
def test_some_free_values_x_and_others_defined(tmp_path, lines):
    """E8."""
    result, pins = run(tmp_path, "md", lines)
    assert pins[("core", "u_timer")] == "not off", result.report()
    assert not result.ok


@needs_yosys
@pytest.mark.parametrize(
    ("connection", "lines"),
    [
        ("en_i[0] & ~en_i[1]", "  wire j;\n  assign j = en_i[0];\n  assign j = en_i[1];\n"),
        ("en_i[0] & en_i[1]", "  wire j;\n  assign j = en_i[0];\n  assign j = ~en_i[1];\n"),
        (
            "bus & ~en_i[0]",
            "  wire bus;\n  assign bus = en_i[0];\n  rst_sync u_s3 (.clk_i(clk_i), .rst_ni(rst_ni), .rst_no(bus));\n",
        ),
        ("en_i[0]", "  wire j;\n  assign j = en_i[0];\n  assign j = 1'b0;\n"),
        ("~en_i[0]", "  wire j;\n  assign j = en_i[0];\n  assign j = 1'b1;\n"),
        ("j", "  wire j;\n  assign j = en_i[0] & en_i[1];\n  assign j = 1'b0;\n"),
        ("bus", "  wire bus;\n  assign bus = 1'b0;\n  rst_sync u_s3 (.clk_i(clk_i), .rst_ni(rst_ni), .rst_no(bus));\n"),
        (
            "q",
            "  logic q;\n  always_ff @(posedge clk_i) q <= en_i[1];\n  wire w;\n  assign w = q;\n  assign w = 1'b0;\n",
        ),
    ],
    ids=[
        "two-inputs-on-one-wire",
        "an-input-and-its-inverse",
        "a-child-output-and-an-input",
        "an-input-and-0",
        "an-input-and-1",
        "a-gate-and-0",
        "a-child-output-and-0",
        "a-flop-and-0",
    ],
)
def test_a_net_with_two_drivers_makes_every_pin_not_off(tmp_path, connection, lines):
    """E9."""
    result, pins = run(tmp_path, connection, lines)
    assert pins[("core", "u_timer")] == "not off", result.report()
    assert not result.ok


GEN = (
    "  logic q;\n"
    "  always_ff @(posedge clk_i) q <= en_i[1];\n"
    "  wire gw;\n"
    "  wire [1:0] gv;\n"
    "  wire j;\n"
    "  for (genvar i = 0; i < 2; i++) begin : g\n"
    "{body}"
    "  end\n"
)
IFC = (
    "interface ifc;\n  wire s;\n  modport m (output s);\nendinterface\n"
    "module drv (ifc.m i);\n  assign i.s = 1'b1;\nendmodule\n"
)


@needs_yosys
@pytest.mark.parametrize(
    ("connection", "body"),
    [
        ("q", "    assign gw = i ? 1'b0 : q;\n"),
        ("q", "    assign gv[0] = i ? 1'b0 : q;\n"),
        ("j", "    assign j = i ? 1'b0 : (en_i[0] & en_i[1]);\n"),
    ],
    ids=["a-flop-and-0", "a-bit-of-a-vector", "a-gate-and-0"],
)
def test_two_iterations_of_a_generate_loop_are_two_drivers(tmp_path, connection, body):
    """E10."""
    result, pins = run(tmp_path, connection, GEN.replace("{body}", body))
    assert pins[("core", "u_timer")] == "not off", result.report()
    assert not result.ok


@needs_yosys
def test_a_parent_with_an_interface_instance_is_not_proved(tmp_path):
    """E10: the child drives `u_if.s` with 1 and the parent with 0, so the pin is x."""
    lines = "  ifc u_if ();\n  drv u_d (.i(u_if));\n  assign u_if.s = 1'b0;\n"
    design = Design(tmp_path / "d", {"ifc": IFC, **FILES, "core": CORE.replace(AFTER, AFTER + lines), "top": TOP})
    vet = design.vet()
    vet.punch_port("test_en_i", "input", to="top.u_core")
    vet.module("timer").add_port("test_en_i", "input")
    vet.module("timer").override_net("irq_o", "1'b0", enable="test_en_i")
    vet.module("core").instance("u_timer").connect("test_en_i", "u_if.s")
    result = vet.finish()
    pins = {(e.module, e.instance): e.status for e in result.enables}
    assert pins[("core", "u_timer")] == "not off", result.report()
    assert not result.ok


@needs_yosys
@pytest.mark.parametrize(
    ("connection", "lines"),
    [
        ("w", "  wire w;\n  assign {w, w} = {1'b0, q};\n"),
        ("v[0]", "  wire [1:0] v;\n  assign {v[1:0], v[0]} = {2'b00, q};\n"),
        (
            "v[0]",
            "  wire [1:0] v;\n  for (genvar i = 0; i < 1; i++) begin : g\n    assign {v[0], v} = {q, 2'b00};\n  end\n",
        ),
    ],
    ids=["one-bit-twice", "a-part-and-a-bit", "in-a-generate-loop"],
)
def test_one_assign_that_writes_a_bit_twice_is_two_drivers(tmp_path, connection, lines):
    """E11."""
    flop = "  logic q;\n  always_ff @(posedge clk_i) q <= en_i[1];\n"
    result, pins = run(tmp_path, connection, flop + lines)
    assert pins[("core", "u_timer")] == "not off", result.report()
    assert not result.ok


def _output_port(decl: str, drive: str) -> tuple[str, str]:
    core_end, top_end, top_start = "  output logic       rst_o\n);", "    .rst_o   (rst_o)\n  );", "  core u_core ("
    assert core_end in CORE and top_end in TOP and top_start in TOP
    core = CORE.replace(core_end, f"  output logic       rst_o,\n  {decl} ow\n);").replace(
        AFTER, AFTER + "  assign ow = 1'b0;\n"
    )
    top = TOP.replace(top_end, "    .rst_o   (rst_o),\n    .ow      (tw)\n  );").replace(
        top_start, "  wire tw;\n" + drive + top_start
    )
    return core, top


def _run_output(tmp_path, decl: str, drive: str):
    core, top = _output_port(decl, drive)
    design = Design(tmp_path / "d", {**FILES, "core": core, "top": top})
    vet = design.vet()
    vet.punch_port("test_en_i", "input", to="top.u_core")
    vet.module("timer").add_port("test_en_i", "input")
    vet.module("timer").override_net("irq_o", "1'b0", enable="test_en_i")
    vet.module("core").instance("u_timer").connect("test_en_i", "ow")
    result = vet.finish()
    return result, {(e.module, e.instance): e.status for e in result.enables}


@needs_yosys
@pytest.mark.parametrize(
    ("decl", "drive"),
    [
        ("output wire", "  assign tw = 1'b1;\n"),
        ("output tri", "  assign (supply1, supply0) tw = 1'b1;\n"),
        ("output wire", "  rst_sync u_sib (.clk_i(clk_i), .rst_ni(rst_ni), .rst_no(tw));\n"),
    ],
    ids=["a-wire-that-top-drives", "a-tri-that-top-drives", "a-wire-that-a-sibling-drives"],
)
def test_an_output_net_that_the_parent_reads_is_not_proved(tmp_path, decl, drive):
    """E12."""
    result, pins = _run_output(tmp_path, decl, drive)
    assert pins[("core", "u_timer")] == "not off", result.report()
    assert not result.ok


@needs_yosys
def test_an_output_variable_that_the_parent_reads_is_still_proved(tmp_path):
    """E12: a variable port does not join the nets, so the pin is 0."""
    result, pins = _run_output(tmp_path, "output logic", "")
    assert pins[("core", "u_timer")] == "off", result.report()


RIN = (
    "module rin (input wire i);\n  assign i = 1'b1;\nendmodule\n"
    "module two (output wire o1, output wire o2);\n  assign o1 = 1'b0;\n  assign o2 = 1'b1;\nendmodule\n"
)


def _run_extra(tmp_path, lines: str, connection: str):
    design = Design(tmp_path / "d", {"rin": RIN, **FILES, "core": CORE.replace(AFTER, AFTER + lines), "top": TOP})
    vet = design.vet()
    vet.punch_port("test_en_i", "input", to="top.u_core")
    vet.module("timer").add_port("test_en_i", "input")
    vet.module("timer").override_net("irq_o", "1'b0", enable="test_en_i")
    vet.module("core").instance("u_timer").connect("test_en_i", connection)
    result = vet.finish()
    return result, {(e.module, e.instance): e.status for e in result.enables}


@needs_yosys
@pytest.mark.parametrize(
    "lines",
    [
        "  wire w;\n  assign w = 1'b0;\n  rin u_rin (.i(w));\n",
        "  wire w;\n  assign w = 1'b0;\n  rin u_rin (w);\n",
    ],
    ids=["named", "by-position"],
)
def test_a_child_that_drives_its_input_net_is_a_driver(tmp_path, lines):
    """E13."""
    result, pins = _run_extra(tmp_path, lines, "w")
    assert pins[("core", "u_timer")] == "not off", result.report()
    assert not result.ok


@needs_yosys
def test_two_outputs_of_one_instance_on_one_net_are_two_drivers(tmp_path):
    """E13: the netlist guard also sees this one; the count must see it on its own."""
    from hdl_vet.slang_adapter import load

    lines = "  wire w;\n  two u_two (.o1(w), .o2(w));\n"
    result, pins = _run_extra(tmp_path, lines, "w")
    assert pins[("core", "u_timer")] == "not off", result.report()
    assert load(tmp_path / "d" / "design.f", top="top").multiple_drivers("core") != []


@needs_yosys
@pytest.mark.parametrize(
    ("connection", "lines"),
    [
        ("a", "  wire a, b;\n  alias a = b;\n  assign a = q;\n  assign b = 1'b0;\n"),
        ("w", "  tri0 w;\n  assign w = q;\n"),
        ("w", "  wire w;\n  assign w = q;\n  initial force w = 1'b0;\n"),
    ],
    ids=["alias", "tri0", "force"],
)
def test_two_drivers_that_yosys_refuses_today_stay_not_off(tmp_path, connection, lines):
    """E13: these are "not off" today only because the pinned Yosys refuses them."""
    flop = "  logic q;\n  always_ff @(posedge clk_i) q <= en_i[1];\n"
    result, pins = run(tmp_path, connection, flop + lines)
    assert pins[("core", "u_timer")] == "not off", result.report()


JN = "module jn (a, a);\n  input wire a;\nendmodule\n"


@needs_yosys
def test_a_child_that_lists_a_port_twice_joins_two_nets(tmp_path):
    """E14."""
    lines = "  wire w1, w2;\n  assign w1 = 1'b0;\n  assign w2 = 1'b1;\n  jn u_jn (w1, w2);\n"
    design = Design(tmp_path / "d", {"jn": JN, **FILES, "core": CORE.replace(AFTER, AFTER + lines), "top": TOP})
    vet = design.vet()
    vet.punch_port("test_en_i", "input", to="top.u_core")
    vet.module("timer").add_port("test_en_i", "input")
    vet.module("timer").override_net("irq_o", "1'b0", enable="test_en_i")
    vet.module("core").instance("u_timer").connect("test_en_i", "w1")
    result = vet.finish()
    pins = {(e.module, e.instance): e.status for e in result.enables}
    assert pins[("core", "u_timer")] == "not off", result.report()
    assert not result.ok


@needs_yosys
@pytest.mark.parametrize(
    "lines",
    [
        "  wire w;\n  assign (highz0, strong1) w = 1'b0;\n",
        "  wire (highz0, strong1) w = 1'b0;\n",
        "  wire w;\n  assign (weak0, weak1) w = 1'b0;\n",
    ],
    ids=["highz0-assign", "highz0-declaration", "weak"],
)
def test_a_drive_strength_is_not_proved(tmp_path, lines):
    """E14: Yosys drops the strength, and a highz0 driver of 0 gives z."""
    result, pins = run(tmp_path, "w", lines)
    assert pins[("core", "u_timer")] == "not off", result.report()
    assert not result.ok


TYPED_CORE_HEAD = "module core #(parameter type PT = logic) ("
TYPED_TOP_INSTANCE = "  core #(.PT(logic [1:0])) u_core ("


@needs_yosys
@pytest.mark.parametrize("typed", [False, True], ids=["default-type", "other-type"])
def test_a_parent_at_another_type_gets_no_proof(tmp_path, typed):
    """E15: the same pin is "off" when the parent is at its default type, and "not off" at another type."""
    core = CORE.replace("module core (", TYPED_CORE_HEAD)
    top = TOP.replace("  core u_core (", TYPED_TOP_INSTANCE) if typed else TOP
    assert core != CORE and (top != TOP) == typed
    design = Design(tmp_path / "d", {**FILES, "core": core, "top": top})
    vet = design.vet()
    vet.punch_port("test_en_i", "input", to="top.u_core")
    vet.module("timer").add_port("test_en_i", "input")
    vet.module("timer").override_net("irq_o", "1'b0", enable="test_en_i")
    vet.module("core").instance("u_timer").connect("test_en_i", "en_i[0] !== en_i[0]")
    result = vet.finish()
    pins = {(e.module, e.instance): e.status for e in result.enables}
    assert pins[("core", "u_timer")] == ("not off" if typed else "off"), result.report()
