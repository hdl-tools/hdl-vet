# ADR-0012: Header registration in the adapter

## Status

Recorded on 2026-12-01 from comments in the code.

## Context

The adapter registers each header that a design includes, so that slang finds it. Slang can ask for a header under a spelling that differs from the real path. On Windows `resolve()` canonicalises case. A re-load must answer from the cache without a system call.

## Decisions

### D1: Two maps for two questions

Header registration keeps two maps. The map `real` maps a path that slang reports back to the file it stands for. Its key is folded, because slang can report another case of the path on Windows. The map `given` records the buffers that slang already holds. Its member is the path exactly as spelled, because `assignText` is case-sensitive. Two spellings of one header are two buffers, and each include needs its own.

Where: `src/hdl_vet/slang_adapter/loading.py`

### D2: The asked-for place is a key only for the real header

The function `normpath` collapses `..` as text, where `resolve()` follows symlinks. So the asked-for place is a key only when it really is this header. This is decided in `_resolve`, because a re-load must answer from the cache without a system call.

Where: `src/hdl_vet/slang_adapter/loading.py`

### D3: Register the key next to the includer only when it is real

Slang looks first next to the includer. The key there is registered only when the file really resolves there. A header found through an include directory must not appear next to its includer. Otherwise its own relative includes would resolve from the wrong directory.

Where: `src/hdl_vet/slang_adapter/loading.py`

### D4: Register the spelling that the include asked for

Slang also looks for the spelling that the include asked for, so that spelling is a key too. On Windows `resolve()` canonicalises case, so the real path can differ from it. A header asked for in another case would not be found at all. The function `_resolve` has already checked that the place is this header.

Where: `src/hdl_vet/slang_adapter/loading.py`
