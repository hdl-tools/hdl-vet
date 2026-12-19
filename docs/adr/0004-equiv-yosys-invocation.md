# ADR-0004: How the equivalence check calls Yosys

## Status

Recorded on 2026-12-01 from comments in the code.

## Context

The equivalence check writes a file list for the reader `read_slang -f`. The list holds defines and paths inside double quotes. The script of the read step names the memory passes, and the child `_decide` fixes the order of the checks. These decisions keep the text that Yosys reads equal to the text that hdl-vet means.

## Decisions

### D1: Write a define only when it is safe inside double quotes

Defines are written into the file of the reader only when their text is safe inside double quotes. Inside the quotes only four things are special: the quote itself, the backslash, `$` and the line break. The `$` starts an environment variable, which Yosys drops when it is unknown. The quote is escaped. A value with a backslash, a dollar sign or a line break cannot be passed on, so the define is refused. Yosys would change or drop the value.

Where: `src/hdl_vet/equiv.py`

### D2: Refuse a path with a special character

A path with a quote, a backslash, a dollar sign or a line break is refused. It is never escaped. Inside the quotes of the reader file, `$` starts an environment variable that is dropped when it is unknown. A backslash or a quote ends or escapes the text. Yosys would change the meaning of the path, and none of these characters is passed on.

Where: `src/hdl_vet/equiv.py`

### D3: The memory passes of the read step

The memory passes of the read step are those of `memory -nomap` in Yosys 0.71. Three passes are left out: `opt_mem`, `memory_bmux2rom` and `opt_mem_widen`. The pass `opt_mem` is left out because it turns a memory bit that is only written with a constant into that constant (issue #159). The other two are not needed and were left out in doubt.

Where: `src/hdl_vet/equiv.py`

### D4: Check the clocks before the proof

The clock check runs before the proof. A module that cannot be judged then costs no proof. The clocks are read on the netlist after the ties and a clean-up, because a clock mux with a tied select reads as its input. Since #50 a set of several clocks, or of both edges of one clock, is judged. Two different sets are "refuted" there without a proof. A derived clock or a latch is still an "error" there.

Where: `src/hdl_vet/equiv.py`
