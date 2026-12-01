# ADR-0002: The slang adapter is imported late

## Status

Recorded on 2026-12-01 from comments in the code.

## Context

The module `equiv` uses the slang adapter in a few functions. The adapter loads pyslang, and pyslang is large.

## Decisions

### D1: Import the adapter inside the functions

The slang adapter is imported inside `_unknown_parameters` and `_parameters_differ`. It is not imported at the top of `equiv`. The adapter loads pyslang, which is large.

Where: `src/hdl_vet/equiv.py`
