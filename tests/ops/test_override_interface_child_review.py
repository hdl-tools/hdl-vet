"""Review of the loop walk with interfaces (#238).

A fresh review on 2026-12-23 found four routes by which `override_net` applies a value that closes a combinational
loop with the enable at 1, so the sign-off would say ok. Each route also passes on main (a8df3cd). Each fix fails
closed: what the walk cannot follow counts as reading every name of the module.

OC7 A name that is declared below a node (a signal local to a generate block) is a read and a write of that node,
    also when it is written without a path. A generate block in a loop (`for (genvar ...)`) is a node too.
OC8 A driver that calls a function or a task of the design (of the module, a package or an interface) reads every
    name of the module. The walk does not enter the body of a subroutine. A system call (`$clog2`) is not refused for
    this.
OC9 A child instance that holds a hierarchical name pointing out of the child, at any depth, counts as reading every
    name of the module. A driver that lies inside a child (`assign top.y0 = x;`) reads every name too.
OC10 A driver in the module that reads a hierarchical name outside every node of the module (`top.k0.o`, `top.w`)
    reads every name of the module.

A second, narrow review on 2026-12-23 found four more routes. The first comes from OC7, the other three also pass on
main.

OC11 Two generate blocks with one name (the branches of an `if` or a `case`) are one node, and a block that is not
     built is never the node.
OC12 A read of a signal that is declared outside the module and is not a hierarchical name (a package variable
     `p::v`, also through an import, or a static property of a class) reads every name of the module.
OC13 A module that holds an `alias`, a procedural `force`, or a virtual interface counts as reading every name for
     every net: each value that reads a signal of the module is refused.

A third, narrow review on 2026-12-23 found four more routes and a cost of about 172 s per call on demo_ss-flat (1.7 s
before). One check per definition replaces the route-by-route search of children:

OC14 A definition (a module, an interface, a program) cannot be followed when its syntax holds any of: a hierarchical
     or scoped name (`top.c`, `p::v`, `C::s`), a call of a function or a task that is not a system call, a variable or
     a property of a class type or of a virtual interface type, an `alias`, a `force` or a `release`, or a procedural
     `assign` or `deassign`. A child instance counts as reading every name of the module when the definition of the
     child, or of any instance below it, cannot be followed. In the module itself, a procedural `assign` (also after
     an edge) and a class handle are under OC13: every value that reads a signal is refused.
OC15 One call of the walk scans the syntax of each definition at most once (`closure._scan_definition`), however many
     instances it has.

A fourth, narrow review on 2026-12-23 found one more route:

OC16 A definition that is declared inside another one (a nested module, program or interface) cannot be followed:
     it reads the names of the outer module without a dot.
"""

from __future__ import annotations

import pytest

from hdl_vet.ops.common import VetError
from override_design import Design

HEAD = "module top (input logic en, input logic [7:0] a0, output logic [7:0] y0);\n  logic [7:0] c;\n  assign c = a0;\n"


def loop(tmp_path, files, module="top", net="c", value="y0"):
    v = Design(tmp_path / "d", files).vet()
    v.module(module).add_port("test_en", "input")
    with pytest.raises(VetError) as e:
        v.module(module).override_net(net, value, enable="test_en")
    assert str(e.value).startswith(f"override_net {module}: ") and "loop" in str(e.value), e.value


def taken(tmp_path, files, module="top", net="c", value="y0"):
    d = Design(tmp_path / "d", files)
    v = d.vet()
    v.module(module).add_port("test_en", "input")
    v.module(module).override_net(net, value, enable="test_en")
    assert f"test_en ? {value} : {net}_pre" in d.text(v, module)


@pytest.mark.parametrize(
    "body",
    [
        "  if (1) begin : g\n    logic [7:0] t;\n    assign t = c;\n    assign y0 = t;\n  end\n",
        "  for (genvar n = 0; n < 1; n++) begin : g\n"
        "    logic [7:0] t;\n    assign t = c;\n    assign y0 = t;\n  end\n",
    ],
    ids=["if", "for"],
)
def test_a_name_local_to_a_generate_block(tmp_path, body):
    """OC7."""
    loop(tmp_path, {"top": HEAD + body + "endmodule\n"})


def test_a_generate_local_name_driven_by_a_child(tmp_path):
    """OC7: the child inside `g` drives `t` from `c`."""
    k = "module k (input logic [7:0] x, output logic [7:0] y);\n  assign y = x;\nendmodule\n"
    body = "  if (1) begin : g\n    logic [7:0] t;\n    k u (.x(c), .y(t));\n    assign y0 = t;\n  end\n"
    loop(tmp_path, {"k": k, "top": HEAD + body + "endmodule\n"})


