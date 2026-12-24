"""The loop walk decides a child from its elaborated body, not from its syntax (#240).

After #239 (OC14 in `test_override_interface_child_review.py`) a child counted as reading every name of the module when
the syntax of its definition, or of one below it, held a dotted or scoped name or a call. That is safe, but it refused
common clean children with "loop": a struct field, a package parameter, type or enum value, a function of the child.

CB1 A child counts as reading every name of the module when its elaborated body, or a body below it, reads or writes a
    signal (a net, a variable, a class property) that is declared outside that child instance, or calls a function or
    a task that is declared outside it. A member of an interface pin that the modport lists is no such read, as
    before. The other rules of OC14 and OC16 stay as they are: a nested definition, an `alias`, a `force`, a `release`,
    a procedural `assign` or `deassign`, a class handle and a virtual interface.
CB2 These are no reason to refuse: a field of a struct port or of a local struct, a package parameter or type in a
    declaration, a package enum value, a function or a task declared in the child. The body of such a subroutine is
    checked like the rest of the child.
CB3 These still count as reading every name: a hierarchical name out of the child (also from `$root`, also inside a
    subroutine of the child, a net initialiser or a pin of a grandchild, also a field of such a name), a package
    variable (scoped or imported), a `$unit` variable, a call of a package function, and a write out of the child.
CB4 A generate block of the child that is not built does not count.
CB5 One call of the walk checks each elaborated body at most once (`closure._body_reads_outside`), however many
    instances share it.
"""

from __future__ import annotations

import pytest

from hdl_vet.ops.common import VetError
from override_design import Design

HEAD = "module top (input logic en, input logic [7:0] a0, output logic [7:0] y0);\n  logic [7:0] c;\n  assign c = a0;\n"
# `k` reads `a0` only: `c = y0` closes a loop only when the walk takes `k` to read every name
USE = "  logic [7:0] w;\n  k u (.x(a0), .y(w));\n  assign y0 = w;\nendmodule\n"
PKG = (
    "package p;\n  parameter int W = 8;\n  typedef struct packed { logic [3:0] hi; logic [3:0] lo; } s_t;\n"
    "  typedef enum logic [7:0] { A = 8'd3, B = 8'd5 } e_t;\n  logic [7:0] v;\n"
    "  function automatic logic [7:0] get();\n    return v;\n  endfunction\nendpackage\n"
)


def k_of(body: str, ports: str = "input logic [7:0] x, output logic [7:0] y") -> str:
    return f"module k ({ports});\n{body}endmodule\n"


def loop(tmp_path, files, value="y0"):
    v = Design(tmp_path / "d", files).vet()
    v.module("top").add_port("test_en", "input")
    with pytest.raises(VetError) as e:
        v.module("top").override_net("c", value, enable="test_en")
    assert str(e.value).startswith("override_net top: ") and "loop" in str(e.value), e.value


def taken(tmp_path, files, value="y0"):
    d = Design(tmp_path / "d", files)
    v = d.vet()
    v.module("top").add_port("test_en", "input")
    v.module("top").override_net("c", value, enable="test_en")
    assert f"test_en ? {value} : c_pre" in d.text(v, "top")


CLEAN = {
    "struct_port": k_of("  assign y = {x.lo, x.hi};\n", "input p::s_t x, output logic [7:0] y"),
    "local_struct": k_of("  p::s_t s;\n  assign s = x;\n  assign y = {s.lo, s.hi};\n"),
    "package_parameter": k_of("  logic [p::W-1:0] t;\n  assign t = x;\n  assign y = t;\n"),
    "package_enum": k_of("  p::e_t e;\n  assign e = p::B;\n  assign y = (x == 8'd0) ? e : x;\n"),
    "local_function": k_of(
        "  function automatic logic [7:0] f(input logic [7:0] i);\n    return i + 8'd1;\n  endfunction\n"
        "  assign y = f(x);\n"
    ),
    "local_task": k_of(
        "  task automatic t(input logic [7:0] i, output logic [7:0] o);\n    o = ~i;\n  endtask\n"
        "  always_comb t(x, y);\n"
    ),
}


@pytest.mark.parametrize("label", list(CLEAN))
def test_a_clean_child_is_not_read_as_every_name(tmp_path, label):
    """CB1, CB2."""
    taken(tmp_path, {"p": PKG, "k": CLEAN[label], "top": HEAD + USE})


