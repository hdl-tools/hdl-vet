"""The loop walk and interfaces.

On main at a8df3cd, `override_net` in such a module crashed with `AttributeError: 'InterfacePortSymbol' object has
no attribute 'direction'`. The walk reads the pins of a child that drives a net, and an interface port has no
direction. Found on 2026-12-23 while writing the tests of phase 7b.

OC1 The walk does not crash. A net that such a child drives is followed through its ordinary pins as before, and a
    value that the child does not drive is taken.
OC2 A loop through an ordinary pin of that child is still refused with "loop".
OC3 The walk cannot follow a member through the interface connection, so it fails closed: a child with an interface
    connection counts as reading every name of the module. A loop that closes through the interface is refused with
    "loop". So is any value that reads an output of that child (an over-refusal, until phase 7b follows members).
OC4 The walk saw no member at all, so on main a loop through a member gave sign-off ok (found by the executor on
    2026-12-23; `assign i0.a = c; assign y0 = i0.a;` and an override of `c` with `y0`). Now each interface instance of
    the module and each interface port is one node of the walk, named by its head (`i0`, `p`). A read of any member
    is a read of the node, and a driver inside the module of any member drives the node. All members of one head are
    one node, which refuses more than the design needs.
OC5 A member that is driven inside a child instance (a child connected to the interface, or logic of the interface
    itself) makes the node driven by every name of the module.
OC6 A driver of a member outside the module is not followed, as an input port is not: a value that reads a member
    that only the parent drives is taken.
"""

from __future__ import annotations

import pytest

from hdl_vet.ops.common import VetError
from interface_wrap import BUS
from override_design import Design

LEAF = (
    "module m (input logic en, input logic [7:0] x, bus_if.slave p, output logic [7:0] y);\n"
    "  assign y = x;\n  assign p.b = p.v ? p.a : '0;\nendmodule\n"
)
TOP = (
    "module top (input logic en, input logic [7:0] a0, output logic [7:0] b0, output logic [7:0] y0);\n"
    "  bus_if #(.W(8)) i0 ();\n  logic [7:0] c;\n"
    "  assign i0.a = a0;\n  assign i0.v = en;\n  assign b0 = i0.b;\n"
    "  m u0 (.en(en), .x(c), .p(i0.slave), .y(y0));\nendmodule\n"
)


def vet(tmp_path, top=TOP):
    d = Design(tmp_path / "d", {"bus": BUS, "m": LEAF, "top": top})
    return d, d.vet()


def test_an_override_beside_a_child_with_an_interface_port(tmp_path):
    """OC1: `y0` is driven by the child `u0`, which has the interface port `p`."""
    d, v = vet(tmp_path, TOP.replace("logic [7:0] c;", "logic [7:0] c;\n  assign c = a0;"))
    v.module("top").add_port("test_en", "input")
    v.module("top").override_net("c", "a0", enable="test_en")
    assert "test_en ? a0 : c_pre" in d.text(v, "top")


def test_a_loop_through_an_ordinary_pin_of_that_child(tmp_path):
    """OC2: `c` drives `y0` through the pin `x` of `u0`."""
    _, v = vet(tmp_path, TOP.replace("logic [7:0] c;", "logic [7:0] c;\n  assign c = a0;"))
    v.module("top").add_port("test_en", "input")
    with pytest.raises(VetError) as e:
        v.module("top").override_net("c", "y0", enable="test_en")
    assert str(e.value).startswith("override_net top: ") and "loop" in str(e.value), e.value


def test_a_loop_through_the_interface_of_that_child(tmp_path):
    """OC3: `c` drives `i0.a`, `u0` reads `p.a` and drives `y0`."""
    leaf = LEAF.replace("assign y = x;", "assign y = x ^ p.a;")
    top = TOP.replace("assign i0.a = a0;", "assign i0.a = c;").replace(".x(c)", ".x(a0)")
    d = Design(
        tmp_path / "d",
        {"bus": BUS, "m": leaf, "top": top.replace("logic [7:0] c;", "logic [7:0] c;\n  assign c = a0;")},
    )
    v = d.vet()
    v.module("top").add_port("test_en", "input")
    with pytest.raises(VetError) as e:
        v.module("top").override_net("c", "y0", enable="test_en")
    assert str(e.value).startswith("override_net top: ") and "loop" in str(e.value), e.value


