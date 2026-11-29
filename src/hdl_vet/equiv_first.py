"""What the first step tells `sat` about the first state of the flops (#139, #168, rules I9 to I25).

The rules are in tests/equiv/test_equiv_first_shared.py, test_equiv_first_shared_review.py and
test_equiv_first_groups.py.

The first step compares the two sides for one step. A flop that both sides have starts with one shared, defined
value. This is decided from the netlists that `prepared.json` holds (no Yosys, no pyslang), and it is told to
`sat` through the names of the nets:

- A flop is a public net whose bits are exactly the output bits of one or more state cells (rule I21): every bit
  of the net is an output bit of one of the cells, and every output bit of each of the cells is in the net. Yosys
  often writes one register as several cells. The names of the same bits are one flop (rule I14). When a cell is
  in more than one such net, the largest net is the flop and the nets inside it name nothing (rule I24); two such
  nets that share cells and are not one inside the other, and a cell that is in no such net, are other state
  (rules I24 and I25, the fallback below). A net made of bits of several flops, or of a part of one cell, names no
  flop and is ignored. A name is used only when it is a plain word (`_SAFE`: a letter or `_`, then letters,
  digits, `_`, `$`, `.`, `[`, `]`; these were measured to be read as one name by `rename` and `sat`). Any other
  name, such as `-wire`, would be read as an option or split, so a net with only such names is no flop (the
  fallback below, rule I19).
- A flop is shared when the other side has a flop of the same name (one that fits only one flop on each side) and
  each bit has the same kind on both sides (the two sides need not cut the register into the same cells, rule
  I22): no asynchronous pin, or an asynchronous reset to a constant with the same polarity and the same constant.
  The control of every cell of the flop that has a reset must be a function of the inputs alone (`_inputs_only`):
  a reset that comes from a flop can make the net undefined, and "defined" then pins the state of the flop to the
  reset value (measured), which rules out a defined value. The reader writes such a reset as an asynchronous load
  of a constant (`$aldff`), which counts as a reset. The net of a shared flop depends on nothing but the states of
  its own cells and on the inputs, which are defined, so the constraint on it does not rule out a value of another
  flop.
- A flop that is not shared and whose cells all have no asynchronous pin starts undefined (`-set-all-undef-at`).
  It is not shared when the other side has no flop of its name, or has one of another kind or another width, or
  when two flops of the gold fit one flop of the gate. A flop of the gate with an asynchronous reset to a constant
  in any cell that is not shared is not constrained: its net is forced by the reset while it is active, so an
  undefined constraint would rule out the inputs that have the reset active. It is left free, so it may start with
  any value, defined or undefined, and nothing is said about it, so that cannot rule out a value of another flop.
  The same flop in the gold is other state (rule I20, the fallback): free in the gold, it would have every defined
  value in turn, and a gate that only renames it would be "refuted".
- Fallback (rule I17, `constraints` returns None): when either side has any other state (a load of a net, a state
  cell of another kind, a state cell that is in no flop (no name that the solver can be given, no net that is exactly
  its cells), two nets that share cells with neither inside the other, an unshared flop of the gold with an
  asynchronous reset, a shared reset that does not come from the inputs alone), or when a net of the design has a
  name that starts with `hv_first_` (the names given here; there is no constraint on a net that the design named),
  nothing is constrained for the pair. The first step runs as rule I1 had it: `-set-init-undef`, every flop
  undefined, nothing shared. The limit: in a fallback pair a gate that adds a flop of its own to an output that
  the gold takes from a flop is a wrong "proved".
- Two holes of the undefined value itself, in both modes, are stated limits (issue #164, the end of
  test_equiv_first_shared_review.py): a gold that cancels an undefined flop with `a ^ a`, and `===` on an
  undefined flop. Both are a wrong "proved".
- Each net is told to `sat` once (a second constraint on the same bits replaces the first, silently, measured).
  The flops are disjoint sets of cells, so their bits are disjoint. A flop is renamed to `hv_first_...` first, so
  a name like `stage[1].r` needs no care. `equiv._FILES` puts a folder in front of `gold.f`, `gate.json` and the
  like when the run is mounted, so a flop is renamed in its own module, by its bare name, before the miter. The
  name that is used is the one name that both sides have for a shared flop, and the first name that is not a port
  for a flop that is not shared. When the name that is used is a port (the flop may have other names), the flop is
  renamed in the miter instead, which the rewrite does not touch; a port that is called `f`, `json` or `il` is not
  used as a name of a flop.

`hdl_vet.equiv` runs a `sat` with the options and no goal first: its log must say that a model was found, or the
constraints could not be met and every proof would pass with nothing checked (rule I13). That guard cannot see two
constraints on the same bits (the last one wins), which is why they are never made.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from typing import Any

__all__ = ["GUARD_OK", "constraints"]

GUARD_OK = "SAT solving finished - model found:"

_PLAIN = frozenset({"$dff", "$dffe", "$sdff", "$sdffe", "$sdffce"})
_RESET = frozenset({"$adff", "$adffe"})
_LOAD = frozenset({"$aldff", "$aldffe"})
_SAFE = re.compile(r"[A-Za-z_][A-Za-z0-9_$.\[\]]*\Z")  # a plain word: `rename` and `sat` read it as one name
_MOUNT = re.compile(r"(?:f|json|il)(?!\w)")  # `gold.` + this is text that `equiv._FILES` rewrites
_Kind = tuple[Any, ...]
# A flop: the bits of its net, the kind of each bit, the public names of exactly those bits, and the bits of the
# asynchronous controls of its cells (none for a flop without one).
_Flop = tuple[tuple[int, ...], tuple[_Kind, ...], list[str], list[Any]]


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


def _flops(side: Mapping[str, Any], keeps_state: Callable[[str], bool]) -> list[_Flop] | None:
    """The flops of a side, or None when it has state that is not in a named flop of a known kind (the fallback).

    A flop is a public net whose bits are exactly the output bits of one or more state cells (rule I21).
    """
    ports = set(side["ports"])
    cells: list[tuple[tuple[int, ...], tuple[_Kind, ...], list[Any]]] = []
    owner: dict[int, int] = {}  # state bit -> the cell that drives it
    for cell in side["cells"].values():
        kind = str(cell["type"])
        if not keeps_state(kind):
            continue
        if [p for p, d in cell.get("port_directions", {}).items() if d == "output"] != ["Q"]:
            return None
        bits = tuple(cell["connections"]["Q"])
        kinds = tuple(_kind(kind, cell, i) for i in range(len(bits)))
        if not all(isinstance(b, int) for b in bits) or any(k is None for k in kinds) or set(bits) & set(owner):
            return None
        owner.update({b: len(cells) for b in bits})
        cells.append((bits, kinds, cell["connections"].get("ARST", []) + cell["connections"].get("ALOAD", [])))  # type: ignore[arg-type]
    # The candidates: net bits -> (names, cells), for the nets that are exactly the outputs of whole cells.
    nets: dict[tuple[int, ...], list[str]] = {}
    for name, net in side.get("netnames", {}).items():
        bits = tuple(net["bits"])
        if net.get("hide_name") or not _SAFE.match(str(name)) or (name in ports and _MOUNT.match(str(name))):
            continue
        if bits and len(set(bits)) == len(bits) and all(b in owner for b in bits):
            nets.setdefault(bits, []).append(str(name))
    members = {bits: {owner[b] for b in bits} for bits in nets}
    whole = {
        bits: group
        for bits, group in members.items()
        if sum(len(cells[c][0]) for c in group) == len(bits)  # every output bit of each cell is in the net
    }
    top = [bits for bits, group in whole.items() if not any(group < other for other in whole.values())]
    covered: set[int] = set()
    for bits in top:
        if covered & whole[bits]:
            return None  # two nets that share cells and are not one inside the other (rule I24)
        covered |= whole[bits]
    if covered != set(range(len(cells))):
        return None  # a cell that is in no flop (rule I25)
    found: list[_Flop] = []
    for bits in sorted(top):
        kind_of = {b: k for c in whole[bits] for b, k in zip(cells[c][0], cells[c][1], strict=True)}
        control = [x for c in sorted(whole[bits]) for x in cells[c][2]]
        found.append((bits, tuple(kind_of[b] for b in bits), sorted(nets[bits]), control))
    return found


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


def constraints(
    gold: Mapping[str, Any], gate: Mapping[str, Any], keeps_state: Callable[[str], bool]
) -> tuple[list[str], list[str], str] | None:
    """What the first step adds to the script: lines before the miter, lines after it, the `sat` options.

    None is the fallback: nothing is constrained for the pair (rule I17).
    """
    gold_flops, gate_flops = _flops(gold, keeps_state), _flops(gate, keeps_state)
    if gold_flops is None or gate_flops is None:
        return None
    if any(str(n).startswith("hv_first_") for side in (gold, gate) for n in side.get("netnames", {})):
        return None  # a net of the design already has a name that is given here: fallback, never a constraint on it
    by_name = {name: j for j, (_, _, names, _) in enumerate(gate_flops) for name in names}
    claim: dict[int, list[int]] = {}  # gate flop -> gold flops that name it
    pick: dict[int, tuple[int, str]] = {}  # gold flop -> (gate flop, name), when only one gate flop fits
    for i, (bits, _, names, _) in enumerate(gold_flops):
        fits = {by_name[n] for n in names if n in by_name and len(gate_flops[by_name[n]][0]) == len(bits)}
        if len(fits) == 1:
            j = fits.pop()
            pick[i] = (j, next(n for n in names if n in gate_flops[j][2]))
            claim.setdefault(j, []).append(i)
    shared = {
        i: (j, name) for i, (j, name) in pick.items() if len(claim[j]) == 1 and gold_flops[i][1] == gate_flops[j][1]
    }
    if not all(
        _inputs_only(gold, gold_flops[i][3], keeps_state) and _inputs_only(gate, gate_flops[j][3], keeps_state)
        for i, (j, _) in shared.items()
    ):
        return None
    if any(i not in shared and any(k != ("plain",) for k in gold_flops[i][1]) for i in range(len(gold_flops))):
        return None  # an unshared reset flop of the gold, left free, would have every defined value in turn (I20)
    taken = {j for j, _ in shared.values()}
    before: dict[str, list[str]] = {"gold": [], "gate": []}
    after: list[str] = []
    options: list[str] = []
    ports = {"gold": set(gold["ports"]), "gate": set(gate["ports"])}

    def tell(side: str, names: list[str], new: str) -> str:
        """Rename the flop to `new` and return the name that `sat` is given."""
        name = next((n for n in names if n not in ports[side]), names[0])
        if name in ports[side]:
            after.append(f"rename {side}.{name} {new}")
            return new
        before[side].append(f"rename {name} {new}")
        return f"{side}.{new}"

    for i, (_, kinds, names, _) in enumerate(gold_flops):
        if i in shared:
            j, name = shared[i]
            a, b = tell("gold", [name], f"hv_first_gold{i}"), tell("gate", [name], f"hv_first_gate{j}")
            options.append(f"-set-def-at 1 {a} -set-def-at 1 {b} -set-at 1 {a} {b}")
        elif all(k == ("plain",) for k in kinds):
            options.append(f"-set-all-undef-at 1 {tell('gold', names, f'hv_first_gold{i}')}")
    for j, (_, kinds, names, _) in enumerate(gate_flops):
        if j not in taken and all(k == ("plain",) for k in kinds):
            options.append(f"-set-all-undef-at 1 {tell('gate', names, f'hv_first_gate{j}')}")
    first = [x for s in ("gold", "gate") if before[s] for x in (f"cd {s}", *before[s], "cd ..")]
    return first, (["cd miter", *after, "cd .."] if after else []), " ".join(options)
