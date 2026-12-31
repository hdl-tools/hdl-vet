"""Equivalence check of one module before and after an edit, with Yosys from PyPI.

`check(gold, gate, module)` compares the module of the Source `gold` with the module of
the same name of the Source `gate`. The tool is the optional extra `hdl-vet[equiv]`
(the package `yowasp-yosys`). Nothing of it is imported here at module import time.

Every check runs in a process of its own, started without a shell: this file, run as a
script by the same Python. The child reads a small specification from a temporary
folder, runs Yosys on it, and writes its answer back to that folder. The parent never
loads Yosys, so a crash or a time-out of the tool cannot reach the caller.

Each side is read once, made into plain logic (unpacked arrays are mapped to flops), and
written as a netlist. The checks below read that netlist. The proof flow is `clk2fflogic`,
`equiv_make`, `equiv_simple -undef -seq 5`, `equiv_induct -undef -seq 5` and
`equiv_status -assert`, then the first step (`sat` on a miter, every flop undefined). Only a complete,
explicit proof is "proved".

What the engine does so that "proved" is true
- Undefined values (`-undef`): x in the gate, or a net nobody drives, is a difference. x in the
  gold means that the gate may have any value.
- Clocks: `clk2fflogic` makes every flop logic around a state cell that steps with a global clock, and
  the clock of the design is an input like the others. A step is half a clock period or a pulse: in a
  step that is no clock edge the flops hold and an asynchronous reset, set or load still acts, so a
  reset pulse between two edges is compared. Every flop of both sides must be clocked by a bit of an input
  port, through buffers and inverters only. Several clocks, and both edges of one clock, are compared. When the
  set of clocks (a bit with its edge) differs between the sides and both sides have flops, the answer is
  "refuted" and no proof is run.
- Initial values (`logic r = 1'b1;`, an `initial` block) on either side: "error", also when both
  sides are identical. The proof is by induction and has no start state.
- Children named in `same`: the engine compares the module of each such instance, with
  everything below it and its parameter values, between the two sides. A difference is an "error"
  that names the instance. An instance of another module on the other side is an "error" too.
- Children named in `inert={"child": ["en_i", ...]}`: a child that the caller has proved on its own, with the
  inputs that only the gate's child has. Such a child is a black box on both sides and is not compared. The
  engine itself checks, on the netlists, that each instance of it is on both sides, that apart from the named
  inputs the two boxes have the same ports and the same parameter values, and that after the ties each named
  input of each instance is the constant 0 (see `hdl_vet.equiv_inert`). Anything else is an "error" that names
  the instance and the pin. The other connections of the box are compared as for a `same` child. A module in
  `same` and in `inert` is an "error".
- Names in `params` must be parameters of the module on both sides (checked with the reader of
  `hdl_vet.slang_adapter`, because Yosys drops an unknown name without a word).

Stated limits (each gives "error" or "refuted", except those that say "proved" or "wrong proved")
- A net with more than one driver is "error" (two tri-state drivers are compared as they are). With boxes,
  such a net makes the comparison run again with every child inside: a pin of a box is a free input, which
  would win over the other driver. That second run takes longer and can reach the timeout. It cannot help
  when a child that is flattened drives a net that the parent drives too: that is "error". Tri-state drivers
  in two different modules are "error" as well: slang puts a `$buf` on the port connection, so the drivers
  are not all tri-state.
- The set of clocks is strict. It counts only the flops that the clean-up leaves: those that something
  reads, or that have `keep`. An edit that removes the last such flop of a clock, or adds one on a new
  clock, is "refuted" although the outputs are the same. An edit that starts to read a flop that nothing
  read before can be "refuted" for the same reason.
- The proof does not model metastability. A synchroniser is logic as any other: taking a stage out is
  "refuted" because the output comes earlier, not because the crossing is unsafe. An edit that makes a
  crossing unsafe but keeps the function of every cycle is "proved".
- A clock that reaches a flop through a mux that is not tied or a divider, latches, an asynchronous set
  together with a reset on one flop, interface ports, and memories that cannot be mapped to flops: "error".
  A clock through an inverter is the other edge of the input and is compared. An inverter on a vector of
  clocks is an "error". Flops with different asynchronous resets are compared.
- A step of the proof is half a clock period or a pulse, and the proof looks a fixed number of
  steps back (`_SEQ`). A chain of two or more registers that are renamed between the two sides is
  "refuted", also when the logic is the same: the clock is free, so the proof cannot take the
  registers as unchanged. A single renamed register, and a rewrite that keeps the names, are
  compared. A rewrite that keeps the name of an internal signal but changes what it carries:
  "refuted".
- A flop that reads its clock as data (the clock input reaches a data, enable or synchronous reset pin
  through any logic, on either side): "error" that asks for a waiver. The proof takes the data from the
  step before the edge, where the clock still has its old value. Such a module gives "error" for every edit
  that leaves the set of clocks the same; when the sets differ, the set check answers first with "refuted".
- A flop whose own clock reaches its asynchronous reset, set or load pin through any logic, for either edge
  (K8), on either side: "error" that asks for a waiver. The model keeps a reset active in the step in which
  it ends. When the edge of the clock itself ends the reset, the flop never loads its data in the model, so
  a change of the data was a wrong "proved". The clock of another flop on an asynchronous pin is compared.
- The proof compares settled values. When one edge loads a flop and also makes another flop reset it, the
  flop makes a short pulse that the proof does not see. If it drives an asynchronous pin of a third flop, an
  edit can be a wrong "proved" (pinned in tests/equiv/test_equiv_clocks.py).
- A memory with an asynchronous reset makes the proof slower: 16 words of 8 bits take about 10 seconds,
  64 words about two minutes, and more can reach the time limit ("error").
- The first state of a flop is compared in one step, after a proof that is "proved" (`first_script`,
  `hdl_vet.equiv_first`): every input is defined, and the outputs must agree by the rule for undefined
  values. The state bits of the two sides are paired one by one: a state bit of the gold and one of the
  gate are partners when a public net with the same name and width holds them at the same position (any
  net counts: the net of one cell, a whole register that Yosys cut into several cells, an alias; a net
  that only one side has pairs nothing). Partners start with one shared, defined value, any value, when
  they have the same kind: no asynchronous pin, or an asynchronous reset to the same constant with the
  same polarity whose control is a function of the inputs alone. The net of a shared bit then depends on
  nothing but the states of its own cell and the inputs, so the constraint cannot rule out a value of
  another flop. A plain bit of the gold with no partner starts undefined (the gate may have any value
  where that undefined value reaches an output as an undefined value; where the gold reads the bit with
  `===` or `!==`, the output is defined and the gate is held to it); the same bit of the gate starts with
  a defined value, any value, so `===` on it, or a value of it that cancels, is answered as hardware does.
  A bit of the gate with an asynchronous reset to a constant and no partner is left free (defined or
  undefined, which holds the undefined start), because its net is forced by the reset while it is active.
  A name is used only when it is a plain word (a letter or `_`, then letters, digits, `_`, `$`, `.`, `[`,
  `]`). Fallback: when either side has any other state (a load of a net, a state cell of another kind, a
  plain bit that no usable net holds, a bit of the gold with a reset and no partner, a shared reset that
  comes from a flop, a bit with two partners), or a net of the design is named `hv_first_...`, the pair
  runs as before the shared value: every flop undefined, also those of the gate, nothing shared. A gold
  that cancels an undefined flop (`a ^ a`, or an arithmetic cell or a comparison on it) is "error", not
  "proved", also for a right pair, and asks for a waiver (#164, `equiv_first.cancelling`); a pair that falls
  back is not checked, so there it stays a wrong "proved". A flop of the
  gold with no partner of its kind is a stated limit, a wrong "proved"
  (tests/equiv/test_equiv_first_groups_review.py). In a fallback pair
  a gate that adds a flop of its own to an output that the gold takes from a flop is a wrong "proved", and
  a module with a flop that loads a net asynchronously is such a pair for every edit. A flop that is
  renamed between the two sides and read with `===` on both is a right pair that is "refuted" (it was
  "proved" before the gate flop was defined; see test_equiv_first_defined.py). A flop that is renamed
  between the two sides is not shared, and a gate that renames a flop and adds a flop of its own to the
  same output in one edit is not seen by this step. A difference is "refuted" ("first state" in the
  detail). In the shared mode a `sat` with the same constraints and no goal must report a model before the
  proof, else the answer is "error" (constraints that cannot be met would pass every proof with nothing
  checked); it cannot see two constraints on the same bits, since the last one wins, so no bit is told
  twice. The cells `$specify2`, `$specify3`, `$specrule` and `$print` are taken out first; a run that
  fails, except by the time limit, is an "error" that starts with "the first state could not be checked:
  ". The step is one step. I7: the step is skipped when neither side has a cell that keeps state (a flop,
  a latch, a memory or another state primitive); an instance of a black box does not count. I8:
  `opt_merge` runs before `sat`, so that two equal copies of the same logic are one cell. The step can
  still reach the time limit when an edit rewrites arithmetic in front of a wide multiplier; the detail
  then says "timed out" (the whole run is stopped, so that detail has no "the first state could not be
  checked: " prefix). The memory passes of the read step run without `opt_mem`, because it makes a bit
  that is only written with a constant that constant (#159).
- A wide multiplier written another way can reach the timeout.
- A change of the signedness of a port or of the order of the ports is "proved": the module
  computes the same, but a parent that connects by position sees a change. The structure
  comparison of the sign-off reports it. A change of the order of the fields of a struct port is
  "refuted": the bits of the port move (measured 2026-12-07, test_stated_limits_stage9.py).
- A module with a clock-domain bridge costs a proof now: about a minute for `bag_ahb2apb`.
- A memory of 1000 words of 32 bits reaches the timeout. A parameter value cannot be a string.
- Where the gold has an x that reaches an output, the proof may still be "proved" (the gate may
  choose). The detail then says "the gold has undefined values on " and names those outputs. They
  are found by one more proof of the gold against itself, the undriven bits as 0 against the same
  bits as free values that are independent of each other, run only when the
  gold has an x constant or a used net that nothing drives, or a select that can leave its range, or a
  division or modulo whose divisor can be zero (it cannot only when a bit of it is the constant 1 in the
  netlist).
  A constant x or z bit on an output port or on a box pin counts at once (`n / 4'd0` is folded to x).
  `Result.undefined_seen` is True when a named net, or the output of such a select or division, leads through the
  netlist of the gold to an output port or to an input pin of a box (see `_leads_outside`), or when that
  cannot be told. The caller then turns the "proved" into an "error".
- Defines: a name must be a plain identifier. A value is passed on as it is, with `"` escaped,
  except that a value with `$`, a backslash or a line break is an "error" that names the define
  (the reader's file would expand or change it). The same holds for a path or an include folder
  that holds a quote, a backslash, `$` or a line break. `defines` of a wrong type raises TypeError.
- The report of undefined values has a time budget of its own (30 s, a second process). When it
  runs out or fails, the answer of the engine is still "proved". The detail says that the report
  could not be made, and the sign-off (`prove.py`) counts that answer as an "error".
  The report does not see an undefined value of the gold that cancels (`u ^ u`). The one that a
  division by zero makes is not seen either, but it counts through its cell, as a select does.
- A combinational loop (#143): before the proof, the netlist of each side (gold first, after the ties and
  the clean-up) is searched for a path from a cell output back to one of its inputs that passes no flop.
  A loop on either side, also the same on both, is an "error" ("combinational loop", the side, a net name).
  Bit by bit are `&`, `|`, `^`, `~`, a mux and a buffer; any other cell takes every output bit from every
  input bit, so a vector that feeds its low bits into an adder is an "error" although it is no loop. A
  `case` mux (`$pmux`) is followed bit by bit too (Q8). A flop with an asynchronous load passes its load
  value and load condition to its output (Q7). The net name is a source name when one is on the loop (Q9). A
  child that is flattened is looked through; a black box (`same=`) cuts the path, so a loop through it is
  not seen. A loop that the clean-up removes is not reported. A loop on purpose needs a waiver.
- Checks run one at a time (a lock). The lock holds for the threads of one process, not for two
  processes.
"""

