"""An output net of a compared module that something outside the instance drives too (#233).

The comparison is of one module with its own inputs and outputs. An output port of a net type is one net with the
net that the instance connects to it. A driver of that net outside the instance (the parent, a sibling, a select of
it) changes the value that the module reads back, and the comparison does not see it: an edit was "proved" while the
real value changed. Such a module is never proved.

OD1 A compared module with an output port of a net type whose outside net has a driver that is not the instance
    gives "error". The detail starts with `m: ` and names the port and the instance.
OD2 A driver in a sibling instance counts as outside.
OD3 A driver of the outside net in the input design only (the edit removes it) counts too.
OD4 One instance with such a driver is enough, also when another instance of the module has none.
OD5 The port connected to a select of a net (`.b(w[0])`) that the parent drives counts.
OD6 Not refused: an output port of a net type with no driver outside the instance (a harmless edit is "proved", a
    changed one "refuted"), and an output port of a variable type, which the module reads as its own value.
"""

from __future__ import annotations

import pytest

from output_drivers import CHANGED, OLD, SAME, TOP, M, records, refused
from override_design import needs_yosys


@needs_yosys
@pytest.mark.parametrize("new", [CHANGED, SAME])
def test_an_output_net_driven_by_the_parent_is_never_proved(tmp_path, new):
    """OD1: the real `c` is `v & y & en` before and `v & en` after the changed edit."""
    refused(tmp_path, {"m": M, "top": TOP}, ("m", OLD, new))


@needs_yosys
def test_a_sibling_driver_is_outside(tmp_path):
    """OD2."""
    root = TOP.replace("  assign (strong0, weak1) bo = y;\n", "  s s0 (.y(y), .o(bo));\n")
    sib = "module s (input logic y, output wire o);\n  assign (strong0, weak1) o = y;\nendmodule\n"
    refused(tmp_path, {"m": M, "s": sib, "top": root}, ("m", OLD, CHANGED))


@needs_yosys
def test_a_driver_in_the_input_design_only_counts(tmp_path):
    """OD3: the edit of `top` removes the driver; the input design had it."""
    refused(
        tmp_path,
        {"m": M, "top": TOP},
        ("m", OLD, CHANGED),
        ("top", b"  assign (strong0, weak1) bo = y;\n", b""),
    )


@needs_yosys
def test_one_instance_with_a_driver_is_enough(tmp_path):
    """OD4: `u1` has no outside driver, `u0` has one."""
    root = TOP.replace("output wire bo);\n", "output wire bo, output logic c1, output wire b1);\n").replace(
        "endmodule", "  m u1 (.v(v), .en(en), .b(b1), .c(c1));\nendmodule"
    )
    refused(tmp_path, {"m": M, "top": root}, ("m", OLD, CHANGED))


@needs_yosys
def test_a_select_of_a_driven_net_counts(tmp_path):
    """OD5."""
    root = (
        "module top (input logic v, input logic en, input logic y, output logic c, output wire [1:0] w);\n"
        "  assign (strong0, weak1) w[0] = y;\n  assign w[1] = v;\n"
        "  m u0 (.v(v), .en(en), .b(w[0]), .c(c));\nendmodule\n"
    )
    refused(tmp_path, {"m": M, "top": root}, ("m", OLD, CHANGED))


@needs_yosys
@pytest.mark.parametrize(("new", "status"), [(SAME, "proved"), (b"assign c = ~b & en;", "refuted")])
def test_no_outside_driver_is_compared(tmp_path, new, status):
    """OD6: no driver of `bo` but the instance."""
    root = TOP.replace("  assign (strong0, weak1) bo = y;\n", "")
    got, result = records(tmp_path, {"m": M, "top": root}, ("m", OLD, new))
    assert [r.status for r in got] == [status], result.report()


@needs_yosys
def test_an_output_variable_is_compared(tmp_path):
    """OD6: `b` is a variable; the module reads its own value, whatever else drives `bo`."""
    leaf = M.replace("output wire b", "output logic b").replace("assign (strong0, weak1) b", "assign b")
    got, result = records(tmp_path, {"m": leaf, "top": TOP}, ("m", OLD, CHANGED))
    assert [r.status for r in got] == ["proved"], result.report()
