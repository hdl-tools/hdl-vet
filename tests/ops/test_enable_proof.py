"""An enable pin proved 0 by Yosys through logic in the parent (#52).

OWNER DECISIONS (2026-12-12)

- A pin that is not "off" or "carried" by its connection (rule H1 of tests/ops/test_override_levels.py) is
  given to a proof with Yosys in the parent.
- The proof is of logic only: it does not reason about the states of flops. The pin is proved 0 when the
  new input ports of the parent in its cone are 0. Those ports are then "carried", as a direct connection
  is today. Any other value that the pin depends on gives "not off".

RULES

E1  The pin's connection in the parent is a function of its free values: the input ports of the parent,
    the outputs of the parent's flops, latches and memories, and the outputs of child instances. Each
    free value can take any value; nothing is known of the state of a flop.
E2  N is the set of input ports of the parent, in the cone of the pin, that the parent of the input design
    does not have. Yosys proves, for each set of parameter values of the parent, that the pin is 0 (every
    bit, as a 4-state value: an `x` or a `z` is not 0) for every value of the free values when every port
    of N is 0. Proved with N empty: "off". Proved with N not empty: "carried", and each port of N is
    followed upward as rule H1 says. Not proved, or the proof did not run (Yosys missing, an error, a time
    limit): "not off", and a waiver on every operation that uses the enable makes it "waived" (H4).
E3  The record keeps the text of the connection. The status names and the report lines do not change.
E4  A pin that is off or carried by its connection alone is decided as before, without Yosys (H5).
E5  A child is given to the comparison of a parent as inert (H7) only when each of its enable pins in
    that parent is off or carried by the connection alone. A pin that needs the proof of E2 makes the
    parent compare with the child inside: the engine's check of an inert pin accepts only a constant 0
    or a tied input through buffers (`hdl_vet.equiv_inert`), and would make the comparison an "error".

STATED LIMITS

- No reasoning about flops: a pin that a flop holds at 0 (a flop that is reset to 0 and never set) is
  "not off". Use a waiver.
- A parent with a pin of E2 is compared with that child inside, which costs more than a black box.
- An instance inside a generate block or an instance array is not given to the proof: its pin is "not off"
  unless its connection settles it (not pinned: the name of such an instance is refused before Yosys runs).
- A parent with an interface instance, an interface port or an instance array is not given to the proof:
  the count of drivers cannot answer for it (E10), so such a pin is "not off".
"""

from __future__ import annotations

import pytest

from override_design import CORE, FILES, Design, needs_yosys, records

pytestmark = [pytest.mark.equiv]

WHY = "the enable is held by the test controller"


def run(tmp_path, connection: bytes, waiver: str | None = None, files: dict[str, str] | None = None):
    """An override in `timer`; its enable pin is connected in `core` to `connection`, which may read the
    new port `test_en_i` of `core` (punched from `top`)."""
    design = Design(tmp_path / "d", files)
    vet = design.vet()
    vet.punch_port("test_en_i", "input", to="top.u_core")
    vet.module("timer").add_port("test_en_i", "input")
    vet.module("timer").override_net("irq_o", "1'b0", enable="test_en_i", waiver=waiver)
    vet.module("core").instance("u_timer").connect("test_en_i", connection.decode(), waiver=waiver)
    result = vet.finish()
    pins = {(e.module, e.instance): e for e in result.enables}
    return result, pins


@needs_yosys
@pytest.mark.parametrize(
    "connection",
    [b"test_en_i & en_i[0]", b"~(~test_en_i | ~en_i[1])", b"test_en_i & seen", b"test_en_i & rst_sync_n"],
    ids=["and-an-input", "de-morgan", "and-a-flop", "and-a-child-output"],
)
def test_a_new_port_through_logic_is_carried(tmp_path, connection):
    """E1, E2, E3: the pin is 0 when the new port is 0, whatever the other values are."""
    result, pins = run(tmp_path, connection)
    pin = pins[("core", "u_timer")]
    assert pin.status == "carried", result.report()
    assert pin.connection == connection.decode()
    assert pins[("top", "u_core")].status == "carried", result.report()
    assert result.ok, result.report()


@needs_yosys
@pytest.mark.parametrize(
    "connection",
    [b"1'b0 & en_i[0]", b"en_i[0] & ~en_i[0]", b"en_i[1] ? 1'b0 : 1'b0"],
    ids=["and-zero", "a-and-not-a", "both-arms-zero"],
)
def test_logic_that_is_always_0_is_off(tmp_path, connection):
    """E2 with N empty."""
    result, pins = run(tmp_path, connection)
    assert pins[("core", "u_timer")].status == "off", result.report()
    assert ("top", "u_core") not in pins, result.report()
    assert result.ok, result.report()


@needs_yosys
@pytest.mark.parametrize(
    "connection",
    [b"test_en_i | en_i[0]", b"en_i[0]", b"test_en_i ^ en_i[0]", b"1'bx", b"1'bz", b"seen", b"rst_sync_n"],
    ids=["or-an-input", "an-input", "xor-an-input", "x", "z", "a-flop", "a-child-output"],
)
def test_a_pin_that_can_be_1_is_not_off(tmp_path, connection):
    """E2: not proved. An x or a z is not 0, and the state of a flop is not known (stated limit)."""
    result, pins = run(tmp_path, connection)
    assert pins[("core", "u_timer")].status == "not off", result.report()
    assert not result.ok


@needs_yosys
def test_a_waiver_still_covers_a_pin_that_is_not_off(tmp_path):
    """E2 with H4."""
    result, pins = run(tmp_path, b"test_en_i | en_i[0]", waiver=WHY)
    assert pins[("core", "u_timer")].status == "waived", result.report()


@needs_yosys
def test_the_parent_is_compared_with_the_child_inside(tmp_path):
    """E5: the child is proved on its own, and the parent is proved with the child inside, not an error."""
    result, _ = run(tmp_path, b"test_en_i & en_i[0]")
    assert records(result) == [("timer", "proved"), ("core", "proved")], result.report()


def test_a_direct_connection_needs_no_yosys(tmp_path, monkeypatch):
    """E4: with the engine taken away, a pin carried by its connection is still carried."""
    from hdl_vet import equiv

    monkeypatch.setattr(equiv, "available", lambda: False)
    design = Design(tmp_path / "d")
    vet = design.vet()
    vet.punch_port("test_en_i", "input", to="top.u_core.u_timer")
    vet.module("timer").override_net("irq_o", "1'b0", enable="test_en_i", waiver=WHY)
    result = vet.finish()
    statuses = {(e.module, e.instance): e.status for e in result.enables}
    assert statuses == {("core", "u_timer"): "carried", ("top", "u_core"): "carried"}, result.report()


# A flop of `core` that is reset to 0 and never set: 0 in fact, but the proof does not reason about flops.
HELD = CORE.replace("  logic       floating;\n", "  logic       floating;\n  logic       held;\n").replace(
    "endmodule\n",
    "  always_ff @(posedge clk_i or negedge rst_ni)\n"
    "    if (!rst_ni) held <= 1'b0;\n"
    "    else         held <= held;\n"
    "endmodule\n",
)


@needs_yosys
def test_a_flop_held_at_0_is_not_off(tmp_path):
    """Stated limit: no reasoning about the state of a flop."""
    assert "held <= held" in HELD
    result, pins = run(tmp_path, b"held", files={**FILES, "core": HELD})
    assert pins[("core", "u_timer")].status == "not off", result.report()