from __future__ import annotations

import contextlib
import importlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from hdl_vet import equiv_first, equiv_inert

__all__ = ["Result", "Source", "available", "check"]

_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_$]*\Z")
_PORT_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_$.]*\Z")
_VALUE = re.compile(r"[A-Za-z0-9_'.+\-]+\Z")
_MACRO_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
_MOUNT = "/hostfs_"  # POSIX: the child sees the top-level folder NAME of the host as /hostfs_NAME (see `_Seen`)
_MOUNT_IN_TEXT = re.compile(r"/hostfs_([^/\s'\"]+)")
_FILES = re.compile(r"(?<![\w/.-])((?:gold|gate)(?:_h|_w)?\.(?:f|json|il)|prepared\.(?:il|json)|check\.json)(?!\w)")
_REPORT_TIMEOUT = 30.0  # seconds for the report of undefined values, apart from the timeout of the proof
_MAX_DETAIL = 300
_LOCK = threading.Lock()


@dataclass(frozen=True)
class Source:
    """The files of one side, in file-list order, with its include folders and defines."""

    files: Sequence[Path | str]
    incdirs: Sequence[Path | str] = ()
    defines: Mapping[str, str | None] = field(default_factory=dict)


@dataclass(frozen=True)
class Result:
    """`status` is "proved", "refuted" or "error"; `detail` is one line of text."""

    status: str
    module: str
    detail: str
    seconds: float
    # True when the answer is an "error" only because the engine cannot take the interface of an inert child
    # (a name it cannot handle, a port that is not as `inert` says). The caller can then compare without
    # `inert`. It is never True for a pin that is not 0, a net with two drivers or another parameter value.
    inert_refused: bool = False
    # True when a "proved" rests on an undefined value of the gold that can be seen from outside the module
    # (see `_leads_outside`), or when that could not be told. The caller turns such a "proved" into an "error".
    undefined_seen: bool = False


def available() -> bool:
    """True when the Yosys package can be used."""
    try:
        return importlib.util.find_spec("yowasp_yosys") is not None
    except (ImportError, ValueError):
        return False


# --- the parent: validate, set up a folder, start the child, read its answer -----------------------


def check(
    gold: Source,
    gate: Source,
    module: str,
    *,
    params: Mapping[str, int | str] | None = None,
    tie: Mapping[str, int] | None = None,
    same: Iterable[str] = (),
    inert: Mapping[str, Sequence[str]] | None = None,
    ignore_assertions: bool = False,
    timeout: float = 300.0,
) -> Result:
    """Compare `module` of `gold` (before) with `module` of `gate` (after).

    With `ignore_assertions`, the reader leaves the assertions of both sides out (#50); the caller says so only
    when none of them can write logic (`hdl_vet.slang_adapter.assertions`).
    Raises TypeError or ValueError only for a wrong call. Every other problem is an answer
    with the status "error".
    """
    started = time.monotonic()
    clean_params = _clean_params(params)
    clean_tie = _clean_tie(tie)
    clean_same = _clean_same(same)
    clean_inert = _clean_inert(inert)
    for side in (gold, gate):
        _check_defines(side.defines)
    if not isinstance(module, str) or not _IDENT.match(module):
        raise ValueError(f"not a module name: {module!r}")
    if isinstance(timeout, bool) or not isinstance(timeout, int | float) or timeout <= 0:
        raise ValueError(f"timeout must be a positive number of seconds: {timeout!r}")

    def done(status: str, detail: str) -> Result:
        if os.name != "nt":
            detail = _MOUNT_IN_TEXT.sub(r"/\1", detail)
            # The part after the mount prefix is the top-level folder's name, so the
            # group is kept. It held a control byte, which went into the message.
        return Result(status, module, _one_line(detail), time.monotonic() - started)

    both = sorted(set(clean_same) & set(clean_inert))
    if both:
        return done("error", f"{', '.join(both)} is named in same and in inert: a child is one or the other")
    if module in clean_inert:
        return done("error", f"the module {module} is named in inert: only a child can be")
    if not available():
        return done("error", "Yosys is not installed: install the extra hdl-vet[equiv]")
    for side in (gold, gate):
        for file in side.files:
            if not Path(file).is_file():
                return done("error", f"cannot read {Path(file)}: no such file")
    with _LOCK:  # one Yosys process at a time, also across threads
        started = time.monotonic()  # the time of a check does not include the wait for the lock
        try:
            wrong = _unknown_parameters(gold, gate, module, clean_params)
            if wrong is not None:
                return done("error", wrong)
            extra = {"ignore_assertions": True} if ignore_assertions else None
            return _run_child(
                gold, gate, module, clean_params, clean_tie, clean_same, clean_inert, timeout, done, extra
            )
        except OSError as exc:
            return done("error", f"cannot run the check: {exc}")


def _run_child(
    gold: Source,
    gate: Source,
    module: str,
    params: dict[str, str],
    tie: dict[str, int],
    same: list[str],
    inert: dict[str, list[str]],
    timeout: float,
    done: Callable[[str, str], Result],
    extra: Mapping[str, Any] | None = None,  # more keys of the specification (`hdl_vet.equiv_pin`)
) -> Result:
    with tempfile.TemporaryDirectory(prefix="hdl_vet_equiv_", ignore_cleanup_errors=True) as folder:
        work = Path(folder)
        (work / "tmp").mkdir()
        seen = _Seen()
        forms = {work.as_posix(), str(work), work.resolve().as_posix(), str(work.resolve())}
        finish = done

        def done(status: str, detail: str) -> Result:
            for form in sorted(forms, key=len, reverse=True):
                detail = re.sub(re.escape(form) + r"[/\\]?", "", detail, flags=re.IGNORECASE)
            detail = re.sub(re.escape(work.name), "", detail, flags=re.IGNORECASE)
            return finish(status, detail)

        try:
            work_seen = seen(work)
            forms.add(work_seen)
            _write_list(work / "gold.f", gold, seen)
            _write_list(work / "gate.f", gate, seen)
        except _Refused as exc:
            return done("error", str(exc))
        spec = {"module": module, "params": params, "tie": tie, "same": same, "inert": inert, **(extra or {})}
        (work / "spec.json").write_text(json.dumps(spec), encoding="utf-8")
        # The child must not put its scratch folders outside the work folder (the Yosys runtime
        # makes one in the temp folder of each run), so the temp variables point inside it.
        env = dict(os.environ)
        for name in ("TEMP", "TMP", "TMPDIR"):
            env[name] = str(work / "tmp")
        # The user's own YOWASP_MOUNT must not reach the child. On POSIX ours replaces it (see `_Seen`);
        # on Windows the default mounts of the drives are right.
        env.pop("YOWASP_MOUNT", None)
        env.pop("HDL_VET_HOSTFS", None)
        if os.name != "nt":
            env["YOWASP_MOUNT"] = ":".join(f"{_MOUNT}{top}=/{top}" for top in sorted(seen.tops))
            env["HDL_VET_HOSTFS"] = work_seen
        try:
            done_run = _spawn(work, ["spec.json"], env, timeout)
        except subprocess.TimeoutExpired:
            return done("error", f"timed out after {timeout:g} s: the Yosys process was stopped")
        except OSError as exc:
            return done("error", f"cannot start the Yosys process: {exc}")
        answer = _read_answer(work / "result.json")
        if answer is None:
            tail = (done_run.stderr or done_run.stdout or "").strip().splitlines()
            reason = tail[-1] if tail else f"exit code {done_run.returncode}"
            # The usual cause is that the child could not read the design. On macOS a
            # folder such as Documents is readable only with the user's permission,
            # which a process started by a daemon or by cron does not inherit.
            return done(
                "error",
                f"the Yosys process stopped without an answer: {reason}"
                " (check that this process may read the design's files)",
            )
        if answer[0] == "proved" and inert:
            complaint = _parameters_differ(gold, gate, module, params, work / "boxes.json")
            if complaint is not None:
                return done("error", complaint)
        if answer[0] == "proved" and (work / "report.wanted").exists():
            text, visible = _report(work, env)
            return replace(done("proved", f"{answer[1]}; {text}"), undefined_seen=visible)
        answered = done(answer[0], answer[1])
        if answer[0] == "error" and (work / "interface.flag").exists():
            return replace(answered, inert_refused=True)
        return answered


