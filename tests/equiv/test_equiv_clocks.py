"""The equivalence engine: modules with several clocks and with both edges of a clock (issue #50).

THE PROBLEM

A module with flops on more than one clock, or on both edges of one clock, was an "error" before any
proof was run. So every edit of logic in a bridge between clock domains needed a waiver. The refusal is
older than the proof of today. ADR-0004 D4 gives one reason for it: a module that cannot be judged costs
no proof.

THE ARGUMENT

Since #137 the proof makes every flop logic around a state cell (`clk2fflogic`), and a clock of the
design is an input like the others. A step is a change of any inputs. So the proof looks at every order
of the edges of every clock, at edges of two clocks in one step, and at steps with no edge. A flop takes
its data from the step before its edge, whatever clock the data comes from. Nothing in this counts clocks.

The induction takes five equal steps as given, and only the first step is checked apart. That is enough
because all clocks can stand still: a difference that shows at some step is also there after five steps
in which nothing moves. It holds for any number of clocks as it does for one.

OWNER DECISIONS (2026-12-19)

- Both are accepted: several clocks, and both edges of one clock.
- A set of clocks that differs between the two sides is "refuted" without a proof.

RULES

K1  Flops on several clocks, on both edges of one clock, or on both, are compared. Each clock is still
    a bit of an input port, reached through nothing but buffers and inverters.
K2  When both sides have flops and the set of clocks (a bit of a port with its edge) is not the same, the
    answer is "refuted", and no proof is run. The detail starts with "the clocks differ: " and names
    what one side alone has, such as `posedge cb only in the gold`, in the order gold, gate. With one
    clock on each side the detail is the one of before: "the clock differs: posedge a in the gold,
    negedge a in the gate".
K3  A flop that moves to another clock, to the other edge or to the reset of another domain is "refuted",
    also when the sets are the same.
K4  What the engine cannot judge stays an "error", with no proof, also beside good clocks: a latch, a clock
    from a divider, a gate or a multiplexer that is not tied, and a clock that a flop of any domain reads
    as data. K2 comes before the last one: with different sets the answer is "refuted".
K5  A child that is flattened into its parent can bring a clock of its own.
K6  The first step (#139) holds as before: a flop that the gate adds to an output is "refuted", unless one
    of its stated limits applies (below).
K7  The sign-off accepts an edit of logic in such a module without a waiver.
K8  (From the review.) A flop whose own clock input reaches its asynchronous reset, set or load pin, through
    any logic and for either edge, on either side, is an "error" with no proof. The detail is "the clock ca
    reaches an asynchronous pin of a flop that it clocks: the check cannot judge it; give a waiver". The
    model keeps a reset active in the step in which it ends. When the edge of the clock itself ends the
    reset, the flop never loads its data in the model, and any change of the data was a wrong "proved". This
    was so with one clock before #50. The clock of another flop as the reset of a flop is compared.

STATED LIMITS

- The proof does not model metastability. A synchroniser is logic as any other: taking a stage out is
  "refuted" because the output comes earlier, not because the crossing is unsafe. An edit that keeps the
  function of every cycle but makes a crossing unsafe (logic in front of a synchroniser that can glitch)
  is "proved".
- The set of K2 is strict, and it counts the flops that the clean-up leaves: those that something reads and
  those with `keep`. An edit that removes the last such flop of a clock, or starts to read a flop that
  nothing read, can be "refuted" although the outputs are the same. A flop that nothing reads does not count.
- A flop whose reset comes from a reset synchroniser is not shared in the first step (tests/equiv/
  test_equiv_first_shared.py). Many bridges are like that. A flop that the gate adds beside it to the same
  output can then be "proved", although the first state differs.
- The proof compares settled values. When one edge loads a flop and also makes another flop reset it, the
  flop has the loaded value for a moment. If it drives an asynchronous pin of a third flop, that flop reacts
  to the pulse in SystemVerilog and in hardware, and not in the proof: a wrong "proved". The form with one
  clock is older than #50. (Owner decision 2026-12-19: a stated limit. A rule that refuses both forms also
  refuses an ordinary chain of reset synchroniser, soft reset and block reset.)
- An inverter on a clock that is a vector is an "error". An inverter on a clock of one bit is the other edge.
- A bridge costs a proof now: about a minute for `bag_ahb2apb` of demo_ss with a synchroniser.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from equiv_designs import run
from hdl_vet import equiv
from override_design import Design, records

pytestmark = [pytest.mark.equiv]

needs_yosys = pytest.mark.skipif(not equiv.available(), reason="Yosys (hdl-vet[equiv]) is not installed")

PORTS = (
    "input logic ca, input logic cb, input logic ra_n, input logic rb_n, input logic d, input logic e, "
    "input logic [3:0] w, output logic y, output logic z, output logic [3:0] v"
)


def module(body: str) -> str:
    return f"module m ({PORTS});\n{body}endmodule\n"


# `a` in the domain of ca, a synchroniser and a counter in the domain of cb.
BRIDGE = module(
    "  logic a, s1, s2;\n  logic [3:0] c;\n"
    "  always_ff @(posedge ca or negedge ra_n) if (!ra_n) a <= 1'b0; else a <= d;\n"
    "  always_ff @(posedge cb or negedge rb_n) if (!rb_n) s1 <= 1'b0; else s1 <= a;\n"
    "  always_ff @(posedge cb or negedge rb_n) if (!rb_n) s2 <= 1'b0; else s2 <= s1;\n"
    "  always_ff @(posedge cb or negedge rb_n) if (!rb_n) c <= 4'd0; else if (e) c <= c + w;\n"
    "  assign y = s2;\n  assign z = a;\n  assign v = c;\n"
)
# No resets, two flops on cb.
PLAIN = module(
    "  logic a, b;\n  logic [3:0] c;\n"
    "  always_ff @(posedge ca) a <= d;\n"
    "  always_ff @(posedge cb) b <= a ^ e;\n"
    "  always_ff @(posedge cb) c <= w;\n"
    "  assign y = b;\n  assign z = a;\n  assign v = c;\n"
)
# Both edges of ca.
EDGES = module(
    "  logic a, b;\n  logic [3:0] c;\n"
    "  always_ff @(posedge ca) a <= d;\n"
    "  always_ff @(negedge ca) b <= e;\n"
    "  always_ff @(posedge ca) c <= w;\n"
    "  assign y = a ^ b;\n  assign z = b;\n  assign v = c;\n"
)


def edited(text: str, *pairs: tuple[str, str]) -> str:
    for old, new in pairs:
        assert text.count(old) == 1, (text.count(old), old)
        text = text.replace(old, new)
    return text


def compare(tmp_path: Path, gold: str, gate: str, **options):
    return run(tmp_path, (gold,), (gate,), "m", **options)


# --- K1 ----------------------------------------------------------------------------------------------


@needs_yosys
@pytest.mark.parametrize(
    ("gold", "pair"),
    [
        (BRIDGE, ("s1 <= a;", "s1 <= a & 1'b1;")),
        (BRIDGE, ("c <= c + w;", "c <= w + c;")),
        (PLAIN, ("b <= a ^ e;", "b <= (a & ~e) | (~a & e);")),
        (EDGES, ("assign y = a ^ b;", "assign y = (a | b) & ~(a & b);")),
        (EDGES, ("always_ff @(negedge ca) b", "logic cn;\n  assign cn = ~ca;\n  always_ff @(posedge cn) b")),
    ],
    ids=["crossing", "counter", "no-reset", "both-edges", "an-inverter-is-the-other-edge"],
)
def test_a_harmless_edit_is_proved(tmp_path, gold, pair):
    result = compare(tmp_path, gold, edited(gold, pair))
    assert result.status == "proved", result


# --- K2 ----------------------------------------------------------------------------------------------


@needs_yosys
@pytest.mark.parametrize(
    ("gold", "pair", "detail"),
    [
        (BRIDGE, ("@(posedge ca or negedge ra_n)", "@(posedge cb or negedge ra_n)"), "posedge ca only in the gold"),
        (PLAIN, ("@(posedge cb) c", "@(negedge cb) c"), "negedge cb only in the gate"),
        (EDGES, ("@(negedge ca) b", "@(negedge cb) b"), "negedge ca only in the gold, negedge cb only in the gate"),
    ],
    ids=["a-clock-less", "an-edge-more", "another-clock"],
)
def test_another_set_of_clocks_is_refuted_with_no_proof(tmp_path, gold, pair, detail):
    """The detail is the one of the clock check, which comes before the proof; the proof has another."""
    result = compare(tmp_path, gold, edited(gold, pair))
    assert (result.status, result.detail) == ("refuted", "the clocks differ: " + detail), result


@needs_yosys
def test_with_one_clock_on_each_side_the_detail_is_the_one_of_before(tmp_path):
    gold = module("  always_ff @(posedge ca) y <= d;\n  assign z = d;\n  assign v = w;\n")
    result = compare(tmp_path, gold, gold.replace("posedge ca", "negedge ca"))
    assert result.status == "refuted", result
    assert result.detail == "the clock differs: posedge ca in the gold, negedge ca in the gate", result


@needs_yosys
def test_a_side_without_flops_is_left_to_the_proof(tmp_path):
    """As before: the sets are compared only when both sides have flops."""
    gold = module("  assign y = d;\n  assign z = e;\n  assign v = w;\n")
    gate = module(
        "  (* keep *) logic a;\n  always_ff @(posedge ca) a <= d;\n  assign y = d;\n  assign z = e;\n  assign v = w;\n"
    )
    assert compare(tmp_path, gold, gate).status == "proved"


# --- K3 ----------------------------------------------------------------------------------------------

WRONG = {
    "a-stage-less": (BRIDGE, [("s2 <= s1;", "s2 <= a;")]),
    "the-output-early": (BRIDGE, [("assign y = s2;", "assign y = s1;")]),
    "the-counter-on-the-other-clock": (
        BRIDGE,
        [("@(posedge cb or negedge rb_n) if (!rb_n) c", "@(posedge ca or negedge rb_n) if (!rb_n) c")],
    ),
    "the-reset-of-the-other-domain": (BRIDGE, [("negedge rb_n) if (!rb_n) c", "negedge ra_n) if (!ra_n) c")]),
    "the-clocks-change-places": (
        PLAIN,
        [
            ("@(posedge ca) a", "@(posedge cx) a"),
            ("@(posedge cb) b", "@(posedge ca) b"),
            ("@(posedge cx) a", "@(posedge cb) a"),
        ],
    ),
    "a-flop-on-the-other-clock": (PLAIN, [("@(posedge cb) c", "@(posedge ca) c")]),
    "past-the-flop-of-the-other-domain": (PLAIN, [("b <= a ^ e;", "b <= d ^ e;")]),
    "a-flop-on-the-other-edge": (EDGES, [("@(posedge ca) c", "@(negedge ca) c")]),
    "the-edges-change-places": (
        EDGES,
        [
            ("@(posedge ca) a", "@(posedge cx) a"),
            ("@(negedge ca) b", "@(posedge ca) b"),
            ("@(posedge cx) a", "@(negedge ca) a"),
        ],
    ),
}


@needs_yosys
@pytest.mark.parametrize("case", sorted(WRONG))
def test_a_flop_that_moves_is_refuted_also_with_the_same_clocks(tmp_path, case):
    gold, pairs = WRONG[case]
    result = compare(tmp_path, gold, edited(gold, *pairs))
    assert result.status == "refuted", result
    assert "clocks differ" not in result.detail, result  # the sets are the same: the proof finds it


# --- K4 ----------------------------------------------------------------------------------------------

BESIDE = {
    "latch": ("  logic l;\n  always_latch if (e) l = d;\n  assign v = {3'b0, l};\n", "only flops are supported"),
    "divider": (
        "  logic h, l;\n  always_ff @(posedge ca) h <= ~h;\n  always_ff @(posedge h) l <= d;\n"
        "  assign v = {3'b0, l};\n",
        "clocked by something other than an input port",
    ),
    "gate": (
        "  logic g, l;\n  assign g = ca & e;\n  always_ff @(posedge g) l <= d;\n  assign v = {3'b0, l};\n",
        "clocked by something other than an input port",
    ),
    "mux": (
        "  logic g, l;\n  assign g = e ? ca : cb;\n  always_ff @(posedge g) l <= d;\n  assign v = {3'b0, l};\n",
        "clocked by something other than an input port",
    ),
    "clock-as-data": (
        "  logic l;\n  always_ff @(posedge cb) l <= ca;\n  assign v = {3'b0, l};\n",
        "the clock ca is read as data by a flop",
    ),
}


@needs_yosys
@pytest.mark.parametrize("case", sorted(BESIDE))
def test_what_cannot_be_judged_is_still_an_error_beside_two_clocks(tmp_path, case):
    extra, detail = BESIDE[case]
    text = module("  always_ff @(posedge ca) y <= d;\n  always_ff @(posedge cb) z <= e;\n" + extra)
    result = compare(tmp_path, text, text)
    assert result.status == "error", result
    assert detail in result.detail, result


# --- K5 ----------------------------------------------------------------------------------------------

CHILD = "module ch (input logic ck, input logic d, output logic q);\n  always_ff @(posedge ck) q <= d;\nendmodule\n"
PARENT = module(
    "  logic a;\n  ch u_ch (.ck(cb), .d(a), .q(y));\n"
    "  always_ff @(posedge ca) a <= d;\n  assign z = a;\n  assign v = w;\n"
)


@needs_yosys
@pytest.mark.parametrize(
    ("child", "status"),
    [(CHILD.replace("q <= d;", "q <= d & 1'b1;"), "proved"), (CHILD.replace("q <= d;", "q <= ~d;"), "refuted")],
    ids=["harmless", "wrong"],
)
def test_a_flattened_child_can_bring_a_clock(tmp_path, child, status):
    result = run(tmp_path, (CHILD, PARENT), (child, PARENT), "m")
    assert result.status == status, result


@needs_yosys
def test_a_child_on_the_clock_of_the_parent_is_not_the_child_on_its_own_clock(tmp_path):
    result = run(tmp_path, (CHILD, PARENT), (CHILD, PARENT.replace(".ck(cb)", ".ck(ca)")), "m")
    assert result.status == "refuted", result


# --- K6 ----------------------------------------------------------------------------------------------


@needs_yosys
def test_a_flop_that_the_gate_adds_to_an_output_is_refuted(tmp_path):
    own = "  logic n;\n  always_ff @(posedge ca) n <= n;\n  assign y = b ^ n;\n"
    result = compare(tmp_path, PLAIN, edited(PLAIN, ("  assign y = b;\n", own)))
    assert result.status == "refuted", result


# --- K7 ----------------------------------------------------------------------------------------------

TOP = f"module top ({PORTS});\n  m u_m (.*);\nendmodule\n"


@needs_yosys
@pytest.mark.parametrize(
    ("new", "status"), [(b"b <= e ^ a;", "proved"), (b"b <= a | e;", "refuted")], ids=["harmless", "wrong"]
)
def test_the_sign_off_judges_a_bridge_without_a_waiver(tmp_path, new, status):
    design = Design(tmp_path / "d", {"m": PLAIN, "top": TOP})
    vet = design.vet()
    design.replace(vet, "m", b"b <= a ^ e;", new)
    result = vet.finish()
    assert records(result) == [("m", status)], result.report()
    assert result.ok == (status == "proved"), result.report()


# --- the stated limits ------------------------------------------------------------------------------


@needs_yosys
def test_logic_in_front_of_a_synchroniser_is_proved(tmp_path):
    """Stated limit: `(a & e) | (a & ~e)` is `a`, and it can glitch into the other domain."""
    gate = edited(BRIDGE, ("s1 <= a;", "s1 <= (a & e) | (a & ~e);"))
    assert compare(tmp_path, BRIDGE, gate).status == "proved"


@needs_yosys
def test_a_flop_on_a_new_clock_that_nothing_reads_is_refuted(tmp_path):
    """Stated limit: the outputs are the same."""
    gold = module("  always_ff @(posedge ca) y <= d;\n  assign z = d;\n  assign v = w;\n")
    gate = edited(
        gold, ("  assign z = d;\n", "  (* keep *) logic n;\n  always_ff @(posedge cb) n <= d;\n  assign z = d;\n")
    )
    result = compare(tmp_path, gold, gate)
    assert (result.status, result.detail) == ("refuted", "the clocks differ: posedge cb only in the gate"), result


@needs_yosys
@pytest.mark.parametrize("swap", [False, True], ids=["added", "removed"])
def test_a_flop_that_nothing_reads_has_no_clock_for_the_set(tmp_path, swap):
    """Stated limit, the other side: without `keep` the clean-up takes the flop away."""
    gold = module("  always_ff @(posedge ca) y <= d;\n  assign z = d;\n  assign v = w;\n")
    gate = edited(gold, ("  assign z = d;\n", "  logic n;\n  always_ff @(posedge cb) n <= d;\n  assign z = d;\n"))
    sides = (gate, gold) if swap else (gold, gate)
    assert compare(tmp_path, *sides).status == "proved"


@needs_yosys
def test_a_flop_that_the_edit_starts_to_read_is_refuted(tmp_path):
    """Stated limit: `e & ~e` is 0, so the outputs are the same."""
    gold = module(
        "  logic n;\n  always_ff @(posedge cb) n <= d;\n  always_ff @(posedge ca) y <= d;\n"
        "  assign z = e;\n  assign v = w;\n"
    )
    result = compare(tmp_path, gold, edited(gold, ("assign z = e;", "assign z = e ^ (n & e & ~e);")))
    assert (result.status, result.detail) == ("refuted", "the clocks differ: posedge cb only in the gate"), result


@needs_yosys
@pytest.mark.parametrize(("reset", "status"), [("rb[1]", "proved"), ("rb_n", "refuted")], ids=["synchroniser", "port"])
def test_a_flop_added_beside_a_reset_synchroniser_is_proved(tmp_path, reset, status):
    """Stated limit: `n` and `s1` differ only in a first state. With the reset of a port it is found."""
    gold = module(
        "  logic [1:0] rb;\n  logic a, s1, s2;\n"
        "  always_ff @(posedge cb or negedge rb_n) if (!rb_n) rb <= 2'b0; else rb <= {rb[0], 1'b1};\n"
        "  always_ff @(posedge ca) a <= d;\n"
        "  always_ff @(posedge cb or negedge rb[1]) if (!rb[1]) {s2, s1} <= 2'b0; else {s2, s1} <= {s1, a};\n"
        "  assign z = a;\n  assign y = s2;\n  assign v = {3'b0, rb[1]};\n"
    )
    own = "  logic n;\n  always_ff @(posedge cb or negedge rb[1]) if (!rb[1]) n <= 1'b0; else n <= a;\n"
    gate = edited(gold, ("  assign y = s2;\n", own + "  assign y = s2 ^ n ^ s1;\n"))
    if reset != "rb[1]":
        gold, gate = (t.replace("negedge rb[1]) if (!rb[1])", f"negedge {reset}) if (!{reset})") for t in (gold, gate))
    assert compare(tmp_path, gold, gate).status == status


@needs_yosys
@pytest.mark.parametrize(("bits", "status"), [(1, "proved"), (2, "error")], ids=["one-bit", "vector"])
def test_an_inverter_on_a_vector_of_clocks_is_an_error(tmp_path, bits, status):
    """Stated limit."""
    text = (
        f"module m (input logic [{bits - 1}:0] ck, input logic d, output logic y);\n  logic [{bits - 1}:0] cn;\n"
        f"  assign cn = ~ck;\n  logic a;\n  always_ff @(posedge cn[0]) a <= d;\n"
        f"  always_ff @(posedge cn[{bits - 1}]) y <= a;\nendmodule\n"
    )
    result = compare(tmp_path, text, text)
    assert result.status == status, result


# --- K8 ----------------------------------------------------------------------------------------------

OWN = {  # the reset or load is active while ca is 1, and the flop is clocked when ca falls
    "reset": "  always_ff @(posedge cn or posedge ca) if (ca) y <= 1'b0; else y <= d;\n  assign z = e;\n",
    "set": "  always_ff @(posedge cn or posedge ca) if (ca) y <= 1'b1; else y <= d;\n  assign z = e;\n",
    "load": "  always_ff @(posedge cn or posedge ca) if (ca) y <= e; else y <= d;\n  assign z = e;\n",
    "through-logic": (
        "  logic r;\n  assign r = ca | e;\n"
        "  always_ff @(posedge cn or posedge r) if (r) y <= 1'b0; else y <= d;\n  assign z = e;\n"
    ),
    "beside-another-clock": (
        "  always_ff @(posedge cn or posedge ca) if (ca) y <= 1'b0; else y <= d;\n  always_ff @(posedge cb) z <= e;\n"
    ),
    "beside-the-other-edge": (
        "  always_ff @(posedge cn or posedge ca) if (ca) y <= 1'b0; else y <= d;\n  always_ff @(posedge ca) z <= y;\n"
    ),
}


def own(body: str) -> str:
    return module("  logic cn;\n  assign cn = ~ca;\n" + body + "  assign v = w;\n")


@needs_yosys
@pytest.mark.parametrize("case", sorted(OWN))
def test_a_flop_whose_clock_reaches_its_own_reset_is_an_error(tmp_path, case):
    """The two sides differ: after ca falls, one has d in the flop and the other ~d (checked with Icarus)."""
    result = compare(tmp_path, own(OWN[case]), own(edited(OWN[case], ("else y <= d;", "else y <= ~d;"))))
    assert result.status == "error", result
    assert "the clock ca reaches an asynchronous pin of a flop that it clocks" in result.detail, result


@needs_yosys
@pytest.mark.parametrize("swap", [False, True], ids=["gate", "gold"])
def test_one_side_with_such_a_flop_is_enough(tmp_path, swap):
    plain = own("  always_ff @(posedge cn or posedge e) if (e) y <= 1'b0; else y <= d;\n  assign z = e;\n")
    sides = (plain, own(OWN["reset"]))
    assert compare(tmp_path, *(sides[::-1] if swap else sides)).status == "error"


@needs_yosys
@pytest.mark.parametrize(("data", "status"), [("d & 1'b1", "proved"), ("~d", "refuted")], ids=["harmless", "wrong"])
def test_the_clock_of_another_flop_as_a_reset_is_compared(tmp_path, data, status):
    """Each of the two flops has the clock of the other one as its reset."""
    gold = module(
        "  always_ff @(posedge cb or posedge ca) if (ca) y <= 1'b0; else y <= d;\n"
        "  always_ff @(posedge ca or posedge cb) if (cb) z <= 1'b0; else z <= e;\n  assign v = w;\n"
    )
    result = compare(tmp_path, gold, edited(gold, ("else y <= d;", f"else y <= {data};")))
    assert result.status == status, result


# --- the stated limit on a pulse ----------------------------------------------------------------------

PULSE = {
    # y=1, a=1, b=0, d=0, e=1 and ca rises: a goes to 0 and b sets it again. The gold has y=0, the gate y=1.
    "one-clock": (
        "  logic a, b, rn;\n  always_ff @(posedge ca or negedge ra_n) if (!ra_n) b <= 1'b0; else b <= e;\n"
        "  always_ff @(posedge ca or posedge b) if (b) a <= 1'b1; else a <= d;\n  assign rn = a;\n"
        "  always_ff @(posedge ca or negedge rn) if (!rn) y <= 1'b0; else y <= 1'b1;\n  assign z = a;\n",
        ("assign rn = a;", "assign rn = a | b;"),
    ),
    # y=1, b=0, d=1 and cb falls: a takes d and b resets it. The gold has y=0, the gate y=1.
    "two-clocks": (
        "  logic a, b;\n  always_ff @(negedge cb or posedge b) if (b) a <= 1'b0; else a <= d;\n"
        "  always_ff @(posedge ca or negedge cb) if (!cb) b <= 1'b1; else b <= e;\n"
        "  always_ff @(posedge ca or posedge a) if (a) y <= 1'b0; else y <= ra_n;\n  assign z = b;\n",
        ("a <= d;", "a <= ~d;"),
    ),
}


@needs_yosys
@pytest.mark.parametrize("case", sorted(PULSE))
def test_a_pulse_of_a_flop_that_the_same_edge_loads_and_resets_is_not_seen(tmp_path, case):
    """Stated limit: a wrong "proved". The outputs in the comments are those of Icarus, from the review."""
    body, pair = PULSE[case]
    gold = module(body + "  assign v = w;\n")
    result = compare(tmp_path, gold, edited(gold, pair))
    assert result.status == "proved", result


@needs_yosys
@pytest.mark.parametrize(("new", "status"), [("soft_q <= e & 1'b1;", "proved"), ("soft_q <= ~e;", "refuted")])
def test_an_ordinary_chain_of_resets_is_compared(tmp_path, new, status):
    """The reason for the limit: a synchroniser, a soft reset and the reset of a block."""
    gold = module(
        "  logic r1, r2, soft_q;\n"
        "  always_ff @(posedge ca or negedge ra_n) if (!ra_n) {r2, r1} <= 2'b0; else {r2, r1} <= {r1, 1'b1};\n"
        "  always_ff @(posedge ca or negedge r2) if (!r2) soft_q <= 1'b0; else soft_q <= e;\n"
        "  always_ff @(posedge ca or negedge soft_q) if (!soft_q) y <= 1'b0; else y <= d;\n"
        "  assign z = soft_q;\n  assign v = w;\n"
    )
    result = compare(tmp_path, gold, edited(gold, ("soft_q <= e;", new)))
    assert result.status == status, result
