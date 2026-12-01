# ADR-0017: The smoke check of the wheel

## Status

Recorded on 2026-12-01 from comments in the code.

## Context

The `package` job of CI installs the wheel alone in an environment. It then runs the smoke check with the Python of that environment, and the check imports the package. The check must show that the package comes from the wheel and not from the source tree.

## Decisions

### D1: Compare the package with src/hdl_vet

The smoke check compares the imported package with `src/hdl_vet` and not with the checkout. The environment may live inside the checkout, because CI creates it there. This first test fails only when the package comes from `src`, as it would with an editable install.

Where: `tests/smoke_wheel.py`
