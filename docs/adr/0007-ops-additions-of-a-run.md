# ADR-0007: Wires that a run adds

## Status

Recorded on 2026-12-01 from comments in the code.

## Context

An operation group can add and remove wires before the design is loaded again. Inside a group a removal is queued but not loaded. The text and the loaded design can therefore disagree about a wire during the run (issues #57 and #170).

## Decisions

### D1: Skip decisions of add_wire read the registered check

Inside a group a `remove_wire` of this name is queued but not loaded, so `info` still shows the declaration. A skip based on `info` signed off on a design without the wire and left the name undeclared for the next operation. The registered check of the removal gives the answer without a re-load. A re-load would place the new declaration above the one that an earlier call of this run added, and not below it (#57).

Where: `src/hdl_vet/ops/module.py`

### D2: A new declaration goes behind the last added wire

The operation `add_wire` puts a new declaration behind the last wire that an earlier call of this run added and a load put into the text. So the text keeps the order of the calls (#170). The wires come from the registered checks. These are in the order of the calls and are saved with the session. They name only wires that are still added, because a removal replaces the check of its wire.

Where: `src/hdl_vet/ops/module.py`
