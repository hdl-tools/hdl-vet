# ADR-0016: The build of the test corpus

## Status

Recorded on 2026-12-01 from comments in the code.

## Context

The corpus tests build the corpus from hdl-bag and keep it in a cache. The cache of each design is keyed on the version of the bag and on the sha256 of its specification. Without an hdl-bag checkout the specification is the sample workbook that `bag template --sample` writes. The build asks for the bag version and writes the workbook.

## Decisions

### D1: Read the bag version once for each test run

The bag version is read once for each test run with `lru_cache`. It is not read once for each design. Each call starts a subprocess and costs about 0.65 s. This added over a minute to every run across the corpus files.

Where: `tests/support/corpus.py`

### D2: Write the sample workbook once for each bag version

The sample workbook is written once for each bag version and is stamped. Each write of the template gives a different sha256, and that would otherwise invalidate the corpus cache.

Where: `tests/support/corpus.py`
