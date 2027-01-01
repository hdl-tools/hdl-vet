"""Findings of the review of #60 part 1 (generate instances), as rules.

GI6 `Module.instances()` gives each handle the name that reaches it: the dotted name for an instance in a
    generate block. A handle never reaches another instance than the one it was made for. An operation on a
    handle of a generate instance with more than one copy is refused, naming the dotted name and the count
    (`instances()` takes no `copies`). Found in the review: with a top-level `u_x` and `g.u_x`, both handles
    reached `top.u_x`, the second edit was skipped, and the run ended ok.
GI7 An escaped name (`\\g.u_x `) names the instance whose name is that text, never a generate instance; the
    plain dotted text (`g.u_x`) names the generate instance.
GI8 When the number of copies differs between the elaborations of the enclosing module, a single number is
    refused: the refusal gives the numbers and the tuple to pass as `copies` (decision 26 of 2027-01-01,
    tests/ops/test_varying_copies.py).
GI9 Every handle of one instance has one key, whatever spelling made it (`instance("a.b")` and
    `instance("\\a.b ")` for an escaped `\\a.b `): the edit of one handle is seen by the next operation of the
    other, as on main. Found in the second review: two `connect` calls through two handles wrote `.e(...)` twice.
GI10 The checks an operation leaves and the ones a later `remove_port`, `remove_param` or `replace_module` retires
    use that same key, so no false failure and no false "cancelled".
GI11 No message, target or path holds a made-up name for an unnamed generate block (`<unnamed>`); such an
    instance reached by its plain name is refused with the name of the elaborated design (`genblk1.u_x`).
GI12 The manual states that plain dotted text names the generate instance first: a script that named an escaped
    `\\g.u_x ` without its backslash now reaches the generate instance when there is one.
"""

from __future__ import annotations

import pytest

from hdl_vet.ops.common import VetError
from override_design import Design, records

LEAF = "module leaf #(parameter int INV = 0) (input logic d, output logic q);\n  assign q = INV ? ~d : d;\nendmodule\n"
BOTH = (
    "module top (input logic [3:0] din, output logic [3:0] q);\n"
    "  leaf u_x (.d(din[0]), .q(q[0]));\n"
    "  for (genvar i = 1; i < 4; i++) begin : g\n"
    "    leaf #(.INV(1)) u_x (.d(din[i]), .q(q[i]));\n"
    "  end\n"
    "endmodule\n"
)


def test_instances_gives_each_handle_its_own_instance(tmp_path):
    """GI6."""
    v = Design(tmp_path / "d", {"leaf": LEAF, "top": BOTH}).vet()
    found = v.module("top").instances(module="leaf", count=2)
    assert sorted(i.target for i in found) == ["top.g.u_x", "top.u_x"]
    plain = next(i for i in found if i.target == "top.u_x")
    gen = next(i for i in found if i.target == "top.g.u_x")
    with pytest.raises(VetError, match=r"^set_param top\.g\.u_x: .*\b3\b"):
        gen.set_param("INV", "1-1")
    plain.set_param("INV", "1-1")
    result = v.finish()
    assert [(r.op, r.target, r.status) for r in v.log] == [("set_param", "top.u_x", "applied")]
    assert records(result) == [("top", "proved")]


ESCAPED = (
    "module top (input logic [3:0] din, output logic [3:0] q);\n"
    "  leaf \\g.u_x  (.d(din[0]), .q(q[0]));\n"
    "  for (genvar i = 1; i < 4; i++) begin : g\n"
    "    leaf u_x (.d(din[i]), .q(q[i]));\n"
    "  end\n"
    "endmodule\n"
)


def test_an_escaped_name_is_not_a_dotted_name(tmp_path):
    """GI7."""
    d = Design(tmp_path / "d", {"leaf": LEAF, "top": ESCAPED})
    v = d.vet()
    assert v.module("top").instance("\\g.u_x ").paths == ["top.\\g.u_x "]
    assert len(v.module("top").instance("g.u_x", copies=3).paths) == 3
    v.module("top").instance("\\g.u_x ").set_param("INV", 1)
    assert "leaf #(.INV(1)) \\g.u_x  (" in d.text(v, "top")
    assert "    leaf u_x (" in d.text(v, "top")


