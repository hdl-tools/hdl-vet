"""Instance operations on an instance written inside a named generate block (#60, part 1).

An instance statement inside a generate `for` or `if` is one statement of text, but it elaborates into one
copy per loop step (or none, or one, for an `if`). Until now every instance operation refused it. The owner
decided on 2026-12-31: accept it for the instance operations, name it by its block, and confirm the number
of copies as `instances=` confirms the copies of the enclosing module.

GI1 `vet.module(m).instance("g_a.u_x")` names the instance `u_x` written inside the generate block named
    `g_a` of module `m`; nested blocks are written outer first (`g_a.g_b.u_x`). `Instance.paths` lists
    every elaborated copy (`top.g_a[0].u_x`, ...).
GI2 `connect`, `disconnect` and `set_param` on such an instance edit its one statement, so every copy. The
    parent module (the module that holds the generate block) is compared, as for any instance edit: a change
    of behaviour in the copies by `connect` or `set_param` is refuted, never proved. `disconnect` follows the
    rules it has for any instance.
GI3 `instance(name, copies=N)`: the number of elaborated copies under one copy of the enclosing module. The
    default is 1. An operation on an instance whose number of copies is not `copies` is refused with the
    number found.
GI4 New text may use the loop variable (`.d(din[i])`, `#(.ID(i))`).
GI5 Refused, each with a message that starts with the operation and the target:
    - an instance in a generate block without a name reached by its plain name: the message gives the name
      that the elaborated design has (`genblk1.u_x`, phase 9 item (d), tests/ops/test_unnamed_blocks.py);
    - a dotted name that matches more than one statement (an `if`/`else` that use one block name);
    - an instance with no elaborated copy (an `if` that is false, a loop of no step);
    - an instance array, and an instance inside a generate block that is reached by its plain name
      (`instance("u_x")` for `g_a.u_x`): the message names the dotted name.
"""

from __future__ import annotations

import pytest

from hdl_vet.ops.common import VetError
from override_design import Design, records

LEAF = "module leaf #(parameter int INV = 0) (input logic d, output logic q);\n  assign q = INV ? ~d : d;\nendmodule\n"


def top(body: str, ports: str = "input logic [3:0] din, output logic [3:0] q") -> str:
    return f"module top ({ports});\n{body}endmodule\n"


LOOP = "  for (genvar i = 0; i < 4; i++) begin : g_lane\n    leaf u_x (.d(din[i]), .q(q[i]));\n  end\n"
NESTED = (
    "  for (genvar i = 0; i < 2; i++) begin : g_a\n"
    "    for (genvar j = 0; j < 2; j++) begin : g_b\n"
    "      leaf u_x (.d(din[2*i+j]), .q(q[2*i+j]));\n"
    "    end\n"
    "  end\n"
)


def vet_of(tmp_path, body: str, **kw):
    d = Design(tmp_path / "d", {"leaf": LEAF, "top": top(body, **kw)})
    return d, d.vet()


def test_paths_list_every_copy(tmp_path):
    """GI1."""
    _, v = vet_of(tmp_path, LOOP)
    inst = v.module("top").instance("g_lane.u_x", copies=4)
    assert inst.paths == [f"top.g_lane[{i}].u_x" for i in range(4)]


def test_a_nested_block_is_named_outer_first(tmp_path):
    """GI1."""
    _, v = vet_of(tmp_path, NESTED)
    inst = v.module("top").instance("g_a.g_b.u_x", copies=4)
    assert len(inst.paths) == 4


def test_a_change_of_behaviour_in_the_copies_is_refuted(tmp_path):
    """GI2: the worst result would be "proved"."""
    _, v = vet_of(tmp_path, LOOP)
    v.module("top").instance("g_lane.u_x", copies=4).set_param("INV", 1)
    result = v.finish()
    assert not result.ok
    assert records(result) == [("top", "refuted")]


def test_an_equivalent_edit_is_proved(tmp_path):
    """GI2, GI4: the connection is rewritten with the loop variable, to the same signal."""
    d, v = vet_of(tmp_path, LOOP)
    v.module("top").instance("g_lane.u_x", copies=4).connect("d", "din[3-(3-i)]", was="din[i]")
    result = v.finish()
    assert result.ok, result.report()
    assert records(result) == [("top", "proved")]
    assert "leaf u_x (.d(din[3-(3-i)]), .q(q[i]));" in d.text(v, "top")


def test_disconnect_follows_the_rules_of_any_instance(tmp_path):
    """GI2: `d` is an input, which `disconnect` refuses for any instance."""
    _, v = vet_of(tmp_path, LOOP)
    with pytest.raises(VetError, match=r"^cannot disconnect input port 'd' of top\.g_lane\.u_x"):
        v.module("top").instance("g_lane.u_x", copies=4).disconnect("d")


def test_a_parameter_from_the_loop_variable(tmp_path):
    """GI4: `#(.INV(i % 2))` inverts every second lane, which is a change."""
    _, v = vet_of(tmp_path, LOOP)
    v.module("top").instance("g_lane.u_x", copies=4).set_param("INV", "i % 2")
    assert records(v.finish()) == [("top", "refuted")]


def test_the_number_of_copies_must_be_confirmed(tmp_path):
    """GI3."""
    _, v = vet_of(tmp_path, LOOP)
    for copies in (1, 3):
        with pytest.raises(VetError, match=r"^set_param top\.g_lane\.u_x: .*\b4\b"):
            v.module("top").instance("g_lane.u_x", copies=copies).set_param("INV", 0)


def test_an_if_block_with_one_copy_needs_no_count(tmp_path):
    """GI3: the default is 1."""
    body = "  if (1) begin : g_opt\n    leaf u_y (.d(din[0]), .q(q[0]));\n  end\n  assign q[3:1] = din[3:1];\n"
    _, v = vet_of(tmp_path, body)
    v.module("top").instance("g_opt.u_y").connect("d", "din[0]")
    result = v.finish()
    assert result.ok, result.report()


UNNAMED = "  for (genvar i = 0; i < 4; i++) begin\n    leaf u_x (.d(din[i]), .q(q[i]));\n  end\n"
IF_ELSE = (
    "  if (1) begin : g\n    leaf u_x (.d(din[0]), .q(q[0]));\n  end\n"
    "  else begin : g\n    leaf u_x (.d(din[1]), .q(q[0]));\n  end\n"
    "  assign q[3:1] = din[3:1];\n"
)
NONE = "  if (0) begin : g_off\n    leaf u_x (.d(din[0]), .q(q[0]));\n  end\n  assign q = din;\n"
ARRAY = "  leaf u_x [3:0] (.d(din), .q(q));\n"


@pytest.mark.parametrize(
    "body,name,words",
    [
        (UNNAMED, "genblk1.u_x", "copies"),
        (UNNAMED, "u_x", "genblk1.u_x"),
        (IF_ELSE, "g.u_x", "more than one"),
        (NONE, "g_off.u_x", "no elaborated copy"),
        (LOOP, "u_x", "g_lane.u_x"),
        (ARRAY, "u_x", "instance array"),
    ],
)
def test_refused(tmp_path, body, name, words):
    """GI5: refused at the operation, or already at `instance()`; either way before any edit."""
    d, v = vet_of(tmp_path, body)
    before = d.text(v, "top")
    with pytest.raises(VetError) as caught:
        v.module("top").instance(name).set_param("INV", 1)
    message = str(caught.value)
    assert words in message, message
    assert message.split(":")[0].split()[0] in ("set_param", "instance", "module"), message
    assert d.text(v, "top") == before
