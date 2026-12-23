"""Findings of the review of #241, on 2026-12-23.

PL10 A child whose input port has a driver inside it (its own logic, a child of it, a `tran`) drives the net on that
     pin from its non-output pins, as an output pin does. This holds in the walk in the module and in the parents.
     Found: such a sibling carried a loop out of `u0.y` back into `u0.z`, and the sign-off said "proved". A port
     expression (`.a({p1, p2})`) counts when any part of it is driven inside; the second review found it missed.
PL11 An edge block with more than one event (an asynchronous set or reset) does not end the walk for its event
     signals: each drives every signal that the block writes. The block ends the walk for its other reads only when
     its body is `if (<condition on an event signal>) <constant assignments> else ...`, with constants in the first
     branch; any other block with several events is followed like a combinational block. This holds in the module
     and in the parents. Found: `always_ff @(posedge q or posedge y) if (y) w <= 1'b1; else w <= x;` in the top
     carried a loop from `y` to `w`, and the sign-off said "proved".
PL12 A child reads the net on an output pin, as on an input pin, when that net has or may have another driver: a
     second driver, an initialiser, an input pin driven inside its child (PL10), an output port driven from above, a
     black box, or what cannot be told. With no other driver the net is the child's own output, so a read of it
     inside the child cannot close a loop. This holds in the module and in the parents, and for an output of `m`
     itself. Found by the executor: `assign q = o;` in a child with two output wires, and `o` driven by the parent,
     carried a loop.
"""

from __future__ import annotations

import pytest

from hdl_vet.ops.common import VetError
from override_design import Design, needs_yosys

M = (
    "module m (input logic [7:0] x, input logic [7:0] z, output logic [7:0] y);\n"
    "  logic [7:0] t;\n  assign t = x;\n  assign y = t;\nendmodule\n"
)
M1 = (
    "module m (input logic x, input logic z, output logic y);\n"
    "  logic t;\n  assign t = x;\n  assign y = t;\nendmodule\n"
)
SIB = (
    "module s (input wire [7:0] a, input logic [7:0] b2, output logic [7:0] o);\n"
    "  assign a = b2;\n  assign o = '0;\nendmodule\n"
)
GC = "module gc (input logic [7:0] i, output wire [7:0] o);\n  assign o = i;\nendmodule\n"
SIB_GC = (
    "module s (input wire [7:0] a, input logic [7:0] b2, output logic [7:0] o);\n"
    "  gc g0 (.i(b2), .o(a));\n  assign o = '0;\nendmodule\n"
)
SIB_MULTI = (
    "module s (.a({p1, p2}), b2, o);\n  input [3:0] p1;\n  input [3:0] p2;\n  input [7:0] b2;\n  output [7:0] o;\n"
    "  assign p1 = b2[7:4];\n  assign o = '0;\nendmodule\n"
)
SIB_TOP = (
    "module top (input logic [7:0] x, output logic [7:0] y);\n  wire [7:0] w;\n"
    "  s v0 (.a(w), .b2(y), .o());\n  m u0 (.x(x), .z(w), .y(y));\nendmodule\n"
)


def loop(v):
    v.punch_port("test_en", "input", to="top.u0", all_instances=True)
    with pytest.raises(VetError) as e:
        v.module("m").override_net("t", "z", enable="test_en")
    assert str(e.value).startswith("override_net m: "), e.value
    assert "loop" in str(e.value), e.value


@pytest.mark.parametrize("sib", [SIB, SIB_GC, SIB_MULTI], ids=["own-logic", "grandchild", "port-expression"])
def test_a_sibling_input_driven_inside_carries_the_loop(tmp_path, sib):
    """PL10."""
    loop(Design(tmp_path / "d", {"m": M, "s": sib, "gc": GC, "top": SIB_TOP}).vet())