MID = (
    "module mid #(parameter int N = 2) (input logic [3:0] din, output logic [3:0] q);\n"
    "  for (genvar i = 0; i < N; i++) begin : g\n"
    "    leaf u_x (.d(din[i]), .q(q[i]));\n"
    "  end\n"
    "  for (genvar i = N; i < 4; i++) begin : r\n"
    "    assign q[i] = din[i];\n"
    "  end\n"
    "endmodule\n"
)
TWO = (
    "module top (input logic [3:0] a, b, output logic [3:0] x, y);\n"
    "  mid #(.N(2)) u_a (.din(a), .q(x));\n"
    "  mid #(.N(3)) u_b (.din(b), .q(y));\n"
    "endmodule\n"
)


def test_copies_that_differ_get_the_tuple(tmp_path):
    """GI8."""
    v = Design(tmp_path / "d", {"leaf": LEAF, "mid": MID, "top": TWO}).vet()
    for copies in (2, 3):
        with pytest.raises(VetError) as caught:
            v.module("mid", instances=2).instance("g.u_x", copies=copies).set_param("INV", 1)
        message = str(caught.value)
        assert message.startswith("set_param mid.g.u_x: "), message
        assert "2" in message and "3" in message, message
        assert "copies=(2, 3)" in message, message


LEAF3 = (
    "module leaf3 #(parameter int X = 0) (input logic d, input logic e, output logic q);\n"
    "  assign q = d ^ e ^ X[0];\n"
    "endmodule\n"
)
DOT = (
    "module top (input logic [3:0] din, output logic t);\n  leaf3 \\a.b  (.d(din[0]), .e(din[1]), .q(t));\nendmodule\n"
)


@pytest.mark.parametrize("first,second", [("a.b", "\\a.b "), ("\\a.b ", "a.b")])
def test_two_handles_of_one_instance_see_each_edit(tmp_path, first, second):
    """GI9."""
    d = Design(tmp_path / "d", {"leaf3": LEAF3, "top": DOT})
    v = d.vet()
    h1, h2 = v.module("top").instance(first), v.module("top").instance(second)
    h1.connect("e", "din[2]", was="din[1]")
    with pytest.raises(VetError, match=r"currently connected to 'din\[2\]'"):
        h2.connect("e", "din[3]", was="din[1]")
    h2.connect("e", "din[3]", was="din[2]")
    assert d.text(v, "top").count(".e(") == 1


def test_a_retired_check_uses_the_same_key(tmp_path):
    """GI10."""
    v = Design(tmp_path / "d", {"leaf3": LEAF3.replace(" ^ X[0]", ""), "top": DOT}).vet()
    v.module("top").instance("a.b").set_param("X", 0)
    v.module("leaf3").remove_param("X")
    result = v.finish()
    assert result.ok, result.report()


def test_a_replace_module_pair_is_logged_applied(tmp_path):
    """GI10."""
    leaf4 = LEAF3.replace("module leaf3", "module leaf4")
    leaf5 = LEAF3.replace("module leaf3", "module leaf5")
    v = Design(tmp_path / "d", {"leaf3": LEAF3, "leaf4": leaf4, "leaf5": leaf5, "top": DOT}).vet()
    v.module("top").instance("\\a.b ").replace_module("leaf4")
    v.module("top").instance("\\a.b ").replace_module("leaf5")
    v.finish()
    assert [r.status for r in v.log] == ["applied", "applied"]


UNNAMED = (
    "module top (input logic [3:0] din, output logic [3:0] q);\n"
    "  for (genvar i = 0; i < 4; i++) begin\n    leaf u_x (.d(din[i]), .q(q[i]));\n  end\n"
    "endmodule\n"
)


def test_no_made_up_name_leaks(tmp_path):
    """GI11."""
    v = Design(tmp_path / "d", {"leaf": LEAF, "top": UNNAMED}).vet()
    messages = []
    for call in (
        lambda: v.module("top").instances(module="leaf", count=1)[0].set_param("INV", 1),
        lambda: v.module("top").instance("<unnamed>.u_x").set_param("INV", 1),
        lambda: v.module("top").instance("u_x").set_param("INV", 1),
    ):
        with pytest.raises(VetError) as caught:
            call()
        messages.append(str(caught.value))
    assert not any("<unnamed>" in m for m in messages), messages
    assert "genblk1.u_x" in messages[0] and "genblk1.u_x" in messages[2], messages  # item (d)
