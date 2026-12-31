"""Findings of the review of #60 part 1 (generate instances), as rules.

GI6 `Module.instances()` gives each handle the name that reaches it: the dotted name for an instance in a
    generate block. A handle never reaches another instance than the one it was made for. An operation on a
    handle of a generate instance with more than one copy is refused, naming the dotted name and the count
    (`instances()` takes no `copies`). Found in the review: with a top-level `u_x` and `g.u_x`, both handles
    reached `top.u_x`, the second edit was skipped, and the run ended ok.
GI7 An escaped name (`\\g.u_x `) names the instance whose name is that text, never a generate instance; the
    plain dotted text (`g.u_x`) names the generate instance.
GI8 When the number of copies differs between the elaborations of the enclosing module, the refusal says so and
    does not suggest a value for `copies`: no value can be right.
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


def test_copies_that_differ_get_no_hint(tmp_path):
    """GI8."""
    v = Design(tmp_path / "d", {"leaf": LEAF, "mid": MID, "top": TWO}).vet()
    for copies in (2, 3):
        with pytest.raises(VetError) as caught:
            v.module("mid", instances=2).instance("g.u_x", copies=copies).set_param("INV", 1)
        message = str(caught.value)
        assert message.startswith("set_param mid.g.u_x: "), message
        assert "2" in message and "3" in message, message
        assert "copies=" not in message, message
