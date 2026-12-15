"""The proof that an enable pin is 0 through logic in the parent (#52, `tests/ops/test_enable_proof.py`).

`check` reads the parent module alone, with each child instance kept as a box, in the process of
`hdl_vet.equiv` (the same lock, folder, mounts and time limit). The child process (`decide`) then

1. reads the module with `read_slang --keep-hierarchy`, maps memories to flops, makes async loads logic
   (`async2sync`) and runs `expose -evert`: the output of every child instance becomes a free input, and the
   connection of every pin of a child instance becomes an output port named `<instance>.<pin>`. Then `check`
   runs. A net with more than one driver (two assigns on a wire, an assign on the net of a child output, an
   input and a constant on one wire) makes the answer an error, "not off" (E9), because Yosys has joined the
   drivers into one net. It is found in the netlist: a bit with two drivers (input ports and cell outputs), an
   input port with a constant bit, or a "conflicting driver" warning of `check`. A wire with no driver is not
   refused;
2. runs two `sat` commands in one Yosys process, with `-enable_undef -seq 1 -set-def <each real input port>`: a
   `sat` with no goal that must find a model (the constraints can be met, E6), then
   `-prove <instance>.<pin> W'b0 -verify`: the pin must be defined and 0 in every bit. No `-set-init-*` option
   and no `-set-def` on a child output: each flop and each child output is any 4-state value on its own, so some
   can be x while others are defined (E7, E8: `===` turns an x into a 0). A real input port is always defined.
   An `x` or `z` on the pin is not 0;
3. when that fails, finds the new input ports of the parent in the cone of the pin (the netlist after step 1, so
   the cone stops at a flop and at a child), ties each of them to 0 with `-set`, and runs the two again.

The answer is "proved" with the detail `ports N: a b ...` (N = 0: the pin is off), or "refuted" or "error". The caller
treats anything but a "proved" with a well-formed list as "not off". The check does not model the state of a flop.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from hdl_vet import equiv, equiv_first

__all__ = ["check", "decide"]

_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_$]*\Z")
_PORTS = re.compile(r"ports (\d+):((?: [A-Za-z_][A-Za-z0-9_$]*)*)\Z")


def check(
    source: equiv.Source,
    module: str,
    instance: str,
    pin: str,
    new_ports: Sequence[str],
    *,
    params: Mapping[str, int | str] | None = None,
    timeout: float = 120.0,
) -> list[str] | None:
    """The new input ports of `module` to hold at 0 for `pin` of `instance` to be 0 (empty: 0 whatever they are).

    None when it was not proved, or the proof did not run, for any reason.
    """
    try:
        clean = equiv._clean_params(params)
        names = [module, instance, pin, *new_ports]
        if not all(_NAME.match(name) for name in names) or not equiv.available():
            return None
        if not all(Path(file).is_file() for file in source.files):
            return None
        equiv._check_defines(source.defines)

        def done(status: str, detail: str) -> equiv.Result:
            return equiv.Result(status, module, equiv._one_line(detail), 0.0)

        extra = {"pin": {"instance": instance, "pin": pin, "new": sorted(set(new_ports))}}
        with equiv._LOCK:
            if equiv._unknown_parameters(source, source, module, clean) is not None:
                return None
            answer = equiv._run_child(source, source, module, clean, {}, [], {}, timeout, done, extra)
    except Exception:
        return None
    found = _PORTS.match(answer.detail) if answer.status == "proved" else None
    if found is None:
        return None
    ports = found.group(2).split()
    return ports if len(ports) == int(found.group(1)) else None  # a detail that was cut is not a list


def read_script(module: str, params: Mapping[str, str]) -> str:
    flags = " ".join(f"-G {name}={value}" for name, value in params.items())
    lines = [
        "read_slang -j 1 --keep-hierarchy --no-synthesis-define --no-default-translate-off-format"
        f"{' ' + flags if flags else ''} -f gate.f --top {module}",
        f"hierarchy -top {module}",
        "proc",
        *equiv._MEMORY_PASSES,
        "memory_map",
        "opt_clean",
        "write_json gate_h.json",
        "attrmap -remove init",  # `sat` would start a flop at its initial value: the state is not known
        "async2sync",  # an async load becomes logic around a plain flop, which `sat` takes
        f"expose -evert {module}",  # the boxes go: their pins are ports now
        "opt_clean",
        "check",  # E9: its warning "multiple conflicting drivers" is read in `decide`
        "write_json gate_w.json",
        "write_rtlil gate.il",
    ]
    return "\n".join(lines) + "\n"


def sat_script(module: str, defined: Sequence[str], wire: str, width: int, ties: Mapping[str, int]) -> str:
    """Two `sat` runs in one process: the constraints can be met (E6), and the pin is 0.

    No `-set-init-*` and no `-set-def` on a child output: each flop and each child output is any 4-state
    value on its own, so some can be x while others are defined (E7, E8). A model with no goal comes first.
    """
    sets = "".join(f" -set-def {name}" for name in defined)
    sets += "".join(f" -set {name} {size}'b{'0' * size}" for name, size in ties.items())
    base = f"sat -enable_undef -seq 1{sets}"
    return f"read_rtlil gate.il\n{base} {module}\n{base} -prove {wire} {width}'b{'0' * width} -verify {module}\n"


def _holds(script: str, name: str) -> bool:
    """True when the model exists and the proof succeeds, and nothing says otherwise."""
    code, log = equiv._run_yosys(script, name)
    return (
        code == 0
        and log.count(equiv_first.GUARD_OK) == 1
        and log.count(equiv._FIRST_OK) == 1
        and equiv._FIRST_FAIL not in log
        and "SAT solving finished - no model found" not in log
    )


def _conflict(cut: Mapping[str, Any]) -> bool:
    """True when a bit has more than one driver in the netlist, or an input port has a constant bit (E9).

    A driver is an input port (a real one, or a free value that `expose` made) or an output pin of a cell. Two
    drivers on one net are one bit with two counts; an input port that is tied to a constant has a constant
    bit; a bit that nothing drives is not a conflict.
    """
    count: dict[int, int] = {}
    for port in cut["ports"].values():
        if port["direction"] == "output":
            continue
        for bit in port["bits"]:
            if not isinstance(bit, int):
                return True
            count[bit] = count.get(bit, 0) + 1
    for cell in cut["cells"].values():
        directions = cell.get("port_directions", {})
        for pin, bits in cell["connections"].items():
            if directions.get(pin) != "input":  # a pin with no direction may drive
                for bit in bits:
                    if isinstance(bit, int):
                        count[bit] = count.get(bit, 0) + 1
    return any(n > 1 for n in count.values())


def _cone(cut: Mapping[str, Any], wire: str) -> set[str]:
    """The input ports of the module that the bits of `wire` depend on, through the cells that are left."""
    reads: dict[int, list[int]] = {}  # an output bit of a cell -> every input bit of the cell
    for cell in cut["cells"].values():
        if equiv._keeps_state(str(cell["type"])):
            continue  # a flop cuts the cone: its output is a free value
        directions = cell.get("port_directions", {})
        pins = cell["connections"]
        ins = [b for p, bits in pins.items() if directions.get(p) != "output" for b in bits if isinstance(b, int)]
        for pin, bits in pins.items():
            if directions.get(pin) != "input":  # a pin with no direction counts as both
                for bit in bits:
                    if isinstance(bit, int):
                        reads.setdefault(bit, []).extend(ins)
    seen: set[int] = set()
    todo = [b for b in cut["ports"][wire]["bits"] if isinstance(b, int)]
    while todo:
        bit = todo.pop()
        if bit not in seen:
            seen.add(bit)
            todo += reads.get(bit, [])
    return {
        name
        for name, port in cut["ports"].items()
        if port["direction"] == "input" and seen & {b for b in port["bits"] if isinstance(b, int)}
    }


def decide(spec: Mapping[str, Any]) -> tuple[str, str]:
    """The child process: the answer for the pin of `spec["pin"]` (see the docstring of the module)."""
    module: str = spec["module"]
    wanted = spec["pin"]
    wire = f"{wanted['instance']}.{wanted['pin']}"
    code, log = equiv._run_yosys(read_script(module, spec["params"]), "pin")
    if code != 0:
        return "error", equiv._problem(log)
    before, cut = equiv._load("gate_h.json", module), equiv._load("gate_w.json", module)
    if before is None or cut is None:
        return "error", f"module {module} was not found"
    # E9: Yosys joins two drivers into one net, so the proof would read a wrong net
    if "conflicting driver" in log.lower() or _conflict(cut):
        return "error", "a net of the parent has more than one driver"
    if wire not in cut["ports"] or cut["ports"][wire]["direction"] != "output":
        return "error", f"the pin {wire} was not found in the netlist"
    width = len(cut["ports"][wire]["bits"])
    defined = [n for n, p in before["ports"].items() if p["direction"] == "input" and _NAME.match(n)]
    if _holds(sat_script(module, defined, wire, width, {}), "sat0"):
        return "proved", "ports 0:"
    need = sorted(_cone(cut, wire) & set(wanted["new"]))
    if not need:
        return "refuted", f"the pin {wire} can be 1, x or z"
    ties = {name: len(cut["ports"][name]["bits"]) for name in need}
    if _holds(sat_script(module, defined, wire, width, ties), "sat1"):
        return "proved", f"ports {len(need)}: {' '.join(need)}"
    return "refuted", f"the pin {wire} can be 1, x or z when {', '.join(need)} is 0"