def test_a_child_input_driven_inside_carries_the_loop_in_the_module(tmp_path):
    """PL10: the same child inside `m`; `t` reaches `s.b2`, and `s.a` drives `t2`, which the value reads."""
    m = (
        "module m (input logic [7:0] x, input logic [7:0] z, output logic [7:0] y);\n"
        "  logic [7:0] t;\n  wire [7:0] t2;\n  assign t = x;\n  assign y = t;\n"
        "  s v0 (.a(t2), .b2(t), .o());\nendmodule\n"
    )
    top = (
        "module top (input logic [7:0] x, input logic [7:0] q, output logic [7:0] y);\n"
        "  m u0 (.x(x), .z(q), .y(y));\nendmodule\n"
    )
    v = Design(tmp_path / "d", {"m": m, "s": SIB, "gc": GC, "top": top}).vet()
    v.punch_port("test_en", "input", to="top.u0", all_instances=True)
    with pytest.raises(VetError) as e:
        v.module("m").override_net("t", "t2", enable="test_en")
    assert str(e.value).startswith("override_net m: ") and "loop" in str(e.value), e.value


ASYNC_SET = (
    "module top (input logic x, input logic q, output logic y);\n  logic w;\n"
    "  always_ff @(posedge q or posedge y) if (y) w <= 1'b1; else w <= x;\n"
    "  m u0 (.x(x), .z(w), .y(y));\nendmodule\n"
)
ASYNC_DATA = (
    "module top (input logic x, input logic q, input logic r, output logic y);\n  logic w;\n"
    "  always_ff @(posedge q or posedge r) if (r) w <= y; else w <= x;\n"
    "  m u0 (.x(x), .z(w), .y(y));\nendmodule\n"
)
SYNC_ONLY = (
    "module top (input logic x, input logic q, input logic r, output logic y);\n  logic w;\n"
    "  always_ff @(posedge q or posedge r) if (r) w <= 1'b0; else w <= y;\n"
    "  m u0 (.x(x), .z(w), .y(y));\nendmodule\n"
)


@pytest.mark.parametrize("top", [ASYNC_SET, ASYNC_DATA], ids=["event-signal", "non-constant-reset-value"])
def test_an_asynchronous_path_carries_the_loop(tmp_path, top):
    """PL11."""
    loop(Design(tmp_path / "d", {"m": M1, "top": top}).vet())


def test_an_asynchronous_path_inside_the_module(tmp_path):
    """PL11: the same rule in the walk in the module."""
    m = (
        "module m (input logic x, input logic q, input logic z, output logic y);\n"
        "  logic t, w;\n  assign t = x;\n  assign y = t;\n"
        "  always_ff @(posedge q or posedge t) if (t) w <= 1'b1; else w <= x;\nendmodule\n"
    )
    top = (
        "module top (input logic x, input logic q, output logic y);\n  m u0 (.x(x), .q(q), .z(x), .y(y));\nendmodule\n"
    )
    v = Design(tmp_path / "d", {"m": m, "top": top}).vet()
    v.punch_port("test_en", "input", to="top.u0", all_instances=True)
    with pytest.raises(VetError) as e:
        v.module("m").override_net("t", "w", enable="test_en")
    assert str(e.value).startswith("override_net m: ") and "loop" in str(e.value), e.value


@needs_yosys
def test_a_register_with_a_constant_reset_still_ends_the_walk(tmp_path):
    """PL11: `y` reaches `w` only through the clocked data path, so there is no loop."""
    v = Design(tmp_path / "d", {"m": M1, "top": SYNC_ONLY}).vet()
    v.punch_port("test_en", "input", to="top.u0", all_instances=True)
    v.module("m").override_net("t", "z", enable="test_en")
    r = v.finish()
    assert r.ok, r


READS_OUT = "module s (output wire [7:0] o, output wire [7:0] q);\n  assign q = o;\nendmodule\n"
READS_OUT_TOP = (
    "module top (input logic [7:0] x, output logic [7:0] y);\n  wire [7:0] w, w2;\n"
    "  assign w = y;\n  s v0 (.o(w), .q(w2));\n  m u0 (.x(x), .z(w2), .y(y));\nendmodule\n"
)


def test_a_sibling_that_reads_its_output_carries_the_loop(tmp_path):
    """PL12: `y` drives `w`, which `v0` reads as its output `o` and passes to `q`, which is `z`."""
    loop(Design(tmp_path / "d", {"m": M, "s": READS_OUT, "top": READS_OUT_TOP}).vet())
