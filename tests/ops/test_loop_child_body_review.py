"""Review of the loop walk that decides a child from its elaborated body (#240).

A fresh review on 2026-12-25 found three routes by which `override_net` takes a value that closes a combinational loop,
so the sign-off would say ok. CB7 is new with CB1; CB6 and CB8 also pass on main.

CB6 A child counts as reading every name of the module when a hierarchical name from outside it reads or writes a
    signal below it: `assign u.t = c;` in the parent, or `assign top.u.t = q;` in a sibling. The walk does not follow a
    write into the child.
CB7 A call of a DPI import counts as a call of a subroutine declared outside the child, also when the import is
    declared in the child: the C side may call an exported function of the design.
CB8 A net of a user `nettype` that has a resolution function counts as a call of that function. A resolution function
    declared outside the child is a call outside it (CB1).
CB9 The check of a body is kept for the whole session: one body is checked at most once, however many modules above
    it are walked.

A second, narrow review on 2026-12-25 found two more routes. CB10 is new with CB6; CB11 also passes on main.

CB10 CB6 holds also for an interface pin that is an array: `si ss (.p(u.i));` with `ii.w p[1:0]` enters the child `u`.
     When the target of an interface pin cannot be told, the pin counts as entering every instance below the parent.
CB11 A hierarchical name inside a subroutine of `$unit` counts as a name from outside every instance: a child that it
     reads or writes into is entered (CB6). slang refuses a hierarchical name inside a package when it loads the design.
"""

from __future__ import annotations

import pytest

from hdl_vet.ops.common import VetError
from hdl_vet.session import SessionError
from override_design import Design

HEAD = "module top (input logic en, input logic [7:0] a0, output logic [7:0] y0);\n  logic [7:0] c;\n  assign c = a0;\n"
USE = "  logic [7:0] w;\n  k u (.x(a0), .y(w));\n  assign y0 = w;\n"
K_T = "module k (input logic [7:0] x, output logic [7:0] y);\n  logic [7:0] t;\n  assign y = t;\nendmodule\n"


def loop(tmp_path, files):
    v = Design(tmp_path / "d", files).vet()
    v.module("top").add_port("test_en", "input")
    with pytest.raises(VetError) as e:
        v.module("top").override_net("c", "y0", enable="test_en")
    assert str(e.value).startswith("override_net top: ") and "loop" in str(e.value), e.value


@pytest.mark.parametrize(
    "body",
    [
        USE + "  assign u.t = c;\n",
        USE + "  always_comb u.t = c;\n",
        USE + "  s ss (.q(c));\n",
        USE + "  s2 ss ();\n",
    ],
    ids=["parent_assign", "parent_comb", "sibling_pin", "sibling_reads_up"],
)
def test_a_write_into_the_child_from_outside(tmp_path, body):
    """CB6."""
    s = "module s (input logic [7:0] q);\n  assign top.u.t = q;\nendmodule\n"
    s2 = "module s2 ();\n  assign top.u.t = top.c;\nendmodule\n"
    loop(tmp_path, {"k": K_T, "s": s, "s2": s2, "top": HEAD + body + "endmodule\n"})


@pytest.mark.parametrize("context", ["context ", ""], ids=["context", "plain"])
def test_a_dpi_import_in_the_child(tmp_path, context):
    """CB7."""
    k = (
        "module k (input logic [7:0] x, output logic [7:0] y);\n"
        f'  import "DPI-C" {context}function byte g(input byte i);\n  assign y = g(x);\nendmodule\n'
    )
    top = HEAD + '  export "DPI-C" function rd;\n  function byte rd();\n    return c;\n  endfunction\n' + USE
    loop(tmp_path, {"k": k, "top": top + "endmodule\n"})


NETTYPE_PKG = (
    "package p;\n  logic [7:0] v;\n"
    "  function automatic logic [7:0] res(input logic [7:0] d[]);\n    return v;\n  endfunction\n"
    "  nettype logic [7:0] n_t with res;\nendpackage\n"
)


def test_a_nettype_with_a_resolution_function(tmp_path):
    """CB8."""
    k = (
        "module k (input logic [7:0] x, output logic [7:0] y);\n"
        "  import p::n_t;\n  n_t n;\n  assign n = x;\n  assign y = n;\nendmodule\n"
    )
    loop(tmp_path, {"p": NETTYPE_PKG, "k": k, "top": HEAD + "  assign p::v = c;\n" + USE + "endmodule\n"})


def test_each_body_is_checked_once_per_session(tmp_path, monkeypatch):
    """CB9: a chain of four levels, walked from every level of one loaded design."""
    import hdl_vet.slang_adapter.closure as closure
    from hdl_vet.slang_adapter import load

    seen: list[object] = []
    real = closure._body_reads_outside

    def counted(*args, **kwargs):
        seen.append(args)
        return real(*args, **kwargs)

    monkeypatch.setattr(closure, "_body_reads_outside", counted)
    files = {"k0": "module k0 (input logic [7:0] x, output logic [7:0] y);\n  assign y = x;\nendmodule\n"}
    for n in range(1, 4):
        files[f"k{n}"] = (
            f"module k{n} (input logic [7:0] x, output logic [7:0] y);\n"
            f"  logic [7:0] t;\n  assign t = x;\n  k{n - 1} u (.x(t), .y(y));\nendmodule\n"
        )
    files["top"] = HEAD + "  k3 u (.x(a0), .y(y0));\nendmodule\n"
    design = load(Design(tmp_path / "d", files).filelist, "top")
    for module, net in [("top", "c"), ("k3", "t"), ("k2", "t"), ("k1", "t")]:
        design.loop_closure(module, net)
    assert 0 < len(seen) <= 5, len(seen)


IFACE_ARRAY = "interface ii ();\n  logic [7:0] m;\n  modport w (output m);\nendinterface\n"


def test_an_array_interface_pin_into_the_child(tmp_path):
    """CB10."""
    si = "module si (input logic [7:0] q, ii.w p[1:0]);\n  assign p[1].m = q;\nendmodule\n"
    k = "module k (input logic [7:0] x, output logic [7:0] y);\n  ii i [1:0] ();\n  assign y = i[1].m;\nendmodule\n"
    top = HEAD + USE + "  si ss (.q(c), .p(u.i));\nendmodule\n"
    loop(tmp_path, {"ii": IFACE_ARRAY, "si": si, "k": k, "top": top})


def test_a_unit_task_that_writes_into_the_child(tmp_path):
    """CB11."""
    task = "task automatic uf(input logic [7:0] q);\n  top.u.t = q;\nendtask\n"
    loop(tmp_path, {"k": K_T, "top": task + HEAD + USE + "  always_comb uf(c);\nendmodule\n"})


def test_a_package_task_that_writes_into_the_child_is_refused_at_load(tmp_path):
    """CB11."""
    task = "task automatic uf(input logic [7:0] q);\n  top.u.t = q;\nendtask\n"
    top = HEAD + USE + "  always_comb pt::uf(c);\nendmodule\n"
    with pytest.raises(SessionError, match="HierarchicalFromPackage"):
        Design(tmp_path / "d", {"pt": f"package pt;\n{task}endpackage\n", "k": K_T, "top": top}).vet()
