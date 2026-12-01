# ADR-0013: Diagnostics of the adapter

## Status

Recorded on 2026-12-01 from comments in the code.

## Context

The adapter reads the diagnostics of slang to judge an edit. Some warnings are off by default in slang. The adapter also keys the names of disabled identifiers.

## Decisions

### D1: Five extra warnings are on

Besides the default warnings of slang, the adapter turns on five warnings that slang leaves off but that a port-level edit can trigger. An undeclared name in a port connection becomes an implicit net, and a wrong width is only truncated or extended. The five are `ImplicitNet`, `PortWidthTruncate`, `PortWidthExpand`, `WidthTruncate` and `EmptyInputPortConn`. The adapter deliberately does not turn on `-Wextra` or `-Wconversion`.

Where: `src/hdl_vet/slang_adapter/loading.py`

### D2: Key disabled identifiers by valueText

The names of disabled identifiers are keyed by `valueText` and not by `rawText`. IEEE 1800 says that an escaped identifier made of simple-identifier characters is that simple identifier. So `\hidden ` must key as `hidden`.

Where: `src/hdl_vet/slang_adapter/model.py`
