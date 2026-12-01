# ADR-0008: Post-condition checks

## Status

Recorded on 2026-12-01 from comments in the code.

## Context

An operation registers a post-condition check that runs after the edit. The text of the design can change between the operation and the check, and the proof judges what the design does.

## Decisions

### D1: The check of override_net looks only for the mux

The post-check of `override_net` looks for an assignment of the net whose right side uses the enable and the keep name. It does not look for the exact text of the mux. The text may have been edited by hand since, and the proof judges what the text does.

Where: `src/hdl_vet/ops/checks.py`