def test_a_clean_grandchild_is_not_read_as_every_name(tmp_path):
    """CB1, CB2: the struct field is one level further down."""
    j = "module j (input logic [7:0] x, output logic [7:0] y);\n  k u (.x(x), .y(y));\nendmodule\n"
    top = HEAD + "  logic [7:0] w;\n  j u (.x(a0), .y(w));\n  assign y0 = w;\nendmodule\n"
    taken(tmp_path, {"p": PKG, "k": CLEAN["local_struct"], "j": j, "top": top})


def test_a_branch_that_is_not_built_does_not_count(tmp_path):
    """CB4."""
    body = "  if (0) begin : g\n    assign y = top.c;\n  end else begin : g\n    assign y = x;\n  end\n"
    taken(tmp_path, {"k": k_of(body), "top": HEAD + USE})


UP = {
    "function_reads_up": "  function automatic logic [7:0] f();\n    return top.c;\n  endfunction\n  assign y = f();\n",
    "task_reads_up": "  task automatic t(output logic [7:0] o);\n    o = top.c;\n  endtask\n  always_comb t(y);\n",
    "root": "  assign y = $root.top.c;\n",
    "initialiser": "  wire [7:0] t = top.c;\n  assign y = t;\n",
    "field_of_a_name_up": "  assign y = {4'd0, top.s.lo};\n",
    "function_reads_package": "  function automatic logic [7:0] f();\n    return p::v;\n  endfunction\n"
    "  assign y = f();\n",
    "package_scoped": "  assign y = p::v;\n",
    "package_imported": "  import p::*;\n  assign y = v;\n",
    "package_function": "  assign y = p::get();\n",
}


@pytest.mark.parametrize("label", list(UP))
def test_a_child_that_reads_out_still_reads_every_name(tmp_path, label):
    """CB1, CB3: `c` reaches the child through the name, through `p::v` or through `top.s`."""
    top = HEAD + "  p::s_t s;\n  assign s = c;\n  assign p::v = c;\n" + USE
    loop(tmp_path, {"p": PKG, "k": k_of(UP[label]), "top": top})


def test_a_unit_variable_still_reads_every_name(tmp_path):
    """CB3: `uv` is declared in `$unit`, in the same file."""
    text = "logic [7:0] uv;\n" + k_of("  assign y = uv;\n") + HEAD + "  assign uv = c;\n" + USE
    loop(tmp_path, {"top": text})


def test_a_grandchild_pin_that_reads_up(tmp_path):
    """CB3: the name is in a pin of the grandchild, and `k` itself is clean."""
    j = "module j (input logic [7:0] x, output logic [7:0] y);\n  k u (.x(top.c), .y(y));\nendmodule\n"
    top = HEAD + "  logic [7:0] w;\n  j u (.x(a0), .y(w));\n  assign y0 = w;\nendmodule\n"
    loop(tmp_path, {"k": k_of("  assign y = x;\n"), "j": j, "top": top})


def test_a_grandchild_function_that_reads_up(tmp_path):
    """CB3: the read is in a function of the grandchild."""
    j = "module j (input logic [7:0] x, output logic [7:0] y);\n  k u (.x(x), .y(y));\nendmodule\n"
    top = HEAD + "  logic [7:0] w;\n  j u (.x(a0), .y(w));\n  assign y0 = w;\nendmodule\n"
    loop(tmp_path, {"k": k_of(UP["function_reads_up"]), "j": j, "top": top})


def test_a_child_that_writes_up_still_reads_every_name(tmp_path):
    """CB3: the child drives `y0` from its pin `x`, which reads `c`."""
    k = k_of("  assign top.y0 = x;\n", "input logic [7:0] x")
    loop(tmp_path, {"k": k, "top": HEAD + "  k u (.x(c));\nendmodule\n"})


def test_each_body_is_checked_once(tmp_path, monkeypatch):
    """CB5: 30 instances of one child, one call."""
    import hdl_vet.slang_adapter.closure as closure

    seen: list[object] = []
    real = closure._body_reads_outside

    def counted(*args, **kwargs):
        seen.append(args)
        return real(*args, **kwargs)

    monkeypatch.setattr(closure, "_body_reads_outside", counted)
    kids = "".join(f"  k u{n} (.x(c), .y());\n" for n in range(30))
    d = Design(
        tmp_path / "d", {"p": PKG, "k": CLEAN["local_struct"], "top": HEAD + kids + "  assign y0 = a0;\nendmodule\n"}
    )
    v = d.vet()
    v.module("top").add_port("test_en", "input")
    seen.clear()
    v.module("top").override_net("c", "a0", enable="test_en")
    assert 0 < len(seen) <= 3, len(seen)
