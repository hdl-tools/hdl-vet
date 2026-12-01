# ADR-0001: The command line and the project file defaults

## Status

Recorded on 2026-12-01 from comments in the code.

## Context

The command line can take a file list. The project file can also hold a file list and a base. This record states which base goes with which file list.

## Decisions

### D1: A file list brings its own base

A file list given on the command line brings its own base. The base of the project is used only with the file list of the project. The base belongs to the file list it was written for.

Where: `src/hdl_vet/cli.py`