def test_a_function_of_the_module(tmp_path):
    """OC8."""
    body = "  function automatic logic [7:0] f();\n    return c;\n  endfunction\n  assign y0 = f();\n"
    loop(tmp_path, {"top": HEAD + body + "endmodule\n"})


def test_a_function_in_always_comb(tmp_path):
    """OC8."""
    body = "  function automatic logic [7:0] f();\n    return c;\n  endfunction\n  always_comb y0 = f();\n"
    loop(tmp_path, {"top": HEAD + body + "endmodule\n"})


def test_a_function_of_an_interface(tmp_path):
    """OC8."""
    bus = (
        "interface bus_if ();\n  logic [7:0] a;\n"
        "  function automatic logic [7:0] get();\n    return a;\n  endfunction\nendinterface\n"
    )
    body = "  bus_if i0 ();\n  assign i0.a = c;\n  assign y0 = i0.get();\n"
    loop(tmp_path, {"bus": bus, "top": HEAD + body + "endmodule\n"})


def test_a_system_call_is_followed_as_before(tmp_path):
    """OC8: `$bits` is no reason to refuse."""
    body = "  logic [7:0] w;\n  assign w = a0 + $bits(a0);\n  assign y0 = w;\n"
    taken(tmp_path, {"top": HEAD + body + "endmodule\n"})


def test_a_child_that_reads_up(tmp_path):
    """OC9."""
    k = "module k (output logic [7:0] y);\n  assign y = top.c;\nendmodule\n"
    loop(tmp_path, {"k": k, "top": HEAD + "  k u (.y(y0));\nendmodule\n"})


def test_a_grandchild_that_reads_up(tmp_path):
    """OC9: the name is two levels down."""
    k = "module k (output logic [7:0] y);\n  assign y = top.c;\nendmodule\n"
    j = "module j (output logic [7:0] y);\n  k u (.y(y));\nendmodule\n"
    loop(tmp_path, {"k": k, "j": j, "top": HEAD + "  j u (.y(y0));\nendmodule\n"})


M = (
    "module m (input logic [7:0] x, output logic [7:0] y, output logic [7:0] z);\n"
    "  logic [7:0] t;\n  assign t = x;\n  assign z = t;\n  assign y = top.w;\nendmodule\n"
)


def test_a_read_out_of_the_module(tmp_path):
    """OC10: `m` reads `top.w`, which `top` drives from `u0.t`."""
    top = (
        "module top (input logic [7:0] a0, output logic [7:0] y0, output logic [7:0] z0);\n"
        "  logic [7:0] w;\n  assign w = u0.t;\n  m u0 (.x(a0), .y(y0), .z(z0));\nendmodule\n"
    )
    loop(tmp_path, {"m": M, "top": top}, module="m", net="t", value="y")


def test_a_read_of_a_sibling(tmp_path):
    """OC10: `m` reads `top.k0.o`, which the sibling drives from `top.u0.t`."""
    k = "module k (output logic [7:0] o);\n  assign o = top.u0.t;\nendmodule\n"
    top = (
        "module top (input logic [7:0] a0, output logic [7:0] y0, output logic [7:0] z0);\n"
        "  logic [7:0] w;\n  assign w = '0;\n  k k0 (.o());\n  m u0 (.x(a0), .y(y0), .z(z0));\nendmodule\n"
    )
    loop(tmp_path, {"k": k, "m": M.replace("top.w", "top.k0.o"), "top": top}, module="m", net="t", value="y")


def test_a_child_that_writes_up(tmp_path):
    """OC9: the child drives `y0` of the parent by a hierarchical name, from its pin `x`."""
    k = "module k (input logic [7:0] x);\n  assign top.y0 = x;\nendmodule\n"
    loop(tmp_path, {"k": k, "top": HEAD + "  k u (.x(c));\nendmodule\n"})


GEN = "  if (1) begin : g\n    logic [7:0] t;\n    assign t = c;\n    assign y0 = t;\n  end\n"
DEAD = "  else begin : g\n    logic [7:0] t;\n    assign t = '0;\n  end\n"


@pytest.mark.parametrize(
    "body",
    [GEN + DEAD, GEN.replace("    assign y0 = t;\n", "") + DEAD + "  assign y0 = g.t;\n"],
    ids=["inside", "outside"],
)
def test_two_blocks_with_one_name(tmp_path, body):
    """OC11: the `else` block that is not built comes last."""
    loop(tmp_path, {"top": HEAD + body + "endmodule\n"})


