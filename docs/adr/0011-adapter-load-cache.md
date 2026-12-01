# ADR-0011: The load cache of the adapter

## Status

Recorded on 2026-12-01 from comments in the code.

## Context

A load of a design asks the file system for the same headers many times. The adapter keeps a `LoadCache` to reuse the answers. A shared cache is safe only while its state stays valid.

## Decisions

### D1: A session shares one cache

A session keeps one `LoadCache` for all its loads. It reuses the file-system answers, for example which file an include resolves to. This is safe because the session re-loads from its own bytes and not from the disk. The answers cannot change between its loads.

Where: `src/hdl_vet/session.py`

### D2: A load without a cache uses a private cache

A load without a cache uses a private `LoadCache(reuse=False)`. Even one load asks for the same header many times, and a private cache covers that. Nothing of the cache outlives the load.

Where: `src/hdl_vet/slang_adapter/api.py`

### D3: Drop the shared state after a failed load only when needed

After a failed load the shared state is dropped only when it is dirty or the error is not an `AdapterError`. Entries are stored only once whole. A refusal before any registration, for example bad UTF-8 or a top that is not found, leaves the state valid. Any other failure may have left a half-registered header or version behind.

Where: `src/hdl_vet/slang_adapter/api.py`

### D4: An unpredicted include makes the state unsafe

Sometimes slang binds an include that the scan did not predict, for example a name built by a macro. Then it may have found a header that an earlier load registered. The history of the state matters from then on, so the shared state is marked unsafe and is not kept. This holds only for a cache that reuses its state (`reuse` true). A load that reused the state raises `_Unsafe` and is done again on a fresh state.

Where: `src/hdl_vet/slang_adapter/loading.py`
