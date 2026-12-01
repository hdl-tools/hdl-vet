# ADR-0010: Path spelling and case

## Status

Recorded on 2026-12-01 from comments in the code.

## Context

The module `paths` matches names without regard to case and decides whether one path lies inside another. File systems differ in case and in how `resolve()` shows a path. The callers of `within()` are guards against replacing or deleting the files of the user.

## Decisions

### D1: The case-insensitive match picks from sorted names

The case-insensitive match picks from `sorted()` names. If a case-sensitive directory holds several matches, one of them wins in the same way every run. So a design does not load differently from one run to the next.

Where: `src/hdl_vet/paths.py`

### D2: within() asks the file system when resolve() is not enough

When the resolved paths do not show `path` inside `parent`, `within()` asks the file system. It uses `same_file` for the path and for each of its ancestors. A spelling that `resolve()` cannot canonicalise still has to be placed, because the callers are guards against replacing or deleting the files of the user. The ancestors that exist are enough. A parent cannot hold a path without holding the nearest existing ancestor of that path.

Where: `src/hdl_vet/paths.py`