def _spawn(work: Path, args: list[str], env: Mapping[str, str], timeout: float) -> subprocess.CompletedProcess[str]:
    # -P: this file's folder is not put on the path (its modules could shadow the standard ones).
    # Nothing else is hidden, so the child sees the packages that `available()` saw.
    command = [sys.executable, "-P", str(Path(__file__).resolve()), *args]
    # S603: a fixed command (this interpreter, this file) with file names; no shell, no user text.
    return subprocess.run(  # noqa: S603
        command, cwd=work, env=dict(env), capture_output=True, text=True, timeout=timeout, check=False
    )


def _report(work: Path, env: Mapping[str, str]) -> tuple[str, bool]:
    """The report of undefined values of the gold, from a second process with its own time budget.

    Returns the text and whether an undefined value can be seen from outside the module (`_leads_outside`).
    It never changes the status: when it cannot be made, the text says so and the second value is True.
    """
    unknown = "could not tell whether the gold has undefined values"
    try:
        _spawn(work, ["spec.json", "report"], env, _REPORT_TIMEOUT)
        data = json.loads((work / "report.json").read_text(encoding="utf-8"))
        names = [str(n) for n in data["names"]]
        seen = bool(data["seen"])
    except (subprocess.TimeoutExpired, OSError, ValueError, KeyError, TypeError):
        return unknown, True
    return ("the gold has undefined values on " + ", ".join(names) if names else ""), seen


def _unknown_parameters(gold: Source, gate: Source, module: str, params: Mapping[str, str]) -> str | None:
    """None when every name in `params` is a parameter of `module` on both sides, else the complaint.

    The reader drops an unknown `-G` name without a word, so the names are checked with slang
    (the pyslang of `hdl_vet.slang_adapter`, which sees the parameters of the text), not with Yosys.
    """
    if not params:
        return None
    from hdl_vet import slang_adapter  # ADR-0002 D1

    for label, side in (("gold", gold), ("gate", gate)):
        try:
            known = slang_adapter.parameter_names(side.files, side.incdirs, side.defines, module)
        except Exception as exc:  # ADR-0003 D1
            return f"cannot read the parameters of {module} in the {label}: {exc}"
        for name in params:
            if name not in known:
                return f"{name} is not a parameter of {module} in the {label}"
    return None


def _check_defines(defines: Mapping[str, str | None]) -> None:
    if not isinstance(defines, Mapping):
        raise TypeError("defines must be a mapping of macro names to str or None values")
    for name, value in defines.items():
        if not isinstance(name, str):
            raise TypeError(f"a macro name must be a str, not {type(name).__name__}")
        if value is not None and not isinstance(value, str):
            raise TypeError(f"the value of the macro {name} must be a str or None, not {type(value).__name__}")


class _Refused(Exception):
    """Something of the sources that cannot be passed to the reader faithfully; the answer is an error."""


def _clean_params(params: Mapping[str, int | str] | None) -> dict[str, str]:
    if params is None:
        return {}
    if not isinstance(params, Mapping):
        raise TypeError("params must be a mapping of parameter names to int or str values")
    clean: dict[str, str] = {}
    for name, value in params.items():
        if not isinstance(name, str) or not _IDENT.match(name):
            raise ValueError(f"not a parameter name: {name!r}")
        if isinstance(value, bool) or not isinstance(value, int | str):
            raise TypeError(f"the value of parameter {name} must be an int or a str, not {type(value).__name__}")
        text = str(value)
        if not _VALUE.match(text):
            raise ValueError(f"the value of parameter {name} is not a plain constant: {text!r}")
        clean[name] = text
    return clean


def _clean_tie(tie: Mapping[str, int] | None) -> dict[str, int]:
    if tie is None:
        return {}
    if not isinstance(tie, Mapping):
        raise TypeError("tie must be a mapping of input port names to int values")
    clean: dict[str, int] = {}
    for name, value in tie.items():
        if not isinstance(name, str) or not _PORT_NAME.match(name):
            raise ValueError(f"not a port name: {name!r}")
        if isinstance(value, bool) or not isinstance(value, int):
            raise TypeError(f"the tie value of {name} must be an int, not {type(value).__name__}")
        if value < 0:
            raise ValueError(f"the tie value of {name} must not be negative")
        clean[name] = int(value)
    return clean


def _clean_inert(inert: Mapping[str, Sequence[str]] | None) -> dict[str, list[str]]:
    if inert is None:
        return {}
    if not isinstance(inert, Mapping):
        raise TypeError("inert must be a mapping of module names to lists of input names")
    clean: dict[str, list[str]] = {}
    for name, pins in inert.items():
        if not isinstance(name, str):
            raise TypeError(f"a module name must be a str, not {type(name).__name__}")
        if not _IDENT.match(name):
            raise ValueError(f"not a module name: {name!r}")
        if isinstance(pins, str) or not isinstance(pins, Sequence):
            raise TypeError(f"the inputs of {name} must be a list of names")
        for pin in pins:
            if not isinstance(pin, str):
                raise TypeError(f"an input name of {name} must be a str, not {type(pin).__name__}")
            if not _IDENT.match(pin):
                raise ValueError(f"not an input name: {pin!r}")
        if not pins:
            raise ValueError(f"inert {name} names no input: a child that has the same ports is `same`")
        clean[name] = sorted(set(pins))
    return dict(sorted(clean.items()))


def _parameters_differ(gold: Source, gate: Source, module: str, params: Mapping[str, str], boxes: Path) -> str | None:
    """None when each inert box has the same parameter values on the two sides, else the complaint.

    The netlist holds the parameters only as they were used, so the reader of `hdl_vet.slang_adapter` is
    asked, for the instances that the child found as boxes. A doubt is an answer, not a pass.
    """
    from hdl_vet import slang_adapter  # ADR-0002 D1

    try:
        wanted = [(str(m), str(p)) for m, p in json.loads(boxes.read_text(encoding="utf-8"))]
    except (OSError, ValueError, TypeError):
        return "cannot read the list of the inert children"
    names = frozenset(m for m, _ in wanted)
    found = {}
    for label, side in (("gold", gold), ("gate", gate)):
        try:
            found[label] = slang_adapter.instance_parameters(
                side.files, side.incdirs, side.defines, module, params, names
            )
        except Exception as exc:  # ADR-0003 D1
            return f"cannot read the parameter values of the inert children in the {label}: {exc}"
    for child, path in wanted:
        before, after = found["gold"].get(path), found["gate"].get(path)
        if before is None or after is None:
            return f"the instance {path} of {child} was not found by the reader of the design"
        if before != after:
            return f"the instance {path} of {child} has other parameter values in the gate than in the gold"
    return None


def _clean_same(same: Iterable[str]) -> list[str]:
    if isinstance(same, str) or not isinstance(same, Iterable):
        raise TypeError("same must be a collection of module names")
    names = list(same)
    for name in names:
        if not isinstance(name, str) or not _IDENT.match(name):
            raise ValueError(f"not a module name: {name!r}")
    return sorted(set(names))


def _one_line(text: str) -> str:
    line = " ".join(text.split())
    return line if len(line) <= _MAX_DETAIL else line[: _MAX_DETAIL - 3] + "..."


