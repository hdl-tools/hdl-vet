# ADR-0014: The interface probe of the adapter

## Status

Recorded on 2026-12-01 from comments in the code.

## Context

The function `interface_ports` must read the ports of a module. A module with a parameter that has no default cannot be a top. So the adapter elaborates the module under a probe top in a second compilation of the same syntax trees.

## Decisions

### D1: A wrapper gives each parameter a legal value

A wrapper instantiates the module with a legal value for each non-local parameter that has no default. The value is `1`, or `logic` for a type parameter. The kind of a port does not depend on the value. A value that fails a check of the body only adds a diagnostic of the probe, which nobody reads.

Where: `src/hdl_vet/slang_adapter/model.py`

### D2: The probe uses its own option bag

The probe compilation uses an option bag of its own. It does not touch the shared bag. Restoring the parameter overrides of the shared bag crashes pyslang.

Where: `src/hdl_vet/slang_adapter/model.py`
