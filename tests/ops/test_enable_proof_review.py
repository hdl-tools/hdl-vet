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
E16 Yosys reads the sources as a synthesis tool does: `SYNTHESIS` is defined, and the text between
    `translate_off` and `translate_on` is left out. hdl-vet and a simulator read the other text, so a pin
    that is 1 in a simulation was "off" (ninth review). A design whose sources hold a conditional on
    `SYNTHESIS` or `YOSYS`, or a `translate_off` or `synthesis_off` comment, gets no proof of any pin.
    The check is design-wide: a macro defined under such a conditional reaches every module.
    A comment inside the directive (`ifdef /* x */ SYNTHESIS`) hid the name (tenth review). The proof now
    also reads the sources without the synthesis define and without the default translate_off formats, as
    hdl-vet does.
E17 A design that uses `__FILE__` gets no proof: the proof reads copies in a temporary folder, so the path
    is another text than a simulation reads (tenth review). So does a design with a conditional on
    `__slang__`, which slang defines and a simulator does not. Every name that starts with `__slang` counts,
    and `__FILE__` counts wherever it is: in a macro argument, or in the value of a define of the file list
    (second narrow review). A macro that pastes a name or uses an argument as a macro name (`` `a ``, ``` `` ```)
    can build `__FILE__` from parts, so such a macro counts too (third narrow review).
E19 A simulator matches a `case` item with an x or z bit bit for bit, so a flop that holds x takes it; Yosys
    never takes it (third narrow review). A design with such an item gets no proof of any pin.
E18 read_slang splits an include folder at a comma and reads it as a pattern. A folder with a comma or a
    pattern character (`*`, `?`, `[`) is refused for Yosys: the answer is an error, not another header.

STATED LIMIT

- Yosys runs procedural code as hardware, as the comparison does. An `always` block with an incomplete
  sensitivity list, a variable read in `always_comb` before it is written, and a `static` variable of a
  function keep an old value in a simulation, and the proof does not see it (ninth review). Owner decision
  2026-12-15: stated, as for the comparison.
- The proof reads an x as a 0 or a 1, as the comparison does (fourth narrow review). In a simulation a flop
  without a reset, or a variable that nothing drives, holds x; `q == q` is then x, an `if` takes its else
  branch and no `case` item matches. Such a pin can be 1 in a simulation and is "off". Owner decision
  2026-12-15: stated.
- hdl-vet reads the sources as slang does, and so does the proof: each file is its own compilation unit, so
  a `define` of one file does not reach the next one, as it does in most simulators (tenth review). A
  design that depends on that is read alike by hdl-vet and the proof.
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


SYNTH = {
    "ifdef-synthesis": "  wire md;\n`ifdef SYNTHESIS\n  assign md = 1'b0;\n`else\n  assign md = en_i[1];\n`endif\n",
    "ifndef-synthesis": "  wire md;\n`ifndef SYNTHESIS\n  assign md = en_i[1];\n`else\n  assign md = 1'b0;\n`endif\n",
    "ifdef-yosys": "  wire md;\n`ifdef YOSYS\n  assign md = 1'b0;\n`else\n  assign md = en_i[1];\n`endif\n",
    "synopsys-translate-off": "  logic md;\n  always_comb begin\n    md = 1'b0;\n    // synopsys translate_off\n"
    "    md = en_i[1];\n    // synopsys translate_on\n  end\n",
    "pragma-translate-off": "  logic md;\n  always_comb begin\n    md = 1'b0;\n    // pragma translate_off\n"
    "    md = en_i[1];\n    // pragma translate_on\n  end\n",
    "comment-in-ifdef": "  wire md;\n`ifdef /* x */ SYNTHESIS\n  assign md = 1'b0;\n"
    "`else\n  assign md = en_i[1];\n`endif\n",
    "comment-in-elsif": "  wire md;\n`ifdef NOT_SET\n  assign md = 1'b1;\n`elsif /**/ SYNTHESIS\n  assign md = 1'b0;\n"
    "`else\n  assign md = en_i[1];\n`endif\n",
    "comment-in-ifndef": "  wire md;\n`ifndef /**/ SYNTHESIS\n  assign md = en_i[1];\n"
    "`else\n  assign md = 1'b0;\n`endif\n",
    "block-comment-translate-off": "  logic md;\n  always_comb begin\n    md = 1'b0;\n"
    "    /* synthesis translate_off */\n"
    "    md = en_i[1];\n    /* synthesis translate_on */\n  end\n",
}


@needs_yosys
@pytest.mark.parametrize("case", list(SYNTH))
def test_text_that_only_synthesis_reads_gives_no_proof(tmp_path, case):
    """E16: in a simulation `md` is `en_i[1]`, so the pin can be 1."""
    result, pins = run(tmp_path, "md", SYNTH[case])
    assert pins[("core", "u_timer")] == "not off", result.report()
    assert not result.ok


@needs_yosys
def test_a_macro_under_a_synthesis_conditional_outside_the_module_gives_no_proof(tmp_path):
    """E16: the conditional is at file level, before `module core`; `core` uses the macro. Yosys reads `MD` as 0."""
    head = "`ifdef SYNTHESIS\n`define MD 1'b0\n`else\n`define MD en_i[1]\n`endif\n"
    design = Design(
        tmp_path / "d",
        {**FILES, "core": head + CORE.replace(AFTER, AFTER + "  wire md;\n  assign md = `MD;\n"), "top": TOP},
    )
    vet = design.vet()
    vet.punch_port("test_en_i", "input", to="top.u_core")
    vet.module("timer").add_port("test_en_i", "input")
    vet.module("timer").override_net("irq_o", "1'b0", enable="test_en_i")
    vet.module("core").instance("u_timer").connect("test_en_i", "md")
    result = vet.finish()
    pins = {(e.module, e.instance): e.status for e in result.enables}
    assert pins[("core", "u_timer")] == "not off", result.report()


@needs_yosys
def test_another_macro_name_still_gets_a_proof(tmp_path):
    """E16, the other side: the same text on another macro is read alike by both, and the pin can be 1."""
    lines = SYNTH["ifdef-synthesis"].replace("SYNTHESIS", "SOMETHING_ELSE")
    result, pins = run(tmp_path, "md", lines)
    assert pins[("core", "u_timer")] == "not off", result.report()
    zero = "  wire md;\n`ifdef SOMETHING_ELSE\n  assign md = en_i[1];\n`else\n  assign md = 1'b0;\n`endif\n"
    result, pins = run(tmp_path / "zero", "md", zero)
    assert pins[("core", "u_timer")] == "off", result.report()


IN_PROOF = (
    "  function automatic bit in_proof(string s);\n"
    '    for (int i = 0; i + 5 <= s.len(); i++) if (s.substr(i, i + 4) == "proof") return 1\'b1;\n'
    "    return 1'b0;\n"
    "  endfunction\n"
)
G_PIN = "  wire md;\n  assign md = G ? 1'b0 : en_i[1];\n"

E17_CASES = {
    "file-macro": "  localparam string F = `__FILE__;\n  wire md;\n  assign md = (F.len() < 65) ? en_i[1] : 1'b0;\n",
    "slang-major": "  wire md;\n`ifdef __slang_major__\n  assign md = 1'b0;\n`else\n  assign md = en_i[1];\n`endif\n",
    "file-argument": "`define ID(x) x\n  localparam F = `ID(`__FILE__);\n  wire md;\n"
    "  assign md = ($bits(F) <= 8*40) ? en_i[1] : 1'b0;\n",
    "paste-name": "`define P(a) `a\n" + IN_PROOF + "  localparam bit G = in_proof(`P(__FILE__));\n" + G_PIN,
    "paste-parts": "`define P(a,b) `a``b\n" + IN_PROOF + "  localparam bit G = in_proof(`P(__FI,LE__));\n" + G_PIN,
    "paste-prefix": "`define P(a) `__``a\n" + IN_PROOF + "  localparam bit G = in_proof(`P(FILE__));\n" + G_PIN,
    "slang-macro": "  wire md;\n`ifdef __slang__\n  assign md = 1'b0;\n`else\n  assign md = en_i[1];\n`endif\n",
}


@needs_yosys
@pytest.mark.parametrize("case", list(E17_CASES))
def test_text_that_differs_in_a_simulation_gives_no_proof(tmp_path, case):
    """E17: in a simulation the path is short, and `__slang__` is not defined, so the pin can be 1."""
    result, pins = run(tmp_path, "md", E17_CASES[case])
    assert pins[("core", "u_timer")] == "not off", result.report()


def test_a_define_stays_in_its_file(tmp_path):
    """Stated limit: each file is its own compilation unit, so a `define` of one file is unknown in another."""
    from hdl_vet.session import SessionError

    files = list(FILES)
    first = files[0]
    assert first != "core", files
    used = "  wire md;\n  assign md = `FROM_FIRST;\n"
    design = Design(
        tmp_path / "d",
        {**FILES, first: "`define FROM_FIRST 1'b0\n" + FILES[first], "core": CORE.replace(AFTER, AFTER + used)},
    )
    with pytest.raises(SessionError, match="FROM_FIRST"):
        design.vet()


@needs_yosys
def test_a_file_list_define_with_the_file_macro_gives_no_proof(tmp_path):
    """E17: `+define+FN=`__FILE__` in the file list; a simulator reads a short path, so the pin can be 1."""
    used = "  localparam F = `FN;\n  wire md;\n  assign md = ($bits(F) <= 8*40) ? en_i[1] : 1'b0;\n"
    design = Design(tmp_path / "d", {**FILES, "core": CORE.replace(AFTER, AFTER + used), "top": TOP})
    design.filelist.write_bytes(b"+define+FN=`__FILE__\n" + design.filelist.read_bytes())
    vet = design.vet()
    vet.punch_port("test_en_i", "input", to="top.u_core")
    vet.module("timer").add_port("test_en_i", "input")
    vet.module("timer").override_net("irq_o", "1'b0", enable="test_en_i")
    vet.module("core").instance("u_timer").connect("test_en_i", "md")
    result = vet.finish()
    pins = {(e.module, e.instance): e.status for e in result.enables}
    assert pins[("core", "u_timer")] == "not off", result.report()


@pytest.mark.parametrize("folder", ["a,b", "a*", "a?", "a[1]"])
def test_an_include_folder_that_yosys_splits_is_refused(tmp_path, folder):
    """E18: Yosys would read `a,b` as the folders `a` and `b`, and `a*` as a pattern."""
    from hdl_vet import equiv

    with pytest.raises(equiv._Refused, match="include folder"):
        equiv._write_list(tmp_path / "x.f", equiv.Source(files=(), incdirs=(tmp_path / folder,)), lambda p: str(p))


HELD = (
    "  localparam logic XP = 1'bx;\n  logic q;\n  always_ff @(posedge clk_i) q <= q;\n"
    "  logic [1:0] q2;\n  always_ff @(posedge clk_i) q2 <= q2;\n"
)


def case_item(head: str, item: str) -> str:
    body = f"    md = 1'b0;\n    {head}\n      {item}: md = 1'b1;\n    endcase\n"
    return HELD + "  logic md;\n  always_comb begin\n" + body + "  end\n"


@needs_yosys
@pytest.mark.parametrize(
    ("head", "item"),
    [
        ("case (q)", "1'bx"),
        ("case (q)", "1'bz"),
        ("case (q2)", "2'b0x"),
        ("casez (q2)", "2'bx0"),
        ("`define XV 1'bx\n    case (q)", "`XV"),
        ("case (q)", "XP"),
        ("case (q)", "q ^ 1'bx"),
    ],
)
def test_a_case_item_with_x_or_z_gives_no_proof(tmp_path, head, item):
    """E19: q is x for the whole of a simulation, so the item matches and md is 1; Yosys never matches it."""
    result, pins = run(tmp_path, "md", case_item(head, item))
    assert pins[("core", "u_timer")] == "not off", result.report()


@needs_yosys
def test_a_case_item_with_known_bits_still_gets_a_proof(tmp_path):
    """E19 control: a case whose items have known bits only (here one that never matches) is still proved off."""
    result, pins = run(tmp_path, "md", case_item("case (1'b0)", "1'b1"))
    assert pins[("core", "u_timer")] == "off", result.report()


@needs_yosys
def test_an_incomplete_sensitivity_list_is_read_as_hardware(tmp_path):
    """Stated limit: r follows en_i[1] in hardware, so the pin is proved off; a simulation keeps an old r."""
    result, pins = run(tmp_path, "r & ~en_i[1]", "  logic r;\n  always @(en_i[0]) r = en_i[1];\n")
    assert pins[("core", "u_timer")] == "off", result.report()


@needs_yosys
@pytest.mark.parametrize(
    ("expr", "extra"),
    [
        ("md", "  logic md, r;\n  always_comb begin\n    md = r & ~en_i[1];\n    r = en_i[1];\n  end\n"),
        (
            "md",
            "  function static logic f(input logic v);\n    logic held;\n    f = held & ~v;\n    held = v;\n"
            "  endfunction\n  logic md;\n  always_comb md = f(en_i[1]);\n",
        ),
    ],
    ids=["read-before-write", "static-variable"],
)
def test_a_value_kept_by_a_simulation_alone_is_read_as_hardware(tmp_path, expr, extra):
    """Stated limit: a simulation keeps the value of the run before, so md is 1 when en_i[1] falls."""
    result, pins = run(tmp_path, expr, extra)
    assert pins[("core", "u_timer")] == "off", result.report()


@needs_yosys
def test_an_x_condition_is_read_as_a_0_or_a_1(tmp_path):
    """Stated limit: q holds x in a simulation, so `q == q` is x and md is 1; the proof reads q as 0 or 1."""
    body = "  logic md;\n  always_comb begin\n    if (q == q) md = 1'b0;\n    else md = 1'b1;\n  end\n"
    result, pins = run(tmp_path, "md", "  logic q;\n  always_ff @(posedge clk_i) q <= q;\n" + body)
    assert pins[("core", "u_timer")] == "off", result.report()
