"""Findings of the review of #233 (see `test_output_drivers.py`), each a rule.

OR1 A net that gives a value with no driver statement counts as driven outside: `supply0` and `supply1` (a
    supply strength beats the module's driver), and `tri0`, `tri1` and `trireg` (a pull or a held charge). This
    holds for the outer net, for a net it is linked to through ports (two levels up), and for a port of the parent
    declared so. slang lists no driver for such a net, and every edit that read the net back was "proved".
OR2 A `force` of a linked net (in any procedure, also with a `release`) counts as driven outside: it overrides
    every driver of the net in simulation. slang lists no driver for it, and the edit was "proved".
OR3 A supply net in the input design only (the edit makes it a `wire`) counts too.

Stated limit (conservative, never a wrong "proved"): a driver of another bit of the same net, or of another element
of an array of instances, counts as outside. The record is "error" although the bit of the port has no other driver.
"""

from __future__ import annotations

import pytest

from output_drivers import CHANGED, OLD, M, refused
from override_design import needs_yosys

HEAD = "module top (input logic v, input logic en, input logic y, output logic c);\n"
INST = "  m u0 (.v(v), .en(en), .b(bo), .c(c));\nendmodule\n"


@needs_yosys
@pytest.mark.parametrize("kind", ["supply1", "supply0", "tri0", "tri1", "trireg"])
def test_a_net_that_drives_itself_is_outside(tmp_path, kind):
    """OR1: the real `b` is the value of the net type, whatever `v` is."""
    root = HEAD + f"  {kind} bo;\n" + INST
    refused(tmp_path, {"m": M, "top": root}, ("m", OLD, CHANGED))


@needs_yosys
def test_a_supply_port_of_the_parent_is_outside(tmp_path):
    """OR1."""
    root = "module top (input logic v, input logic en, output logic c, output supply0 bo);\n" + INST
    refused(tmp_path, {"m": M, "top": root}, ("m", OLD, CHANGED))


@needs_yosys
def test_a_supply_net_two_levels_up_is_outside(tmp_path):
    """OR1: `mid` passes the net up through its output."""
    mid = (
        "module mid (input logic v, input logic en, output logic c, output wire o);\n"
        "  m u0 (.v(v), .en(en), .b(o), .c(c));\nendmodule\n"
    )
    root = HEAD + "  supply1 bo;\n  mid u (.v(v), .en(en), .c(c), .o(bo));\nendmodule\n"
    refused(tmp_path, {"m": M, "mid": mid, "top": root}, ("m", OLD, CHANGED), instance="top.u.u0")


@needs_yosys
@pytest.mark.parametrize(
    "proc",
    ["  initial force bo = y;\n", "  always @(y) if (y) force bo = 1'b0; else release bo;\n"],
)
def test_a_force_of_the_net_is_outside(tmp_path, proc):
    """OR2: the force overrides `u0`; the real `b` is what is forced."""
    root = HEAD + "  wire bo;\n" + proc + INST
    refused(tmp_path, {"m": M, "top": root}, ("m", OLD, CHANGED))


@needs_yosys
def test_a_supply_net_in_the_input_design_only_counts(tmp_path):
    """OR3."""
    root = HEAD + "  supply1 bo;\n" + INST
    refused(tmp_path, {"m": M, "top": root}, ("m", OLD, CHANGED), ("top", b"supply1 bo;", b"wire bo;"))
