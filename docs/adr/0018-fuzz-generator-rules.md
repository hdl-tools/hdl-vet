# ADR-0018: Rules of the fuzz generator

## Status

Recorded on 2026-12-01 from comments in the code.

## Context

The fuzz generator in the test support code builds sequences of operations. The script of a sequence is the calls that the first run applied. When the first run signs off ok, the script must run again on the written tree with no refusal, and every record must be skipped or cancelled (N5).

## Decisions

### D1: Drive a net once in a sequence

The generator records each net that an `add_assign` of the sequence drove, and does not give that net a second `add_assign` in the sequence, also after a `remove_assign`. A script that drives a net with a second expression after a removal is refused on its second run, because the net is already driven. That refusal is no fault. A `connect` of an output pin is not covered by this record.

Where: `tests/support/fuzz.py`
