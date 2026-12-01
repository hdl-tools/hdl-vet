# ADR-0003: A doubt is never a pass

## Status

Recorded on 2026-12-01 from comments in the code.

## Context

A wrong "ok" or a wrong "proved" is the worst result of hdl-vet. The places below decide what happens when a reader, a child process or an analysis fails or cannot answer. In each place the failure becomes an error answer, a cost in time or a refusal. It never becomes a pass.

## Decisions

### D1: A refusal of the design reader is an answer

Any exception from the design reader is caught and returned as an error text. A refusal of the reader is an answer of the check. It is never a crash.

Where: `src/hdl_vet/equiv.py`

### D2: A crash of the child is an answer

A crash or trap of Yosys or of the code in the child is caught and written to result.json as an error answer. It is never raised out of the child.

Where: `src/hdl_vet/equiv.py`

### D3: A failed moved-modules analysis counts every module as moved

When `_moved_modules` raises an exception, every module of the design counts as moved. A doubt costs time. It never costs a wrong proof.

Where: `src/hdl_vet/prove.py`

### D4: A failed unchanged-children analysis declares no child the same

When the analysis of unchanged children fails, no child is declared the same. The engine looks into the child. A doubt costs time. It never costs a wrong proof.

Where: `src/hdl_vet/prove.py`

### D5: An unknown interface port answer is an error

When the probe cannot find the instance, `interface_ports` raises an `AdapterError`. It does not answer with an empty set. An answer that is not known must not read as "no interface port".

Where: `src/hdl_vet/slang_adapter/model.py`
