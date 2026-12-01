# ADR-0015: The cost of the search for lost drivers

## Status

Recorded on 2026-12-01 from comments in the code.

## Context

The session looks for drivers that an edit lost. The cost of this search grows with the number of signals and instances of the design (issue #58).

## Decisions

### D1: One pass for each design

The lost drivers are found in one pass for each design. The code does not ask `drivers_in` for each signal, because that re-walks every instance each time (issue #58).

Where: `src/hdl_vet/session.py`
