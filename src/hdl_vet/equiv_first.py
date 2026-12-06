"""What the first step tells `sat` about the first state of the flops (#139, #168, rules I9 to I29).

The rules are in tests/equiv/test_equiv_first_shared.py, test_equiv_first_shared_review.py and
test_equiv_first_groups.py and test_equiv_first_groups_review.py.

The first step compares the two sides for one step. A flop that both sides have starts with one shared, defined
value. This is decided from the netlists that `prepared.json` holds (no Yosys, no pyslang), and it is told to
`sat` through the names of the nets:

- The state of a side is cut into bits, and the bits of the two sides are paired one by one (rule I26). The state
  bits are the output bits of the state cells; each has a kind and the asynchronous control of its cell. A state
  bit of the gold and a state bit of the gate are partners when some public net with the same name and the same
  width holds them at the same position on both sides. Every such net counts: the net of one cell, the net of a
  whole register, an alias. A net that only one side has pairs nothing, so it changes nothing (a register that
  Yosys cuts into several cells needs no special case). A name is used only when it is a plain word (`_SAFE`: a
  letter or `_`, then letters, digits, `_`, `$`, `.`, `[`, `]`; these were measured to be read as one name by
  `rename` and `sat`). Any other name, such as `-wire`, would be read as an option or split, so it pairs nothing
  and names nothing (rule I19).
- Partners are shared when both have the same kind (rule I27): no asynchronous pin, or an asynchronous reset to a
  constant with the same polarity and the same constant. The control of the cell of each reset bit must be a
  function of the inputs alone (`_inputs_only`), on both sides, else the pair falls back: a reset that comes from
  a flop can make the net undefined, and "defined" then pins the state of the flop to the reset value (measured),
  which rules out a defined value. The reader writes such a reset as an asynchronous load of a constant
  (`$aldff`), which counts as a reset. Partners of another kind are not shared, and are bits with no partner. A
  shared bit starts with one shared, defined value. The net of a shared bit depends on nothing but the states of
  its own cell and on the inputs, which are defined, so the constraint on it does not rule out a value of another
  flop.
- A plain bit with no partner is told through a public net of its own side that holds it (rule I29); a plain bit
  that no usable net holds is other state. In the gate it starts with a defined value, any value (`-set-def-at`,
  rule I30): 0 and 1 are both looked at, and an undefined value, which hardware cannot give and which the solver
  treats as a value of its own, never stands for it. So `(c === 1'b0)`, a `casez`, `(a ^ a) | d` and `a | ~a` of
  such a flop are answered as hardware does. The constraint is on that bit only; the visible net of a plain flop
  is its own state in the first step (the clock sample starts as no edge), so it rules out no value of another
  flop or of an input (measured: with the bit defined, a model exists for each input at 0 and at 1, and for the
  bit at 0 and at 1). In the gold it starts undefined (`-set-all-undef-at`, rule I34), and the gate may have any
  value where that undefined value reaches an output as an undefined value. Where the gold reads the bit with
  `===` or `!==`, the undefined start gives a defined value at the output, and the gate is held to it. A limit
  that follows: a flop that is renamed between the two sides and read with `===` on both is a right pair that is
  "refuted" (the flop of the gold has no partner and starts undefined, so `(b === 1'b0)` is a defined 0 there; the
  flop of the gate is defined, and the solver finds the value for which the gate gives 1). It was "proved" before
  rule I30; test_equiv_first_defined.py pins it. A bit with an asynchronous reset to a constant and no partner is
  not constrained when it is in the gate: its net is forced by the reset while it is active, so a constraint on
  the net would rule out the inputs that have the reset active. It is left free, so it may start with any value,
  defined or undefined, and nothing is said about it, so that cannot rule out a value of another flop. The same
  bit in the gold is other state (rule I20, the fallback): free in the gold, it would have every defined value in
  turn, and a gate that only renames it would be "refuted".
- Fallback (rules I17 and I28, `constraints` returns None): when either side has any other state (a load of a net,
  a state cell of another kind or with other outputs, a plain bit that no usable net holds, a reset bit of the
  gold with no partner, a shared reset that does not come from the inputs alone), or when a bit of one side has
  two different partners (I28), or when a net of the design has a name that starts with `hv_first_` (the names
  given here; there is no constraint on a net that the design named), nothing is constrained for the pair. The
  first step runs as rule I1 had it: `-set-init-undef`, every flop undefined (also those of the gate, so `===` and
  a value that cancels have the old answers there), nothing shared. The limit: in a fallback pair a gate that adds
  a flop of its own to an output that the gold takes from a flop is a wrong "proved".
- A gold that cancels an undefined flop (`a ^ a`, #164) is an "error", not "proved" (rules I35 to I38,
  tests/equiv/test_equiv_first_cancel.py). `cancelling` walks the netlist of the gold when the first step finds
  no difference: from each bit that starts undefined (a state bit with no partner)
  through the cells to the output ports. The first step is one time step, so a flop ends the way.
  The bit counts when two ways from it join in one cell, or when the way passes a cell that is no exact model
  of an undefined value (anything but a buffer, not, and, or, xor, xnor, a multiplexer, a reduction, a logic
  not, and, or). It is a walk over the cells with one bit mask per net, with no extra run of Yosys. A right
  pair whose gold has such logic is an "error" too, for the netlist decides. The other shape of #164 stays a
  stated limit, a wrong "proved" (test_equiv_first_groups_review.py): a flop of the gold with no partner of
  its kind. It holds in both modes. A pair that falls back is not checked (owner decision, rule I37): there
  the gold that cancels a flop stays a wrong "proved" (test_equiv_first_cancel.py).
- Each state bit is told to `sat` once (a second constraint on the same bits replaces the first, silently,
  measured): a shared pair through one name and position, a bit with no partner through one net. Bits that are
  next to each other in a net are one constraint on a range, `NET[7:4]` (a bit select and a range were measured to
  be taken as meant, and two ranges of one wire both hold). Each net that is used is renamed once to
  `hv_first_...`, so a name like `stage[1].r` needs no care. `equiv._FILES` puts a folder in front of `gold.f`,
  `gate.json` and the like when the run is mounted, so a net is renamed in its own module, by its bare name,
  before the miter. When the name is a port, the net is renamed in the miter instead, which the rewrite does not
  touch; a port that is called `f`, `json` or `il` is not used as a name. For a bit with no partner the first name
  that is not a port is used.

`hdl_vet.equiv` runs a `sat` with the options and no goal first: its log must say that a model was found, or the
constraints could not be met and every proof would pass with nothing checked (rule I13). That guard cannot see two
constraints on the same bits (the last one wins), which is why they are never made.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Mapping
from typing import Any

__all__ = ["GUARD_OK", "cancelling", "constraints"]

GUARD_OK = "SAT solving finished - model found:"

_PLAIN = frozenset({"$dff", "$dffe", "$sdff", "$sdffe", "$sdffce"})
_RESET = frozenset({"$adff", "$adffe"})
_LOAD = frozenset({"$aldff", "$aldffe"})
_SAFE = re.compile(r"[A-Za-z_][A-Za-z0-9_$.\[\]]*\Z")  # a plain word: `rename` and `sat` read it as one name
_MOUNT = re.compile(r"(?:f|json|il)(?!\w)")  # `gold.` + this is text that `equiv._FILES` rewrites
_Kind = tuple[Any, ...]


def _kind(kind: str, cell: Mapping[str, Any], index: int) -> _Kind | None:
    """What a state bit is: None when it is not a plain flop or a flop with an asynchronous reset to a constant."""
    if kind in _PLAIN:
        return ("plain",)
    params = cell.get("parameters", {})
    if kind in _RESET:
        value, polarity = str(params.get("ARST_VALUE", "")), str(params.get("ARST_POLARITY", ""))
        if re.fullmatch(r"[01]+", value) and re.fullmatch(r"[01]+", polarity) and index < len(value):
            return ("reset", int(polarity, 2), value[len(value) - 1 - index])
    if kind in _LOAD:
        # The reader writes an asynchronous reset as a load of a constant. A load of a net is no reset.
        value, polarity = cell["connections"].get("AD", []), str(params.get("ALOAD_POLARITY", ""))
        if re.fullmatch(r"[01]+", polarity) and index < len(value) and value[index] in ("0", "1"):
            return ("reset", int(polarity, 2), value[index])
    return None


def _state(side: Mapping[str, Any], keeps_state: Callable[[str], bool]) -> dict[int, tuple[_Kind, list[Any]]] | None:
    """The state bits of a side: bit -> (kind, control bits of its cell), or None when there is state that is not a
    plain flop or a flop with an asynchronous reset to a constant (the fallback)."""
    found: dict[int, tuple[_Kind, list[Any]]] = {}
    for cell in side["cells"].values():
        kind = str(cell["type"])
        if not keeps_state(kind):
            continue
        if [p for p, d in cell.get("port_directions", {}).items() if d == "output"] != ["Q"]:
            return None
        bits = cell["connections"]["Q"]
        kinds = [_kind(kind, cell, i) for i in range(len(bits))]
        if not all(isinstance(b, int) for b in bits) or any(k is None for k in kinds) or set(bits) & set(found):
            return None
        control = cell["connections"].get("ARST", []) + cell["connections"].get("ALOAD", [])
        found.update({b: (k, control) for b, k in zip(bits, kinds, strict=True)})
    return found


def _nets(side: Mapping[str, Any]) -> dict[str, tuple[Any, ...]]:
    """The public nets that have a name which can be given to a script: name -> bits."""
    ports = set(side["ports"])
    return {
        str(name): tuple(net["bits"])
        for name, net in side.get("netnames", {}).items()
        if not net.get("hide_name") and _SAFE.match(str(name)) and not (name in ports and _MOUNT.match(str(name)))
    }


def _inputs_only(side: Mapping[str, Any], bits: list[Any], keeps_state: Callable[[str], bool]) -> bool:
    """True when each bit is a constant or a function of the input ports alone (so it is defined in the first step)."""
    inputs = {b for port in side["ports"].values() if port["direction"] == "input" for b in port["bits"]}
    driver: dict[int, Mapping[str, Any]] = {}
    for cell in side["cells"].values():
        for pin, cell_bits in cell["connections"].items():
            if cell.get("port_directions", {}).get(pin) == "output":
                driver.update({b: cell for b in cell_bits if isinstance(b, int)})
    memo: dict[int, bool] = {}

    def clean(bit: Any) -> bool:
        if bit in ("0", "1") or bit in inputs:
            return True
        if not isinstance(bit, int):
            return False  # x or z
        if bit not in memo:
            memo[bit] = False  # a loop is not clean
            cell = driver.get(bit)
            if cell is not None and str(cell["type"]).startswith("$") and not keeps_state(str(cell["type"])):
                directions = cell.get("port_directions", {})
                memo[bit] = all(
                    clean(b) for pin, bs in cell["connections"].items() if directions.get(pin) == "input" for b in bs
                )
        return memo[bit]

    try:
        return all(clean(bit) for bit in bits)
    except RecursionError:
        return False  # a cone too deep to walk is not shown clean


def _group(places: list[tuple[str, int]]) -> list[tuple[str, int, int]]:
    """Runs (name, low, high) of positions that go up by one in the same net."""
    runs: list[list[tuple[str, int]]] = []
    for item in sorted(places):
        if runs and runs[-1][-1][0] == item[0] and runs[-1][-1][1] + 1 == item[1]:
            runs[-1].append(item)
        else:
            runs.append([item])
    return [(run[0][0], run[0][1], run[-1][1]) for run in runs]


def constraints(
    gold: Mapping[str, Any], gate: Mapping[str, Any], keeps_state: Callable[[str], bool]
) -> tuple[list[str], list[str], str, frozenset[int]] | None:
    """What the first step adds to the script: lines before the miter, lines after it, the `sat` options, and
    the bits of the gold that start undefined (rule I37).

    None is the fallback: nothing is constrained for the pair (rule I17).
    """
    gold_state, gate_state = _state(gold, keeps_state), _state(gate, keeps_state)
    if gold_state is None or gate_state is None:
        return None
    state = (gold_state, gate_state)
    if any(str(n).startswith("hv_first_") for side in (gold, gate) for n in side.get("netnames", {})):
        return None  # a net of the design already has a name that is given here: fallback, never a constraint on it
    nets = (_nets(gold), _nets(gate))
    ports = (set(gold["ports"]), set(gate["ports"]))
    # Rule I26: the bits that a common name holds at the same position are partners.
    pairs: dict[tuple[int, int], list[tuple[str, int]]] = {}
    for name in sorted(set(nets[0]) & set(nets[1])):
        if len(nets[0][name]) == len(nets[1][name]):
            for pos, (g, t) in enumerate(zip(nets[0][name], nets[1][name], strict=True)):
                if g in state[0] and t in state[1]:
                    pairs.setdefault((g, t), []).append((name, pos))
    for side in (0, 1):
        partner: dict[int, int] = {}
        if any(partner.setdefault(pair[side], pair[1 - side]) != pair[1 - side] for pair in pairs):
            return None  # rule I28
    shared: dict[tuple[int, int], list[tuple[str, int]]] = {}
    for (g, t), places in pairs.items():
        if state[0][g][0] != state[1][t][0]:
            continue  # another kind: not shared, both bits are alone
        if state[0][g][0] != ("plain",) and not (
            _inputs_only(gold, state[0][g][1], keeps_state) and _inputs_only(gate, state[1][t][1], keeps_state)
        ):
            return None  # a reset that comes from a flop can rule out a defined value
        shared[g, t] = places
    alone = tuple({b for b in state[s] if b not in {pair[s] for pair in shared}} for s in (0, 1))
    if any(state[0][b][0] != ("plain",) for b in alone[0]):
        return None  # a reset of the gold with no partner, left free, would have every defined value in turn (I20)
    new_names: dict[tuple[int, str], str] = {}
    before: dict[str, list[str]] = {"gold": [], "gate": []}
    after: list[str] = []

    def part(side: int, name: str, low: int, high: int) -> str:
        """Rename the net once; return the name of its bits `low` to `high` that `sat` is given."""
        label = ("gold", "gate")[side]
        if (side, name) not in new_names:
            new = f"hv_first_{label}{len(new_names)}"
            if name in ports[side]:
                after.append(f"rename {label}.{name} {new}")
                new_names[side, name] = new
            else:
                before[label].append(f"rename {name} {new}")
                new_names[side, name] = f"{label}.{new}"
        full = new_names[side, name]
        if low == 0 and high == len(nets[side][name]) - 1:
            return full
        return f"{full}[{high}:{low}]" if high > low else f"{full}[{low}]"

    options: list[str] = []
    # One constraint on each shared pair, through one name that holds it at one position (a port last).
    chosen = [min(places, key=lambda p: (p[0] in ports[0] or p[0] in ports[1], p)) for places in shared.values()]
    for name, low, high in _group(chosen):
        a, b = part(0, name, low, high), part(1, name, low, high)
        options.append(f"-set-def-at 1 {a} -set-def-at 1 {b} -set-at 1 {a} {b}")
    # Rule I29: a plain bit with no partner starts undefined, through a net that holds it.
    for side in (0, 1):
        plain = {b for b in alone[side] if state[side][b][0] == ("plain",)}
        where: dict[int, tuple[str, int]] = {}
        for name in sorted(nets[side], key=lambda n: (n in ports[side], n)):
            for pos, bit in enumerate(nets[side][name]):
                if bit in plain:
                    where.setdefault(bit, (name, pos))
        if set(where) != plain:
            return None  # a bit that no usable net holds is other state
        for name, low, high in _group(list(where.values())):
            # The gate: any defined value (rule I30). The gold: undefined, the gate may have any value (rule I34).
            options.append(f"{('-set-all-undef-at', '-set-def-at')[side]} 1 {part(side, name, low, high)}")
    first = [x for s in ("gold", "gate") if before[s] for x in (f"cd {s}", *before[s], "cd ..")]
    return first, (["cd miter", *after, "cd .."] if after else []), " ".join(options), frozenset(alone[0])


# --- rules I35 to I38: logic of the gold that could cancel an undefined start bit (#164) ---------------

_FLOPS = _PLAIN | _RESET | _LOAD
_UNARY = frozenset({"$not", "$pos", "$buf", "$_NOT_", "$_BUF_"})
_BITWISE = frozenset({"$and", "$or", "$xor", "$xnor", "$_AND_", "$_OR_", "$_XOR_", "$_XNOR_"})
_REDUCE = frozenset({"$reduce_and", "$reduce_or", "$reduce_xor", "$reduce_xnor", "$reduce_bool", "$logic_not"})
_LOGIC = frozenset({"$logic_and", "$logic_or"})
_MUX = frozenset({"$mux", "$_MUX_"})
_ASYNC = frozenset({"ARST", "ALOAD", "AD"})
_Fanin = list[tuple[Any, list[Any]]]


def _fanin(cell: Mapping[str, Any]) -> _Fanin | None:
    """For an exact cell: each output bit with the input bits it depends on. None: the model is not exact."""
    kind, pins = str(cell["type"]), cell["connections"]
    y = pins.get("Y", [])
    params = cell.get("parameters", {})

    def at(pin: str, k: int) -> list[Any]:
        bits = pins.get(pin, [])
        if k < len(bits):
            return [bits[k]]
        return [bits[-1]] if bits and str(params.get(f"{pin}_SIGNED", "0")).endswith("1") else []

    if kind in _UNARY:
        return [(b, at("A", k)) for k, b in enumerate(y)]
    if kind in _BITWISE:
        return [(b, at("A", k) + at("B", k)) for k, b in enumerate(y)]
    if kind in _MUX:
        return [(b, at("A", k) + at("B", k) + pins.get("S", [])[:1]) for k, b in enumerate(y)]
    if kind == "$pmux":
        width, sel = len(y), pins.get("S", [])
        return [(b, at("A", k) + [pins["B"][i * width + k] for i in range(len(sel))] + sel) for k, b in enumerate(y)]
    if kind in _REDUCE or kind in _LOGIC:
        every = pins.get("A", []) + (pins.get("B", []) if kind in _LOGIC else [])
        return [(b, every if k == 0 else []) for k, b in enumerate(y)]
    return None


def _named(side: Mapping[str, Any], bit: int) -> str:
    for name, net in side.get("netnames", {}).items():
        if not net.get("hide_name") and bit in net["bits"]:
            return str(name) if len(net["bits"]) == 1 else f"{name}[{net['bits'].index(bit)}]"
    return f"bit {bit}"


def cancelling(side: Mapping[str, Any], starts: Collection[int]) -> str | None:
    """The name of a bit that starts undefined and that logic could cancel on its way to an output, or None.

    `starts`: the bits that start undefined (rule I37).
    The first step is one time step, so a flop ends the way: its output is its start value and its
    data pin leads nowhere; its async pins act as a multiplexer. A cell that is no exact model counts
    too (rule I35). The check is a walk over the netlist, from the start bits in step with
    the cells, one bit mask per net: two ways join in a cell when a start bit is on two inputs of one output.
    """
    cells = side["cells"]
    driver: dict[Any, str] = {}
    for name, cell in cells.items():
        if "port_directions" not in cell:
            return "a cell with no pin directions"  # fail safe
        for pin, bits in cell["connections"].items():
            if cell["port_directions"].get(pin) == "output":
                driver.update({b: name for b in bits if isinstance(b, int)})
    if not starts:
        return None
    index = {b: 1 << i for i, b in enumerate(sorted(starts))}

    def inputs(name: str) -> list[Any]:
        """The input bits that decide the outputs of a cell. A flop shows its start value in the first step, and
        only its asynchronous pins (`ARST`, `ALOAD`, `AD`) can change it: its clock, data, enable and
        synchronous reset do not."""
        cell = cells[name]
        only = _ASYNC if str(cell["type"]) in _FLOPS else None
        return [
            b
            for pin, bits in cell["connections"].items()
            if cell["port_directions"].get(pin) == "input" and (only is None or pin in only)
            for b in bits
            if isinstance(b, int)
        ]

    cone: set[Any] = set()  # the nets that an output of the gold depends on
    todo = [b for port in side["ports"].values() if port["direction"] != "input" for b in port["bits"]]
    while todo:
        bit = todo.pop()
        if isinstance(bit, int) and bit not in cone:
            cone.add(bit)
            if bit in driver:
                todo.extend(inputs(driver[bit]))
    mask: dict[Any, int] = {}
    done: dict[str, int] = {}  # cell -> 1 while it is walked, 2 when done
    bad = 0
    for first in sorted(driver.values()):
        stack = [first]
        while stack:
            name = stack[-1]
            if done.get(name) == 2:
                stack.pop()
                continue
            done[name] = 1
            waits = [driver[b] for b in inputs(name) if b in driver and done.get(driver[b]) != 2]
            if any(done.get(w) == 1 for w in waits if w != name) or name in waits:
                return "a combinational loop"  # fail safe
            if waits:
                stack.extend(waits)
                continue
            cell, got = cells[name], [mask.get(b, 0) for b in inputs(name)]
            outs = [
                b
                for pin, bits in cell["connections"].items()
                if cell["port_directions"].get(pin) == "output"
                for b in bits
            ]
            seen = {b for b in outs if isinstance(b, int) and b in cone}
            if str(cell["type"]) in _FLOPS:
                pins = cell["connections"]
                for k, b in enumerate(pins["Q"]):
                    once = twice = 0
                    for m in (
                        index.get(b, 0),
                        *(mask.get(x[0], 0) for x in (pins.get("ARST", []), pins.get("ALOAD", [])) if x),
                        *(mask.get(x[k], 0) for x in [pins.get("AD", [])] if k < len(x)),
                    ):
                        twice |= once & m
                        once |= m
                    mask[b] = once
                    bad |= twice if b in cone else 0
            elif (fanin := _fanin(cell)) is not None:
                for b, deps in fanin:
                    once = twice = 0
                    for m in (mask.get(d, 0) if isinstance(d, int) else 0 for d in deps):
                        twice |= once & m
                        once |= m
                    mask[b] = once | index.get(b, 0)
                    bad |= twice if b in cone else 0
            else:
                total = 0
                for m in got:
                    total |= m
                for b in outs:
                    mask[b] = total | index.get(b, 0)
                bad |= total if seen else 0
            done[name] = 2
            stack.pop()
    if not bad:
        return None
    low = (bad & -bad).bit_length() - 1
    return _named(side, sorted(starts)[low])