@pytest.mark.parametrize(
    "body",
    ["  assign p::v = c;\n  assign y0 = p::v;\n", "  import p::*;\n  assign v = c;\n  assign y0 = v;\n"],
    ids=["scoped", "imported"],
)
def test_a_package_variable(tmp_path, body):
    """OC12."""
    loop(tmp_path, {"p": "package p;\n  logic [7:0] v;\nendpackage\n", "top": HEAD + body + "endmodule\n"})


@pytest.mark.parametrize(
    "body",
    [
        "  wire [7:0] w;\n  wire [7:0] c2;\n  alias w = c2;\n  assign c2 = c;\n  assign y0 = w;\n",
        "  initial force y0 = c;\n",
    ],
    ids=["alias", "force"],
)
def test_an_alias_or_a_force(tmp_path, body):
    """OC13."""
    loop(tmp_path, {"top": HEAD + body + "endmodule\n"})


def test_a_virtual_interface(tmp_path):
    """OC13."""
    bus = "interface bv ();\n  logic [7:0] a;\nendinterface\n"
    body = "  bv i0 ();\n  virtual bv vi = i0;\n  always_comb vi.a = c;\n  always_comb y0 = vi.a;\n"
    loop(tmp_path, {"bv": bus, "top": HEAD + body + "endmodule\n"})


PKG_FN = (
    "package p;\n  logic [7:0] v;\n  function automatic logic [7:0] get();\n    return v;\n  endfunction\nendpackage\n"
)


def test_a_child_that_calls_a_package_function(tmp_path):
    """OC14: the call hides the read of `p::v`."""
    k = "module k (output logic [7:0] y);\n  assign y = p::get();\nendmodule\n"
    body = "  assign p::v = c;\n  k u (.y(y0));\n"
    loop(tmp_path, {"p": PKG_FN, "k": k, "top": HEAD + body + "endmodule\n"})


CLS = "package pc;\n  class C;\n    static logic [7:0] s;\n  endclass\nendpackage\n"


def test_a_static_property_through_a_handle(tmp_path):
    """OC13 and OC14."""
    body = "  pc::C h;\n  always_comb h.s = c;\n  always_comb y0 = h.s;\n"
    loop(tmp_path, {"pc": CLS, "top": HEAD + body + "endmodule\n"})


def test_a_virtual_interface_in_a_class(tmp_path):
    """OC13 and OC14."""
    pv = "package pv;\n  class H;\n    virtual bv vi;\n  endclass\nendpackage\n"
    bus = "interface bv ();\n  logic [7:0] a;\nendinterface\n"
    body = "  bv i0 ();\n  pv::H h;\n  always_comb h.vi.a = c;\n  assign y0 = i0.a;\n"
    loop(tmp_path, {"bv": bus, "pv": pv, "top": HEAD + body + "endmodule\n"})


def test_a_procedural_assign_after_an_edge(tmp_path):
    """OC13: the `assign` keeps `y0` equal to `c` after the edge."""
    head = HEAD.replace("input logic en,", "input logic en, input logic clk,")
    loop(tmp_path, {"top": head + "  always @(posedge clk) assign y0 = c;\nendmodule\n"})


def test_each_definition_is_scanned_once(tmp_path, monkeypatch):
    """OC15: 30 instances of one child, one call."""
    import hdl_vet.slang_adapter.closure as closure

    seen: list[object] = []
    real = closure._scan_definition

    def counted(*args, **kwargs):
        seen.append(args)
        return real(*args, **kwargs)

    monkeypatch.setattr(closure, "_scan_definition", counted)
    k = "module k (input logic [7:0] x, output logic [7:0] y);\n  assign y = x;\nendmodule\n"
    kids = "".join(f"  k u{n} (.x(c), .y());\n" for n in range(30))
    d = Design(tmp_path / "d", {"k": k, "top": HEAD + kids + "  assign y0 = a0;\nendmodule\n"})
    v = d.vet()
    v.module("top").add_port("test_en", "input")
    seen.clear()
    v.module("top").override_net("c", "a0", enable="test_en")
    assert 0 < len(seen) <= 3, len(seen)


@pytest.mark.parametrize("line", ["assign y = c;", "always_comb y = c + 8'd1;"])
def test_a_nested_module_reads_the_outer_module(tmp_path, line):
    """OC16."""
    body = f"  module k (output logic [7:0] y);\n    {line}\n  endmodule\n  k u (.y(y0));\n"
    loop(tmp_path, {"top": HEAD + body + "endmodule\n"})