ALONE = (
    "module top (input logic en, input logic [7:0] a0, output logic [7:0] y0);\n"
    "  bus_if #(.W(8)) i0 ();\n  logic [7:0] c;\n  assign c = a0;\n  assign i0.a = c;\n  assign i0.v = en;\n"
    "  assign y0 = i0.a;\nendmodule\n"
)


def refused_loop(files, module="top"):
    def run(tmp_path):
        v = Design(tmp_path / "d", files).vet()
        v.module(module).add_port("test_en", "input")
        with pytest.raises(VetError) as e:
            v.module(module).override_net(
                "t" if module == "m" else "c", "y" if module == "m" else "y0", enable="test_en"
            )
        assert str(e.value).startswith(f"override_net {module}: ") and "loop" in str(e.value), e.value

    return run


def test_a_loop_through_a_member_of_an_instance(tmp_path):
    """OC4: no child, the loop is `c -> i0.a -> y0`."""
    refused_loop({"bus": BUS, "top": ALONE})(tmp_path)


def test_a_loop_through_another_member_of_the_same_instance(tmp_path):
    """OC4: `c -> i0.a`, `y0` reads `i0.b`: one node, so refused."""
    refused_loop({"bus": BUS, "top": ALONE.replace("assign y0 = i0.a;", "assign y0 = i0.b;")})(tmp_path)


PORTED = (
    "module m (input logic [7:0] x, bus_if.slave p, output logic [7:0] y, output logic [7:0] z);\n"
    "  logic [7:0] t;\n  assign t = x;\n  assign z = t;\n  assign y = p.a;\n  assign p.b = p.v ? p.a : '0;\n"
    "endmodule\n"
)
PTOP = (
    "module top (input logic en, input logic [7:0] a0, output logic [7:0] y0, output logic [7:0] z0);\n"
    "  bus_if #(.W(8)) i0 ();\n  assign i0.a = a0;\n  assign i0.v = en;\n"
    "  m u0 (.x(a0), .p(i0.slave), .y(y0), .z(z0));\nendmodule\n"
)


def test_a_loop_through_a_member_of_a_port(tmp_path):
    """OC4: in `m`, `t -> p.b`, and `y` reads `p.a` of the same port."""
    leaf = PORTED.replace("assign p.b = p.v ? p.a : '0;", "assign p.b = t;")
    refused_loop({"bus": BUS, "m": leaf, "top": PTOP}, module="m")(tmp_path)


def test_a_member_driven_by_a_child_is_driven_by_everything(tmp_path):
    """OC5: `c -> i0.a`, the child drives `p.b` from `p.a`, `y0` reads `i0.b`."""
    leaf = "module k (bus_if.slave p);\n  assign p.b = p.a;\nendmodule\n"
    top = ALONE.replace("assign y0 = i0.a;", "k u0 (.p(i0.slave));\n  assign y0 = i0.b;")
    refused_loop({"bus": BUS, "k": leaf, "top": top})(tmp_path)


def test_a_member_driven_by_the_interface_is_driven_by_everything(tmp_path):
    """OC5: the interface has `assign e = a;`."""
    bus = BUS.replace("modport slave", "logic [W-1:0] e;\n  assign e = a;\n  modport slave")
    refused_loop({"bus": bus, "top": ALONE.replace("assign y0 = i0.a;", "assign y0 = i0.e;")})(tmp_path)


def test_a_member_that_only_the_parent_drives_is_taken(tmp_path):
    """OC6: in `m`, nothing drives a member of `p` from `t`."""
    d = Design(tmp_path / "d", {"bus": BUS, "m": PORTED, "top": PTOP})
    v = d.vet()
    v.module("m").add_port("test_en", "input")
    v.module("m").override_net("t", "y", enable="test_en")
    assert "test_en ? y : t_pre" in d.text(v, "m")