def _read_answer(path: Path) -> tuple[str, str] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        status, detail = data["status"], data["detail"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if status not in ("proved", "refuted", "error") or not isinstance(detail, str):
        return None
    return status, detail


def _write_list(path: Path, side: Source, seen: Callable[[Path | str], str]) -> None:
    """A file list for read_slang's `-f`: quoted absolute paths with forward slashes (blanks survive)."""
    lines: list[str] = []
    for folder in side.incdirs:
        if any(c in str(folder) for c in ",*?["):  # read_slang splits at a comma and reads a pattern
            raise _Refused(f"the include folder {str(folder)!r} has a comma or a pattern character that Yosys reads")
        lines.append(f'-I "{seen(folder)}"')
    for name, value in side.defines.items():
        # ADR-0004 D1
        if not _MACRO_NAME.match(name):
            raise _Refused(f"the define {name!r} has a name that Yosys cannot take (a plain identifier is needed)")
        if value is None:
            lines.append(f'-D "{name}"')
            continue
        if any(c in value for c in "\\$\n\r"):
            raise _Refused(f"the define {name} has a value with a backslash, $ or line break, which Yosys cannot take")
        lines.append('-D "{}={}"'.format(name, value.replace('"', '\\"')))
    lines.extend(f'"{seen(file)}"' for file in side.files)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _posix(path: Path | str) -> str:
    text = Path(path).resolve().as_posix()
    # ADR-0004 D2
    if any(c in text for c in '"\\$\n\r'):
        raise _Refused(
            f"the path {text!r} has a character (a quote, backslash, $ or line break) that Yosys cannot take"
        )
    return text


class _Seen:
    """How the child sees a host path.

    On Windows the runtime mounts every drive under its own name, so a path is passed as it is.
    On POSIX it preopens the top-level folders of `/` under their own names, but then puts its own
    package folders and a fresh `/tmp` over them, so the host's `/tmp` (or a folder with the name
    of a package resource) would be invisible. The engine sets YOWASP_MOUNT instead: each top-level
    folder that a path needs is mounted at `/hostfs_<name>` (one path component: a deeper mountpoint is
    "Not supported" by the runtime), and every path given to Yosys is the host path with its first
    component renamed so. A whole top-level folder is mounted (not just the folder of
    a source) so that `include "../x.svh"` and include folders stay inside a mount.
    """

    def __init__(self) -> None:
        self.tops: set[str] = set()

    def __call__(self, path: Path | str) -> str:
        text = _posix(path)
        if os.name == "nt":
            return text
        parts = text.split("/")
        if len(parts) < 3 or not parts[1]:
            raise _Refused(f"the path {text!r} is not inside a top-level folder, which the Yosys sandbox needs")
        top = parts[1]
        if ":" in top or "=" in top or not os.access("/" + top, os.R_OK | os.X_OK) or not os.path.isdir("/" + top):
            raise _Refused(f"the path {text!r} is under a folder that the Yosys sandbox cannot be given")
        self.tops.add(top)
        return f"{_MOUNT}{top}" + text[len(top) + 1 :]


# --- the Yosys scripts (pure text, built from checked names) ---------------------------------------


# ADR-0004 D3
_MEMORY_PASSES = (
    "opt_mem_priority",
    "opt_mem_feedback",
    "memory_dff",
    "opt_clean",
    "memory_share",
    "opt_clean",
    "memory_collect",
)


def _read_lines(
    listing: str,
    module: str,
    params: Mapping[str, str],
    same: Sequence[str],
    hierarchy_json: str,
    ignore_assertions: bool,
) -> list[str]:
    """Read one side and make it plain logic: flops and gates, no memories.

    With `same`, those modules stay boxes and their pins become ports of the parent. The netlist
    before the flattening goes to `hierarchy_json`, to compare the boxes of the two sides. The netlist
    of the module with its boxes as cells (before `expose` makes ports of every wire) goes to `gold_w.json`
    or `gate_w.json`, for the walk of `_leads_outside`.
    """
    flags = " ".join(f"-G {name}={value}" for name, value in params.items())
    keep = " --keep-hierarchy" if same else ""
    keep += " --ignore-assertions" if ignore_assertions else ""
    lines = [f"read_slang -j 1{keep}{' ' + flags if flags else ''} -f {listing} --top {module}"]
    if same:
        # slang names the copy of a module for each instance `NAME$parent.instance`.
        patterns = " ".join(f"{name} {name}$*" for name in same)
        lines += [
            f"setattr -mod -set keep_hierarchy 1 {patterns}",
            f"write_json {hierarchy_json}",
            "flatten",
            f"write_json {listing.split('.')[0]}_w.json",
            f"expose -evert {module}",
            f"hierarchy -top {module}",
        ]
    lines.append("check")  # `_two_drivers` reads its warnings, before a clean-up can drop a driver
    # An unpacked array is a memory for the reader. Mapped to flops it is compared like any logic.
    # A memory that this cannot map stays a `$mem` cell, which the clock check refuses.
    lines += [*_MEMORY_PASSES, "memory_map", "opt_clean"]
    if not same:
        lines.append(f"write_json {listing.split('.')[0]}_w.json")
    return lines


def ports_script(module: str, params: Mapping[str, str], same: Sequence[str], ignore_assertions: bool = False) -> str:
    """Read both sides once: write the netlist of each as JSON (for the checks) and as RTLIL (for the proof)."""
    lines: list[str] = []
    for side in ("gold", "gate"):
        lines += _read_lines(f"{side}.f", module, params, same, f"{side}_h.json", ignore_assertions)
        lines += [f"write_json {side}.json", f"write_rtlil {side}.il", "design -reset"]
    return "\n".join(lines) + "\n"


# Cells that `sat` has no model for (`equiv_simple` and the first step use it): specify cells and `$display`.
_NO_LOGIC = "delete t:$specify2 t:$specify3 t:$specrule t:$print"


def prepare_script(
    module: str,
    free: Mapping[str, int],
    tie: Mapping[str, tuple[int, int]],
    drop: Sequence[str],
) -> str:
    """Set the two sides up for the proof (step 2 of the child), on the netlists that step 1 wrote.

    `free`: inputs that only the gate has, with their widths, given to the gold side too.
    `tie`: inputs that only the gate has, as name -> (width, value), made constants in the gate.
    `drop`: outputs that only the gate has.
    The two sides go to `prepared.il`. A cleaned-up copy of them goes to `check.json`, for the
    clock check, which looks at the netlist with the ties applied.
    """
    lines = ["read_rtlil gold.il", f"rename {module} gold", "design -stash gold"]
    lines += ["read_rtlil gate.il", f"rename {module} gate", "design -stash gate"]
    lines += ["design -copy-from gold -as gold gold", "design -copy-from gate -as gate gate"]
    for name, width in free.items():
        lines.append(f"add -input {name} {width} gold")
    for name, (width, value) in tie.items():
        bits = format(value, "b").zfill(width)
        lines += ["cd gate", f"delete -port w:{name}", f"connect -set {name} {width}'b{bits}", "cd .."]
    lines += [f"delete -port gate/{name}" for name in drop]
    lines += [
        _NO_LOGIC,
        "write_rtlil prepared.il",
        "write_json prepared.json",
        "opt_expr",
        "opt_clean",
        "write_json check.json",
    ]
    return "\n".join(lines) + "\n"


# A step is half a clock period or a pulse of a reset, so this looks back half as far in clock cycles.
_SEQ = 5


def proof_script() -> str:
    """The proof flow (step 4 of the child). `-undef`: an x of the gold is free, an x of the gate is a difference."""
    lines = [
        "read_rtlil prepared.il",
        "clk2fflogic",
        "equiv_make gold gate equiv",
        "hierarchy -top equiv",
        f"equiv_simple -undef -seq {_SEQ}",
        f"equiv_induct -undef -seq {_SEQ}",
        "equiv_status -assert",
    ]
    return "\n".join(lines) + "\n"


def first_script(plan: tuple[Sequence[str], Sequence[str], str, frozenset[int]] | None) -> str:
    """The first step (#139): first values from `equiv_first`, every input defined, one step, outputs compared.

    The specify cells and `$print` are already out (`_NO_LOGIC`, in the prepare step). Any other cell that
    `sat` has no model for is an "error" of the run. `plan` is None for the fallback (rule I17): every flop
    starts undefined and nothing else is said. Else the first `sat` has no goal and shows that the first
    state exists (rule I13), and the second is the proof.
    """
    if plan is None:
        sats = ["sat -verify -prove trigger 0 -seq 1 -set-init-undef -set-def-inputs -enable_undef miter"]
        before: Sequence[str] = []
        after: Sequence[str] = []
    else:
        before, after, options, _ = plan
        base = "-seq 1 -set-def-inputs -enable_undef " + options
        sats = [f"sat {base} miter", f"sat -verify -prove trigger 0 {base} miter"]
    lines = [
        "read_rtlil prepared.il",
        *before,
        "clk2fflogic",
        "miter -equiv -ignore_gold_x -flatten -make_outputs gold gate miter",
        "hierarchy -top miter",
        "opt_merge",
        *after,
        *sats,
    ]
    return "\n".join(lines) + "\n"


_FIRST_OK = "SAT proof finished - no model found: SUCCESS!"
_FIRST_FAIL = "SAT proof finished - model found: FAIL!"
_FIRST_NOT = "the first state could not be checked: "


def _first_state(gold: Mapping[str, Any] | None, gate: Mapping[str, Any] | None) -> tuple[str, str] | None:
    """None when the first step proves the outputs equal; else the "error" or "refuted" answer."""
    if gold is None or gate is None:
        return "error", _FIRST_NOT + "the netlists are not readable"
    plan = equiv_first.constraints(gold, gate, _keeps_state)
    code, log = _run_yosys(first_script(plan), "first")
    # shortcut: only the Yosys sentences decide; a log with both, or neither, is an error.
    if _FIRST_FAIL in log and _FIRST_OK not in log:
        return "refuted", "differs in the first state of a flop"
    if code == 0 and _FIRST_OK in log and _FIRST_FAIL not in log:
        if plan is None:
            return None  # a pair that falls back is not checked for a gold that cancels a flop (#164, rule I37)
        if equiv_first.GUARD_OK in log and "SAT solving finished - no model found" not in log:
            cancel = equiv_first.cancelling(gold, plan[3])
            if cancel is None:
                return None
            return "error", _FIRST_NOT + (
                f"logic of the gold could cancel an undefined flop of the gold ({cancel}), so the first "
                "state cannot be judged: give a waiver"
            )
        return "error", _FIRST_NOT + "no first state meets the shared values"
    return "error", _FIRST_NOT + _problem(log)


def undefined_script(module: str) -> str:
    """The gold against itself: its undriven nets as 0 on one side and as free, independent bits on the other."""
    lines = ["read_rtlil gold.il", f"rename {module} gold", "setundef -undriven -zero", "design -stash gold"]
    lines += ["read_rtlil gold.il", f"rename {module} gate", "setundef -undriven -anyseq", "design -stash gate"]
    lines += ["design -copy-from gold -as gold gold", "design -copy-from gate -as gate gate", "clk2fflogic"]
    lines += [
        "equiv_make gold gate equiv",
        "hierarchy -top equiv",
        f"equiv_simple -seq {_SEQ}",
        f"equiv_induct -seq {_SEQ}",
    ]
    lines += ["equiv_status"]
    return "\n".join(lines) + "\n"


# --- the child: runs Yosys, decides, writes result.json --------------------------------------------


_memory: int | None = None  # linear memory of the last Yosys run in this process


def _yosys_memory() -> int | None:
    """The size in bytes of the linear memory of the last Yosys run in this process, or None."""
    return _memory


def _run_wasm(argv: list[str]) -> int:
    """Run Yosys and note the size of its linear memory, which the runtime does not give out (#236)."""
    global _memory
    _memory = None
    yosys = importlib.import_module("yowasp_yosys")
    linker = importlib.import_module("wasmtime").Linker
    real = linker.instantiate
    seen: list[tuple[Any, Any]] = []

    def instantiate(self: Any, store: Any, module: Any) -> Any:
        instance = real(self, store, module)
        seen.append((instance, store))
        return instance

    linker.instantiate = instantiate
    try:
        return int(yosys.run_yosys(argv) or 0)
    finally:
        linker.instantiate = real
        # no size is an answer; the run's own result must stand
        with contextlib.suppress(Exception):
            instance, store = seen[-1]
            _memory = int(instance.exports(store)["memory"].data_len(store))


def _crash_detail(exc: BaseException, memory: int | None) -> str:
    """The detail of a run that stopped with an exception; `memory` is what `_yosys_memory` gave."""
    text = f"{type(exc).__name__}: {exc}"
    # 512 MiB: a real run failed 104 MiB short of the limit, the failed request being larger than what was left
    if memory is not None and memory >= (4 << 30) - (512 << 20):
        return (
            f"Yosys most likely ran out of memory: it stopped with {memory >> 20} MiB of the 4 GiB "
            f"that the Yosys runtime has. Yosys crashed: {text}"
        )
    return f"Yosys crashed: {text}"


def _run_yosys(script: str, name: str) -> tuple[int, str]:
    """Run one script in this process; return the exit code and the log text."""
    # With YOWASP_MOUNT the working folder is not the sandbox's current folder, so each file
    # name is given in full, as the child sees it.
    prefix = os.environ.get("HDL_VET_HOSTFS", "")
    prefix = prefix + "/" if prefix else ""
    script = _FILES.sub(lambda m: prefix + m.group(0), script) if prefix else script
    Path(f"{name}.ys").write_text(script, encoding="utf-8")
    code = _run_wasm(["-q", "-l", f"{prefix}{name}.log", f"{prefix}{name}.ys"])
    try:
        log = Path(f"{name}.log").read_text(encoding="utf-8", errors="replace")
    except OSError:
        log = ""
    return code, log


def _problem(log: str) -> str:
    """The first diagnostic of a failed run: the reader's own message with its place, else Yosys's ERROR line."""
    lines = log.splitlines()
    for line in lines:
        if ": ERROR: " in line or ": error: " in line:
            return line.strip()
    for line in lines:
        if line.startswith("ERROR: "):
            return line[len("ERROR: ") :].strip()
    return "Yosys failed without a message"


def _load(path: str, module: str) -> dict[str, Any] | None:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        loaded = data["modules"][module]
        loaded["ports"], loaded["cells"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return loaded  # type: ignore[no-any-return]


def _ports_of(loaded: Mapping[str, Any]) -> dict[str, tuple[str, int]]:
    return {str(n): (str(p["direction"]), len(p["bits"])) for n, p in loaded["ports"].items()}


_STATE_CELLS = frozenset({"$ff", "$sr", "$anyinit", "$initstate"})
_FLOP = re.compile(r"\$[a-z]*dff[a-z0-9]*\Z")


def _keeps_state(kind: str) -> bool:
    """True for a Yosys primitive that holds state; an instance of a black box (no `$`) does not."""
    if not kind.startswith("$"):
        return False
    return bool(_FLOP.match(kind)) or kind.startswith(("$mem", "$fsm", "$_")) or "latch" in kind or kind in _STATE_CELLS


def _clocks(loaded: Mapping[str, Any]) -> frozenset[str] | str:
    """The clocks of all flops of a module as `edge port[bit]` texts, or the reason they cannot be told.

    A clock is told only when it is a bit of an input port, reached through nothing but buffers.
    Anything else a flop could be clocked by (a gate, a constant, a register) is a derived clock.
    A latch, a memory or any other cell that holds state and is not a plain flop is refused, because
    the proof flow would not see its clock or its enable.
    """
    input_bits: dict[int, str] = {}
    for name, port in loaded["ports"].items():
        if port["direction"] == "input":
            for index, bit in enumerate(port["bits"]):
                if isinstance(bit, int):
                    input_bits[bit] = name if len(port["bits"]) == 1 else f"{name}[{index}]"
    source: dict[int, int] = {}  # a bit driven by a buffer -> the bit that feeds the buffer
    for cell in loaded["cells"].values():
        if cell["type"] in ("$buf", "$_BUF_"):
            for driven, feeding in zip(cell["connections"]["Y"], cell["connections"]["A"], strict=True):
                if isinstance(driven, int) and isinstance(feeding, int):
                    source[driven] = feeding
    found: set[str] = set()
    for cell_name, cell in loaded["cells"].items():
        kind = str(cell["type"])
        if not kind.startswith("$"):
            return f"the cell {cell_name} is an instance of {kind}, which is not looked into"
        if not _FLOP.match(kind):
            # `$_...` are gate-level cells, which the reader never makes.
            if _keeps_state(kind) or any("CLK" in str(port) for port in cell["connections"]):
                return f"the cell {cell_name} is a {kind}: only flops are supported"
            continue
        clock = cell["connections"].get("CLK")
        bit = clock[0] if clock and len(clock) == 1 else None
        for _ in range(len(source) + 1):
            if bit not in source:
                break
            bit = source[bit]
        if bit not in input_bits:
            return f"the flop {cell_name} is clocked by something other than an input port"
        polarity = str(cell["parameters"].get("CLK_POLARITY", ""))
        if not polarity or set(polarity) - {"0", "1"}:
            return f"the flop {cell_name} has no stated clock edge"
        edge = "posedge" if polarity.endswith("1") else "negedge"
        found.add(f"{edge} {input_bits[bit]}")
    return frozenset(found)


def _clock_verdict(gold: Mapping[str, Any], gate: Mapping[str, Any]) -> tuple[str, str] | None:
    """None when both sides have the same set of clocks (or one has no flop); else the answer.

    A set of several clocks, or of both edges of one clock, is judged. Different sets are "refuted" without a
    proof (#50). A clock that is not a bit of an input port, and a latch, are an "error".
    """
    sides = (_clocks(gold), _clocks(gate))
    for name, found in zip(("gold", "gate"), sides, strict=True):
        if isinstance(found, str):
            return "error", f"{name}: {found}"
    gold_clocks, gate_clocks = (s for s in sides if not isinstance(s, str))
    if gold_clocks and gate_clocks and gold_clocks != gate_clocks:
        if len(gold_clocks) == 1 and len(gate_clocks) == 1:
            was, now = next(iter(gold_clocks)), next(iter(gate_clocks))
            return "refuted", f"the clock differs: {was} in the gold, {now} in the gate"
        parts = [
            f"{c} only in the {n}"
            for n, mine, other in (("gold", gold_clocks, gate_clocks), ("gate", gate_clocks, gold_clocks))
            for c in sorted(mine - other)
        ]
        return "refuted", "the clocks differ: " + ", ".join(parts)
    return None


_ASYNC_PINS = ("ARST", "SET", "CLR", "ALOAD")


def _clock_walk(side: Mapping[str, Any]) -> tuple[list[tuple[int, set[int]]], set[int], Any]:
    """The flops of a side, the data bits of all of them, and a function that walks from a bit of an input port.

    Each flop is a pair: its clock bit and the set of its asynchronous pins' bits. The function takes an input
    bit and gives the bits that it reaches through buffers alone and the bits that it reaches through any
    combinational cell. A child that is not a Yosys primitive is not entered.
    """
    reads: dict[int, list[int]] = {}  # an input bit of a combinational cell -> its output bits
    buffered: dict[int, list[int]] = {}  # the same, for buffers only
    flops: list[tuple[int, set[int]]] = []
    data: set[int] = set()
    for cell in side["cells"].values():
        kind = str(cell["type"])
        if not kind.startswith("$"):
            continue
        pins = {pin: [b for b in bits if isinstance(b, int)] for pin, bits in cell["connections"].items()}
        if _FLOP.match(kind):
            asynchronous = {b for pin in _ASYNC_PINS for b in pins.get(pin, [])}
            flops.extend((clock, asynchronous) for clock in pins.get("CLK", []))
            data.update(b for pin, bits in pins.items() if pin not in ("CLK", "Q", *_ASYNC_PINS) for b in bits)
            continue
        directions = cell.get("port_directions", {})
        outs = [b for pin, bits in pins.items() if directions.get(pin) == "output" for b in bits]
        for pin, bits in pins.items():
            if directions.get(pin) != "output":
                for bit in bits:
                    reads.setdefault(bit, []).extend(outs)
                    if kind in ("$buf", "$_BUF_"):
                        buffered.setdefault(bit, []).extend(outs)

    def reach(start: int, graph: Mapping[int, list[int]]) -> set[int]:
        seen: set[int] = set()
        todo = [start]
        while todo:
            bit = todo.pop()
            if bit not in seen:
                seen.add(bit)
                todo += graph.get(bit, [])
        return seen

    def walk(bit: int) -> tuple[set[int], set[int]]:
        return reach(bit, buffered), reach(bit, reads)

    return flops, data, walk


def _clock_as_data(side: Mapping[str, Any]) -> str | None:
    """The name of an input that is the clock of a flop and also reaches a data pin of a flop (Z7), else None.

    The proof takes the data of a flop from the step before the edge, where the clock still has its old
    value, so a flop that reads its clock is not judged. The clock is an input that reaches a CLK pin through
    buffers alone (as in `_clocks`). Data pins are all pins of a flop but the clock, the output and the
    asynchronous ones. The walk goes forward through combinational cells and follows the netlist and not the
    logic. A child that is not a Yosys primitive is not entered.
    """
    flops, data, walk = _clock_walk(side)
    clocks = {clock for clock, _ in flops}
    for name, port in side["ports"].items():
        if port["direction"] != "input":
            continue
        for index, bit in enumerate(port["bits"]):
            if isinstance(bit, int):
                buffered, reads = walk(bit)
                if buffered & clocks and reads & data:
                    return name if len(port["bits"]) == 1 else f"{name}[{index}]"
    return None


def _clock_on_own_async(side: Mapping[str, Any]) -> str | None:
    """The name of an input that clocks a flop and reaches an asynchronous pin of that same flop (K8), else None.

    The model keeps a reset, set or load active in the step in which it ends. When the edge of the clock
    itself ends it, the flop never loads its data in the model, so a change of the data would be a wrong
    "proved". The walk is as in `_clock_as_data`, once per input bit and not once per flop. The clock of
    another flop on an asynchronous pin is not refused.
    """
    flops, _, walk = _clock_walk(side)
    for name, port in side["ports"].items():
        if port["direction"] != "input":
            continue
        for index, bit in enumerate(port["bits"]):
            if not isinstance(bit, int):
                continue
            buffered, reads = walk(bit)
            if any(clock in buffered and not reads.isdisjoint(asynchronous) for clock, asynchronous in flops):
                return name if len(port["bits"]) == 1 else f"{name}[{index}]"
    return None


_BITWISE = frozenset({"$and", "$or", "$xor", "$xnor", "$not", "$pos", "$buf", "$mux"})


def _loop_net(side: Mapping[str, Any]) -> str | None:
    """A net name of a combinational loop (Q1), "?" when the loop has no name, None when there is none.

    The graph runs over net bits. A cell that keeps state and a cell that is not a Yosys primitive add no
    edge. The cells in `_BITWISE` with equal widths on all pins go bit by bit (a mux: the select feeds
    every bit); any other cell makes every output bit from every input bit.
    """
    edges: dict[int, list[int]] = {}
    for cell in side["cells"].values():
        kind = str(cell["type"])
        if not kind.startswith("$"):
            continue
        directions = cell.get("port_directions", {})
        pins = cell["connections"]
        if _keeps_state(kind):
            # Q7: a flop with an asynchronous load is transparent while it loads.
            load, value, out = pins.get("ALOAD", pins.get("L")), pins.get("AD"), pins.get("Q")
            if load is not None and value is not None and out is not None and len(value) == len(out):
                for i, target in enumerate(out):
                    for source in [value[i], *load]:
                        if isinstance(source, int) and isinstance(target, int):
                            edges.setdefault(source, []).append(target)
            continue
        outs = [pin for pin in pins if directions.get(pin) == "output"]
        ins = [pin for pin in pins if directions.get(pin) != "output"]
        width = len(pins[outs[0]]) if outs else 0
        if kind == "$pmux" and len(outs) == 1 and _pmux_shape(pins, width):  # Q8
            for i in range(width):
                target = pins["Y"][i]
                sources = [pins["A"][i], *pins["B"][i::width], *pins["S"]]
                for source in sources:
                    if isinstance(source, int) and isinstance(target, int):
                        edges.setdefault(source, []).append(target)
        elif kind in _BITWISE and len(outs) == 1 and all(len(pins[p]) == width for p in ins if p != "S"):
            for i in range(width):
                for pin in ins:
                    source = pins[pin][0] if pin == "S" else pins[pin][i]
                    if isinstance(source, int) and isinstance(pins[outs[0]][i], int):
                        edges.setdefault(source, []).append(pins[outs[0]][i])
        else:
            targets = [b for pin in outs for b in pins[pin] if isinstance(b, int)]
            for pin in ins:
                for source in pins[pin]:
                    if isinstance(source, int):
                        edges.setdefault(source, []).extend(targets)
    state: dict[int, int] = {}  # 1 on the path, 2 finished
    for root in edges:
        if root in state:
            continue
        state[root] = 1
        path = [(root, iter(edges[root]))]
        while path:
            bit, following = path[-1]
            for nxt in following:
                if state.get(nxt) == 1:
                    cycle = [b for b, _ in path]
                    return _loop_name(side, cycle[cycle.index(nxt) :])
                if nxt not in state:
                    state[nxt] = 1
                    path.append((nxt, iter(edges.get(nxt, []))))
                    break
            else:
                state[bit] = 2
                path.pop()
    return None


def _pmux_shape(pins: Mapping[str, Any], width: int) -> bool:
    return (
        width > 0
        and all(p in pins for p in ("A", "B", "S", "Y"))
        and len(pins["A"]) == width
        and len(pins["B"]) == width * len(pins["S"])
    )


def _loop_name(side: Mapping[str, Any], bits: list[int]) -> str:
    """A name of a net on the cycle `bits`: a source name when one exists (Q9), else an internal one."""
    names = [n for n, info in side.get("netnames", {}).items() if set(bits) & set(info["bits"])]
    names.sort(key=lambda n: (n.startswith("$"), n))
    return names[0] if names else "?"


def _decide_ports(
    gold: Mapping[str, tuple[str, int]], gate: Mapping[str, tuple[str, int]], tie: Mapping[str, int]
) -> tuple[tuple[str, str] | None, dict[str, int], dict[str, tuple[int, int]], list[str]]:
    """Return (an early answer or None, free inputs, ties, dropped outputs) for the two port lists."""
    only_gate_inputs = {n: w for n, (d, w) in gate.items() if n not in gold and d == "input"}
    for name in tie:
        if name not in only_gate_inputs:
            return ("error", f"tie {name}: not an input port that only the gate has"), {}, {}, []
    for name, (direction, _) in list(gold.items()) + list(gate.items()):
        if direction not in ("input", "output"):
            return ("error", f"port {name} is {direction}: not supported"), {}, {}, []
    for name, (direction, width) in gold.items():
        if name not in gate:
            return ("refuted", f"port {name} of the gold module is missing in the gate"), {}, {}, []
        gate_dir, gate_width = gate[name]
        if gate_dir != direction:
            return ("refuted", f"port {name} is an {direction} in the gold and an {gate_dir} in the gate"), {}, {}, []
        if gate_width != width:
            return ("refuted", f"port {name} is {width} bits wide in the gold and {gate_width} in the gate"), {}, {}, []
    for name in [n for n in gate if n not in gold]:
        if not _PORT_NAME.match(name):
            return ("error", f"the extra port {name} of the gate has a name that cannot be handled"), {}, {}, []
    ties: dict[str, tuple[int, int]] = {}
    for name, value in tie.items():
        width = only_gate_inputs[name]
        if value >= 1 << width:
            return ("error", f"tie {name}: the value {value} does not fit in {width} bits"), {}, {}, []
        ties[name] = (width, value)
    free = {n: w for n, w in only_gate_inputs.items() if n not in tie}
    drop = [n for n, (d, _) in gate.items() if n not in gold and d == "output"]
    return None, free, ties, drop


_UNPROVEN = re.compile(r"^\s*Unproven \$equiv \S+: \\(\S+?)_gold(?: \[\d+\])? ", re.MULTILINE)
_COUNT = re.compile(r"^\s*Found (\d+) \$equiv cells in equiv:", re.MULTILINE)
_FAILED = re.compile(r"Found (\d+) unproven \$equiv cells in 'equiv_status")


def _verdict(code: int, log: str, gold_ports: Mapping[str, tuple[str, int]]) -> tuple[str, str]:
    """Turn the log of the proof run into (status, detail). Only a complete, explicit proof is "proved"."""
    failed = _FAILED.search(log)
    if code != 0 and failed:
        names: list[str] = []
        for name in _UNPROVEN.findall(log):
            if name not in names:
                names.append(name)
        names.sort(key=lambda n: (n not in gold_ports, n))
        if names:
            return "refuted", "not proven equal: " + ", ".join(names[:5])
        return "refuted", f"{failed.group(1)} signals were not proven equal"
    if code != 0:
        return "error", _problem(log)
    counted = _COUNT.findall(log)
    outputs = sum(width for direction, width in gold_ports.values() if direction == "output")
    if "Equivalence successfully proven!" not in log or not counted or int(counted[-1]) < max(outputs, 1):
        return "error", "Yosys finished without a proof and without a counter-example"
    return "proved", f"{counted[-1]} signals proven equal"


def _strip_src(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _strip_src(v) for k, v in value.items() if k != "src"}
    if isinstance(value, list):
        return [_strip_src(v) for v in value]
    return value


def _colours(
    cells: Sequence[Mapping[str, Any]], bodies: Sequence[str], named: Mapping[int, tuple[str, int]]
) -> dict[int, int]:
    """A colour for each bit that depends on the names and the neighbourhood of the bit, not on its number.

    A named bit has its name and index. The colour of any other bit is made again a few times from the
    cells that touch it (the type, the parameters and the colours of the other bits of the cell), so that
    thousands of cells of one kind with no names are told apart by what they connect. The colours are
    hashes of this process, so they are only comparable inside it (both sides are read in one process).
    """
    colour: dict[int, int] = {b: hash((n, i)) for b, (n, i) in named.items()}
    for _ in range(4):
        touching: dict[int, list[tuple[int, str, int]]] = {}
        for cell, body in zip(cells, bodies, strict=True):
            wires = cell.get("connections", {})
            signature = hash(
                (
                    body,
                    tuple(
                        (p, tuple(colour.get(b, 0) if isinstance(b, int) else b for b in bits))
                        for p, bits in sorted(wires.items())
                    ),
                )
            )
            for port, bits in wires.items():
                for index, value in enumerate(bits):
                    if isinstance(value, int) and value not in named:
                        touching.setdefault(value, []).append((signature, port, index))
        colour.update({b: hash(tuple(sorted(items))) for b, items in touching.items()})
    return colour


def _renumbered(module: Mapping[str, Any]) -> str:
    """One module as a string that does not depend on the integer ids that the reader gave to its bits.

    The bits are numbered again by a walk: the ports in name order, the public nets in name order, then
    the cells in the order of a key that holds no bit id (type, parameters, and for each connection the
    constants and the public names it touches). Two modules give the same string only when one numbering
    maps the one onto the other, so a changed connection, cell or name still shows.
    """
    ids: dict[int, int] = {}

    def bit(value: Any) -> Any:
        if not isinstance(value, int):
            return value
        return ids.setdefault(value, len(ids))

    ports = module.get("ports", {})
    nets = {n: v for n, v in module.get("netnames", {}).items() if not n.startswith("$")}
    named: dict[int, tuple[str, int]] = {}
    for name in sorted(ports):
        for index, value in enumerate(ports[name]["bits"]):
            if isinstance(value, int):
                named.setdefault(value, (name, index))
    for name in sorted(nets):
        for index, value in enumerate(nets[name]["bits"]):
            if isinstance(value, int):
                named.setdefault(value, (name, index))

    cells = list(module.get("cells", {}).values())
    bodies = [json.dumps(_strip_src({k: v for k, v in c.items() if k != "connections"}), sort_keys=True) for c in cells]
    colour = _colours(cells, bodies, named)

    def shape(value: Any) -> Any:
        return colour.get(value, 0) if isinstance(value, int) else value

    keyed = []
    for cell, body in zip(cells, bodies, strict=True):
        wires = {p: [shape(b) for b in bits] for p, bits in cell.get("connections", {}).items()}
        keyed.append((json.dumps([body, wires], sort_keys=True), cell))
    keyed.sort(key=lambda item: item[0])
    out_ports = {
        n: [_strip_src({k: v for k, v in ports[n].items() if k != "bits"}), [bit(b) for b in ports[n]["bits"]]]
        for n in sorted(ports)
    }
    out_nets = {
        n: [[bit(b) for b in nets[n]["bits"]], _strip_src(nets[n].get("attributes", {})), nets[n].get("signed", 0)]
        for n in sorted(nets)
    }
    out_cells = []
    for key, cell in keyed:
        wires = {p: [bit(b) for b in cell["connections"][p]] for p in sorted(cell.get("connections", {}))}
        out_cells.append([key, wires])
    memories = sorted(json.dumps(_strip_src(m), sort_keys=True) for m in module.get("memories", {}).values())
    return json.dumps([out_ports, out_nets, out_cells, memories], sort_keys=True)


def _plain(module: Mapping[str, Any]) -> str:
    """One module as a string that keeps the numbers of the bits: cheap, and equal for most identical children."""
    cells = sorted(json.dumps(_strip_src(c), sort_keys=True) for c in module.get("cells", {}).values())
    nets = {
        n: [v["bits"], _strip_src(v.get("attributes", {})), v.get("signed", 0)]
        for n, v in module.get("netnames", {}).items()
        if not n.startswith("$")
    }
    memories = sorted(json.dumps(_strip_src(m), sort_keys=True) for m in module.get("memories", {}).values())
    return json.dumps([_strip_src(module.get("ports")), cells, nets, memories], sort_keys=True)


def _below(modules: Mapping[str, Any], start: str) -> list[str]:
    """The names of a module and of every module below it that the netlist holds."""
    seen: list[str] = []
    todo = [start]
    while todo:
        name = todo.pop()
        if name in seen or name not in modules:
            continue
        seen.append(name)
        todo += [str(c["type"]) for c in modules[name].get("cells", {}).values()]
    return seen


def _same_below(gold: Mapping[str, Any], gate: Mapping[str, Any], start: str) -> bool:
    """True when a module and everything below it is the same on the two sides.

    Generated names of cells, the source places and (in the second look) the numbers of the bits are left
    out. Ports, public net names and the cells (type, parameters, connections) stay. A module that is not
    equal as it is gets the second look, which numbers its bits again.
    """
    names = _below(gold, start)
    if names != _below(gate, start) and sorted(names) != sorted(_below(gate, start)):
        return False
    for name in names:
        if _plain(gold[name]) != _plain(gate[name]) and _renumbered(gold[name]) != _renumbered(gate[name]):
            return False
    return True


def _boxes(modules: Mapping[str, Any], same: Sequence[str]) -> dict[tuple[str, str], str]:
    """(module, instance name) -> module of the instance, for every instance of a `same` module."""
    boxes: dict[tuple[str, str], str] = {}
    for name, module in modules.items():
        for cell_name, cell in module.get("cells", {}).items():
            kind = str(cell["type"])
            if any(kind == s or kind.startswith(s + "$") for s in same):
                boxes[(name, cell_name)] = kind
    return boxes


def _hierarchies() -> tuple[dict[str, Any], dict[str, Any]] | None:
    """The netlists before the flattening, of the gold and of the gate, or None when they cannot be read."""
    try:
        gold = json.loads(Path("gold_h.json").read_text(encoding="utf-8"))["modules"]
        gate = json.loads(Path("gate_h.json").read_text(encoding="utf-8"))["modules"]
    except (OSError, ValueError, KeyError):
        return None
    return gold, gate


def _boxes_differ(gold: Mapping[str, Any], gate: Mapping[str, Any], same: Sequence[str]) -> str | None:
    """None when each instance that is not looked into is the same on both sides, else the complaint."""
    before, after = _boxes(gold, same), _boxes(gate, same)
    for key in sorted(set(before) & set(after)):
        if before[key] != after[key]:
            return f"the instance {key[1]} is of {before[key]} in the gold and of {after[key]} in the gate"
    for kind in sorted(set(before.values()) & set(after.values())):
        if not _same_below(gold, gate, kind):
            names = sorted({key[1] for key, value in before.items() if value == kind})
            return f"the child {', '.join(names)} is named in same but is not the same on the two sides"
    return None


def _initial_value(side: Mapping[str, Any]) -> str | None:
    for net, info in side.get("netnames", {}).items():
        if "init" in info.get("attributes", {}):
            return str(net)
    return None


# A warning of `check`: its header, then one line for each driver, indented by four spaces.
_DRIVERS = re.compile(r"multiple conflicting drivers for ([^\n]*):\n((?:    [^\n]*\n)+)")
_WARNED = re.compile(r"multiple conflicting drivers for ([^\n]*)")
_TRIBUF = re.compile(r"    port \S+ of cell \S+ \(\$tribuf\)")


def _two_drivers(log: str) -> str | None:
    """A net that Yosys `check` found with two drivers; None when there is none.

    A net that a warning names and whose drivers cannot be read anywhere in the log is one (the summary of the
    log repeats a header without its drivers). The drivers of a tri-state net are no conflict: they are compared
    as they are.
    """
    blocks = _DRIVERS.findall(log)
    read = {head for head, _ in blocks}
    bad = [head for head, drivers in blocks if not all(map(_TRIBUF.fullmatch, drivers.splitlines()))]
    bad += [head for head in (w.removesuffix(":") for w in _WARNED.findall(log)) if head not in read]
    return bad[0].partition(".")[2].lstrip("\\").removesuffix(":") or bad[0] if bad else None


def _decide(spec: Mapping[str, Any]) -> tuple[str, str]:
    module: str = spec["module"]
    params: dict[str, str] = spec["params"]
    same: list[str] = spec["same"]
    inert: dict[str, list[str]] = spec.get("inert", {})
    script = ports_script(module, params, sorted({*same, *inert}), spec.get("ignore_assertions", False))
    code, log = _run_yosys(script, "ports")
    if code != 0:
        return "error", _problem(log)
    net = _two_drivers(log)
    if net is not None and (same or inert):
        # The free pin of a box would win over the other driver. With the children inside there is no free pin.
        Path("boxes.json").write_text("[]", encoding="utf-8")  # no box is left whose parameters must be compared
        return _decide({**spec, "same": [], "inert": {}})
    if net is not None:
        return "error", f"the net {net} has more than one driver: the check cannot judge it; give a waiver"
    gold_side = _load("gold.json", module)
    gate_side = _load("gate.json", module)
    if gold_side is None or gate_side is None:
        return "error", f"module {module} was not found"
    for label, side in (("gold", gold_side), ("gate", gate_side)):
        net = _initial_value(side)
        if net is not None:
            return "error", f"the {label} has an initial value on {net}: the proof does not model initial values"
    pins: list[tuple[str, str]] = []
    if same or inert:
        hierarchies = _hierarchies()
        if hierarchies is None:
            return "error", "cannot read the children named in same or inert"
        if same:
            complaint = _boxes_differ(*hierarchies, same)
            if complaint is not None:
                return "error", complaint
        if inert:
            try:
                pins, boxes = equiv_inert.interfaces(*hierarchies, module, same, inert)
            except equiv_inert.Refusal as refusal:
                if refusal.interface:
                    Path("interface.flag").write_text("", encoding="utf-8")
                return "error", str(refusal)
            Path("boxes.json").write_text(json.dumps(boxes), encoding="utf-8")
    gold_ports, gate_ports = _ports_of(gold_side), _ports_of(gate_side)
    early, free, ties, drop = _decide_ports(gold_ports, gate_ports, spec["tie"])
    if early is not None:
        return early
    problem = equiv_inert.pin_problem(gate_side, pins, ties)
    if problem is not None:
        return "error", problem
    code, log = _run_yosys(prepare_script(module, free, ties, drop), "prepare")
    if code != 0:
        return "error", _problem(log)
    # ADR-0004 D4
    gold_clean, gate_clean = _load("check.json", "gold"), _load("check.json", "gate")
    if gold_clean is None or gate_clean is None:
        return "error", "the netlist for the clock check is missing"
    clock_answer = _clock_verdict(gold_clean, gate_clean)
    if clock_answer is not None:
        return clock_answer
    for side in (gold_clean, gate_clean):
        read = _clock_as_data(side)
        if read is not None:
            return "error", f"the clock {read} is read as data by a flop: the check cannot judge it; give a waiver"
        own_reset = _clock_on_own_async(side)
        if own_reset is not None:
            return (
                "error",
                f"the clock {own_reset} reaches an asynchronous pin of a flop that it clocks: "
                "the check cannot judge it; give a waiver",
            )
    for label, side in (("gold", gold_clean), ("gate", gate_clean)):
        net = _loop_net(side)
        if net is not None:
            where = "" if net == "?" else f" through {net}"
            return "error", f"the {label} has a combinational loop{where}: the check cannot judge it; give a waiver"
    code, log = _run_yosys(proof_script(), "proof")
    status, detail = _verdict(code, log, gold_ports)
    # The first step reads prepared.il, which still has the flops that the clean-up of check.json drops.
    before_clean = (_load("prepared.json", "gold"), _load("prepared.json", "gate"))
    if status == "proved" and (
        None in before_clean
        or any(_keeps_state(str(c["type"])) for side in before_clean if side for c in side["cells"].values())
    ):
        first = _first_state(*before_clean)
        if first is not None:
            return first
    if status == "proved" and (_has_undefined(gold_side) or _undefined_sources(gold_side)):
        Path("report.wanted").write_text("", encoding="utf-8")  # the parent runs the report, with its own budget
    return status, detail


def _has_undefined(side: Mapping[str, Any]) -> bool:
    """True when the netlist has an x constant or a used bit that nothing drives."""
    driven: set[int] = set()
    used: set[int] = set()
    for port in side["ports"].values():
        bits = {b for b in port["bits"] if isinstance(b, int)}
        (driven if port["direction"] == "input" else used).update(bits)
        if port["direction"] != "input" and any(b in ("x", "z") for b in port["bits"]):
            return True
    for cell in side["cells"].values():
        directions = cell.get("port_directions", {})
        for name, bits in cell["connections"].items():
            if directions.get(name) == "input":
                if any(b in ("x", "z") for b in bits):
                    return True
                used.update(b for b in bits if isinstance(b, int))
            else:
                driven.update(b for b in bits if isinstance(b, int))
    return bool(used - driven)


def _undefined_names(module: str) -> list[str] | None:
    """The nets of the gold that depend on an undefined value, found by a proof of the gold against itself.

    None when the report could not be made.
    """
    code, log = _run_yosys(undefined_script(module), "undefined")
    return None if code != 0 else list(dict.fromkeys(_UNPROVEN.findall(log)))


def _wide_selects(side: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The shift cells that can address past their data input, by the widths alone.

    A select with a variable index (`v[i +: 1]`) is a `$shiftx` with data of w bits, an index of k bits and a
    result of r bits. It is in range when an unsigned index gives (2**k - 1) + r <= w. A signed index is not.
    Constant 0 bits on top of the index are no index bits (the reader puts one on an unsigned index to make it signed).
    """
    found = []
    for cell in side["cells"].values():
        if cell.get("type") not in ("$shiftx", "$shift"):
            continue
        params = cell.get("parameters", {})
        try:
            width, result = (int(str(params[name]), 2) for name in ("A_WIDTH", "Y_WIDTH"))
            index = list(cell["connections"]["B"])
        except (KeyError, ValueError):
            found.append(cell)  # not understood: it counts
            continue
        # The reader gives an unsigned index as a signed one with a constant 0 on top: that bit is no index bit.
        signed = str(params.get("B_SIGNED", "1")).strip("0") != ""
        while index and index[-1] in ("0", 0):
            index.pop()
            signed = False
        if signed or (1 << len(index)) - 1 + result > width:
            found.append(cell)
    return found


def _zero_divisors(side: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The division and modulo cells whose divisor can be zero, by the netlist alone.

    The divisor cannot be zero only when one of its bits is the constant 1 (a constant bit is the text "1").
    Every other divisor counts, and so does a cell that is not understood.
    """
    return [
        cell
        for cell in side["cells"].values()
        if cell.get("type") in ("$div", "$mod", "$divfloor", "$modfloor")
        and "1" not in cell.get("connections", {}).get("B", ())
    ]


def _undefined_sources(side: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The cells whose result is undefined for some input that the report cannot see: wide selects and zero divisors."""
    return _wide_selects(side) + _zero_divisors(side)


def _leads_outside(side: Mapping[str, Any], names: Iterable[str]) -> bool:
    """True when an undefined value of the gold can be seen from outside the module, or when that cannot be told.

    The start bits are the bits of the nets that the report names and the outputs of the selects of
    `_undefined_sources` (a select that can leave its range, a division or modulo whose divisor can be zero).
    The walk goes forward through every cell, flops and memories too (an input bit leads to all
    the output bits), any number of steps. It reaches the outside at a bit of an output or inout port, or at an
    input pin of a cell that is not a Yosys primitive (a child that stayed a black box, wherever it is
    in the hierarchy). A constant `x` or `z` bit on such a port or pin counts at once (`n / 4'd0` is folded to it).
    A named net that is not in the netlist counts as seen. The walk follows the netlist and not
    the logic: a value that other logic masks still counts.
    """
    netnames = side.get("netnames", {})
    todo: list[int] = []
    for name in names:
        info = netnames.get(name)
        if info is None:
            return True
        todo += [b for b in info["bits"] if isinstance(b, int)]
    reads: dict[int, list[int]] = {}  # input bit -> the output bits of its cell
    box_pins: set[int] = set()
    for cell in side["cells"].values():
        directions = cell.get("port_directions", {})
        ins: list[int] = []
        outs: list[int] = []
        for pin, bits in cell["connections"].items():
            ints = [b for b in bits if isinstance(b, int)]
            direction = directions.get(pin, "inout")
            if direction != "output":
                ins += ints
            if direction != "input":
                outs += ints
        if not str(cell.get("type", "")).startswith("$"):
            box_pins.update(ins)
            for pin, bits in cell["connections"].items():
                if directions.get(pin, "inout") != "output" and any(b in ("x", "z") for b in bits):
                    return True  # a constant undefined bit on a box pin
        for bit in ins:
            reads.setdefault(bit, []).extend(outs)
    for cell in _undefined_sources(side):
        todo += [b for pin, bits in cell["connections"].items() if pin == "Y" for b in bits if isinstance(b, int)]
    if any(b in ("x", "z") for port in side["ports"].values() if port["direction"] != "input" for b in port["bits"]):
        return True  # a constant undefined bit on an output port
    visible = {
        b for port in side["ports"].values() if port["direction"] != "input" for b in port["bits"] if isinstance(b, int)
    }
    seen: set[int] = set()
    while todo:
        bit = todo.pop()
        if bit in seen:
            continue
        seen.add(bit)
        if bit in visible or bit in box_pins:
            return True
        todo += reads.get(bit, [])
    return False


def _report_child(spec_path: str) -> int:
    spec = json.loads(Path(spec_path).read_text(encoding="utf-8"))
    gold_side = _load("gold.json", spec["module"])
    walk_side = _load("gold_w.json", spec["module"])
    if gold_side is None or walk_side is None:
        return 1
    outputs = [name for name, (direction, _) in _ports_of(gold_side).items() if direction == "output"]
    found = _undefined_names(spec["module"])
    # Not examined: name every output, which is the safe side. Else the outputs among the named nets.
    names = outputs if found is None else [n for n in found if n in outputs]
    seen = found is None or _leads_outside(walk_side, found)
    Path("report.json").write_text(json.dumps({"names": names, "seen": seen}), encoding="utf-8")
    return 0


def _child(spec_path: str) -> int:
    try:
        spec = json.loads(Path(spec_path).read_text(encoding="utf-8"))
        if "pin" in spec:
            from hdl_vet import equiv_pin  # not at the top: it imports this module

            status, detail = equiv_pin.decide(spec)
        else:
            status, detail = _decide(spec)
    except BaseException as exc:  # ADR-0003 D2
        status, detail = "error", _crash_detail(exc, _yosys_memory())
    Path("result.json").write_text(json.dumps({"status": status, "detail": detail}), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(_report_child(sys.argv[1]) if sys.argv[2:] == ["report"] else _child(sys.argv[1]))
