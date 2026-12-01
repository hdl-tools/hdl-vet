# ADR-0005: What the sign-off accepts

## Status

Recorded on 2026-12-01 from comments in the code.

## Context

The sign-off compares the edited design with the input design. Two cases need a firm rule. In the first case a proof holds only because the gold design leaves a value undefined. In the second case the warnings of the edited design differ from the baseline.

## Decisions

### D1: A proof by undefined freedom is an error when the value is seen outside

The gold design can leave a value undefined, so the gate may choose it. Then the two designs are equal only by that freedom. This is no proof when the value can be seen from outside the module, at a port or at a pin of a child kept as a box. In that case the proof is turned into an error. The engine decides this from the netlist of the gold design (`equiv._leads_outside`) and not from names.

Where: `src/hdl_vet/prove.py`

### D2: Inside edited text a warning must match exactly

The rule is conservative by design. Inside edited text a warning of the edited design must match a baseline warning exactly. A renamed net that bears a warning is reported as new. A vanished warning must never pay for a new one. The reason is that "one implicit net went, another came" is also what a typo looks like.

Where: `tests/core/test_session.py`
