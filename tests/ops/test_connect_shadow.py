"""`connect` of an instance in a generate block, with a name that the block declares (found by the
review of phase 9, item (b)).

`vet.module(m).instance("g.u").connect(port, expr)` sorts `expr` as wiring or logic from the names of
module `m`. A generate block around the instance can declare a name of its own: a `localparam`, a
net, a variable, or the genvar of a loop. The elaborated design binds `expr` to the block's name, not
to the module's. Measured on `main`: with `logic sx; assign sx = b;` in `mid` and
`localparam logic sx = 1'b1;` in the block `g_if`, `connect("a", "sx", was="a")` was wiring and signed
off "ok" with no comparison and no waiver, while slang tied the input to the constant 1. The same held
for a block net, and for a loop `for (genvar sx ...)` beside a module-level `sx`.

RULES

CS1 `connect` refuses an expression that names something that a generate block around the instance
    declares, imports or holds as its genvar, when the module has a name of the same spelling too.
    The message starts with `connect` and the instance, and names the block and the name.
CS2 A name that only the block declares stays as before: it is not wiring, so without Yosys and
    without a waiver it is refused as a change of logic.
CS3 A name that no block around the instance declares is sorted as before: a module-level net is
    wiring, and it signs off.
"""

from __future__ import annotations

import pytest

from hdl_vet import equiv
from hdl_vet.ops import VetError
from override_design import Design

LEAF = "module leaf (input logic a, output logic y);\n  assign y = a;\nendmodule\n"
TOP = "module top (input logic a, input logic b, output logic y);\n  mid m (.a(a), .b(b), .y(y));\nendmodule\n"


def mid(inner: str, outer: str = "  logic sx;\n  assign sx = b;\n") -> str:
    return (
        "module mid #(parameter int W = 1) (input logic a, input logic b, output logic y);\n"
        + outer
        + "  if (W > 0) begin : g_if\n"
        + inner
        + "    leaf u (.a(a), .y(y));\n  end\nendmodule\n"
    )


@pytest.fixture(autouse=True)
def no_yosys(monkeypatch):
    monkeypatch.setattr(equiv, "available", lambda: False)


def vet_of(tmp_path, text: str, top: str = TOP):
    d = Design(tmp_path / "d", {"leaf": LEAF, "mid": text, "top": top})
    return d, d.vet()


# --- CS1 -------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "inner",
    ["    localparam logic sx = 1'b1;\n", "    logic sx;\n    assign sx = ~b;\n"],
    ids=["localparam", "net"],
)
def test_a_name_that_the_block_shadows_is_refused(tmp_path, inner):
    _d, vet = vet_of(tmp_path, mid(inner))
    with pytest.raises(VetError) as caught:
        vet.module("mid").instance("g_if.u").connect("a", "sx", was="a")
    message = str(caught.value)
    assert message.startswith("connect "), message
    assert "g_if" in message and "sx" in message, message


def test_the_genvar_of_a_loop_is_refused(tmp_path):
    text = (
        "module mid (input logic [1:0] a, input logic [1:0] b, output logic [1:0] y);\n"
        "  logic [1:0] sx;\n  assign sx = b;\n"
        "  for (genvar sx = 0; sx < 2; sx++) begin : g\n    leaf u (.a(a[sx]), .y(y[sx]));\n  end\n"
        "endmodule\n"
    )
    top = (
        "module top (input logic [1:0] a, input logic [1:0] b, output logic [1:0] y);\n"
        "  mid m (.a(a), .b(b), .y(y));\nendmodule\n"
    )
    _d, vet = vet_of(tmp_path, text, top)
    with pytest.raises(VetError) as caught:
        vet.module("mid").instance("g.u", copies=2).connect("a", "sx[0]", was="a[sx]")
    assert str(caught.value).startswith("connect "), caught.value


def test_a_name_of_an_outer_block_is_refused(tmp_path):
    text = (
        "module mid (input logic a, input logic b, output logic y);\n  logic sx;\n  assign sx = b;\n"
        "  if (1) begin : g_o\n    localparam logic sx = 1'b0;\n"
        "    if (1) begin : g_i\n      leaf u (.a(a), .y(y));\n    end\n  end\nendmodule\n"
    )
    _d, vet = vet_of(tmp_path, text)
    with pytest.raises(VetError) as caught:
        vet.module("mid").instance("g_o.g_i.u").connect("a", "sx", was="a")
    assert "g_o" in str(caught.value), caught.value


# --- CS2 -------------------------------------------------------------------------------------------


def test_a_name_only_the_block_has_is_logic(tmp_path):
    _d, vet = vet_of(tmp_path, mid("    logic sx;\n    assign sx = ~b;\n", outer=""))
    with pytest.raises(VetError) as caught:
        vet.module("mid").instance("g_if.u").connect("a", "sx", was="a")
    assert "needs Yosys" in str(caught.value), caught.value


# --- CS3 -------------------------------------------------------------------------------------------


def test_a_module_name_with_no_shadow_is_wiring(tmp_path):
    _d, vet = vet_of(tmp_path, mid("    logic other;\n    assign other = ~b;\n"))
    vet.module("mid").instance("g_if.u").connect("a", "sx", was="a")
    result = vet.finish()
    assert result.ok, result.report()
