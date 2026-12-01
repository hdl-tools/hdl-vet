# ADR-0009: One override for each net

## Status

Recorded on 2026-12-01 from comments in the code.

## Context

The operation `override_net` adds a mux to a net. The code must tell a second override of the same net from a mux that the input design already holds. It must also keep every refusal ahead of any change of state.

## Decisions

### D1: A net gets one override in a run

A net gets one override in a run. A check that this run registered decides first. The same call is skipped and another call is refused. A mux already in the input design counts as an earlier override only when it looks like the output of an earlier run. Its select is an input port that the input design has, and its other branch is `<net>_pre` or the keep name.

Where: `src/hdl_vet/ops/override.py`

### D2: Every refusal comes before the commit

The function `_retarget` only decides before the commit, and it may refuse. The checks are moved after the commit. So every refusal comes before any state is changed.

Where: `src/hdl_vet/ops/override.py`

### D3: _retarget refuses a key that another check holds

The function `_retarget` rewrites the key of an `add_assign` check without `_set_check`. So it must refuse a keep name whose key another post-condition already holds. An assignment and its removal share one key. A keep name that an earlier operation of this run touched would give two checks under one key. The method `save` accepts that, and `restore` refuses the archive as damaged.

Where: `src/hdl_vet/ops/override.py`
