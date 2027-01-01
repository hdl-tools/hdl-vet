"""An instance in a generate block without a name (phase 9, item (d)).

Since #60 part 1 the instance operations reach an instance in a named generate block by its
block-qualified name (`instance("g.u")`). An instance in a block without a name was refused with "name the
generate block in the source to reach it". A vendored file cannot be changed, so the phase 9 spike could not
edit `counter`, `rr_arb_tree` and others of demo_ss. The LRM names such a block `genblk<n>` (IEEE 1800-2017,
27.6): `n` counts the generate constructs of the scope from 1, named ones included, and leading zeros are
added when that name is already declared. slang gives the elaborated blocks those names.

RULES

UB1 `instance("genblk2.u")` names the instance `u` in the block without a name that the elaborated design
    calls `genblk2`, with every rule of a named block (GI1 to GI9): `copies=`, the paths, the edits.
UB2 The name is the one of the elaborated design, with the leading zeros it has (`genblk02`) when a declared
    name takes `genblk2`. Another spelling of the number is not that block.
UB3 The refusal of the plain name of such an instance (`instance("u")`) gives the name to use:
    "name it 'genblk2.u'". The hint to name the block in the source is gone.
UB4 Blocks with and without a name nest in any order (`genblk1.g.u`, `g.genblk1.u`).
UB5 In the corpus, a new input of `axi_atop_filter`, which `axi_err_slv` holds in `genblk1` (and
    `axi_to_axi_lite` outside any block), tied in both hosts signs off. Most copies of `axi_err_slv`
    hold no copy of the block, so this needs `copies=(0, 1)` (item (c)).

UB6 An unnamed-block name is resolved only when the statement it names has the same block names in the
    input design and in the design as it is now. After an edit in the run that renumbers the blocks, the
    name is refused, and the message gives both names. (Found by the review: after `insert_text` put a
    generate construct in front, `genblk2.u` took the paths and copies of the loop that was `genblk2`
    in the input design, the true count was refused, and a wrong one signed off "ok".)
UB7 The check of an edit on an instance in an unnamed block looks at the statement the edit was made on.
    An edit after it that renumbers the blocks fails the sign-off. (Found by the review: a `set_param` on
    `genblk2.u` and then a raw splice that put a construct in front and took the parameter back signed off
    "ok", because the check found the parameter on the statement that was now `genblk2`.)
UB8 After an edit on an instance in an unnamed block, any later change in the run to the generate constructs
    of that module (one added, removed or rewritten) fails the sign-off, also when the list of block names
    stays the same. (Found while fixing UB7: a waived raw splice under a permit deleted the first unnamed
    block and added one at the end, so the names were the same, the edited statement lost its parameter, and
    the sign-off said "ok".) A named block needs no such rule: its name follows its statement.

STATED LIMIT

- The number in `genblk<n>` is the place of the block among the generate constructs of its scope. An edit
  that adds a generate construct in front of it changes the number. Each call reads the names of the design
  as it is at that call.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from hdl_vet import equiv
from hdl_vet.ops import Vet, VetError
from hdl_vet.session import Session
from override_design import Design

LEAF = "module leaf #(parameter int K = 0) (input logic a, output logic y);\n  assign y = a;\nendmodule\n"
BODY = (
    "  if (1) begin : named\n    leaf n (.a(a[0]), .y(y[0]));\n  end\n"
    "  if (1) leaf u (.a(a[1]), .y(y[1]));\n"
    "  for (genvar i = 0; i < 2; i++) begin\n    leaf w (.a(a[2+i]), .y(y[2+i]));\n  end\n"
)


def top(body: str = BODY) -> str:
    return f"module top (input logic [3:0] a, output logic [3:0] y);\n{body}endmodule\n"


@pytest.fixture(autouse=True)
def no_yosys(monkeypatch):
    monkeypatch.setattr(equiv, "available", lambda: False)


def vet_of(tmp_path, text: str) -> tuple[Design, Vet]:
    d = Design(tmp_path / "d", {"leaf": LEAF, "top": text})
    return d, d.vet()


# --- UB1 -------------------------------------------------------------------------------------------


def test_an_instance_in_an_if_without_a_name(tmp_path):
    d, vet = vet_of(tmp_path, top())
    inst = vet.module("top").instance("genblk2.u")
    assert inst.paths == ["top.genblk2.u"], inst.paths
    vet.module("leaf", instances=4).add_port("en", "input")
    inst.connect("en", "1'b0")
    vet.module("top").instance("named.n").connect("en", "1'b0")
    vet.module("top").instance("genblk3.w", copies=2).connect("en", "1'b0")
    result = vet.finish()
    assert result.ok, result.report()
    assert d.text(vet, "top").count(".en(1'b0)") == 3


def test_a_loop_without_a_name_needs_its_copies(tmp_path):
    _d, vet = vet_of(tmp_path, top())
    with pytest.raises(VetError) as caught:
        vet.module("top").instance("genblk3.w").set_param("K", 1, waiver="the reviewer looked at it")
    assert "copies" in str(caught.value), caught.value
    vet.module("top").instance("genblk3.w", copies=2).set_param("K", 1, waiver="the reviewer looked at it")


# --- UB2 -------------------------------------------------------------------------------------------


def test_leading_zeros_when_the_name_is_taken(tmp_path):
    body = "  logic genblk2;\n  assign genblk2 = 1'b0;\n" + BODY
    _d, vet = vet_of(tmp_path, top(body))
    paths = vet.module_paths("leaf")
    assert "top.genblk02.u" in paths, paths
    assert vet.module("top").instance("genblk02.u").paths == ["top.genblk02.u"]
    with pytest.raises(VetError):
        vet.module("top").instance("genblk2.u").connect("a", "a[1]")


# --- UB3 -------------------------------------------------------------------------------------------


def test_the_plain_name_gives_the_name_to_use(tmp_path):
    _d, vet = vet_of(tmp_path, top())
    with pytest.raises(VetError) as caught:
        vet.module("top").instance("u").connect("a", "a[1]")
    message = str(caught.value)
    assert "'genblk2.u'" in message, message
    assert "name the generate block in the source" not in message, message


# --- UB4 -------------------------------------------------------------------------------------------


def test_named_and_unnamed_blocks_nest(tmp_path):
    body = (
        "  if (1) begin\n    if (1) begin : g\n      leaf u (.a(a[0]), .y(y[0]));\n    end\n  end\n"
        "  if (1) begin : h\n    if (1) leaf v (.a(a[1]), .y(y[1]));\n  end\n"
        "  assign y[3:2] = a[3:2];\n"
    )
    _d, vet = vet_of(tmp_path, top(body))
    assert vet.module("top").instance("genblk1.g.u").paths == ["top.genblk1.g.u"]
    assert vet.module("top").instance("h.genblk1.v").paths == ["top.h.genblk1.v"]


# --- UB5 -------------------------------------------------------------------------------------------


@pytest.mark.corpus
def test_a_new_input_of_axi_atop_filter_in_genblk1_of_the_corpus():
    import corpus  # tests/support

    (d,) = [d for d in corpus.designs() if d.id == "demo_ss-flat"]
    built = d.build(Path(__file__).resolve().parents[2] / ".corpus")
    vet = Vet(Session(built.filelist, top=built.top))
    filters = vet.module_paths("axi_atop_filter")
    assert sum(".genblk1.i_atop_filter" in p for p in filters) == 5, filters
    vet.module("axi_atop_filter", instances=len(filters)).add_port("spk_i", "input")
    for host, name in (("axi_err_slv", "genblk1.i_atop_filter"), ("axi_to_axi_lite", "i_axi_atop_filter")):
        owners = vet.module_paths(host)
        copies = (0, 1) if host == "axi_err_slv" else 1  # most copies have ATOPs=0: item (c), decision 26
        vet.module(host, instances=len(owners)).instance(name, copies=copies).connect("spk_i", "1'b0")  # type: ignore[arg-type]
    result = vet.finish()
    assert result.ok, result.report()


# --- UB6, UB7: renumbering in the run --------------------------------------------------------------

TWO_MID = (
    "module mid (input logic a);\n  logic w;\n  assign w = a;\n"
    "  if (1) leaf #(.K(7)) u (.a(a), .y());\n"
    "  for (genvar i = 0; i < 2; i++) leaf u (.a(a), .y());\n"
    "endmodule\n"
)
TWO_TOP = "module top (input logic a);\n  mid u_mid (.a(a));\nendmodule\n"
WHY = "the reviewer looked at it"


def test_a_name_that_the_run_renumbered_is_refused(tmp_path):
    d = Design(tmp_path / "d", {"leaf": LEAF, "mid": TWO_MID, "top": TWO_TOP})
    vet = d.vet()
    vet.module("top").instance("u_mid").allow_changes_below()
    vet.module("mid").insert_text("if (0) begin end", after="w", kind="assign", waiver=WHY)
    for copies in (1, 2):
        with pytest.raises(VetError) as caught:
            vet.module("mid").instance("genblk2.u", copies=copies).set_param("K", 3, waiver=WHY)
        message = str(caught.value)
        assert "genblk1" in message and "genblk2" in message, message


def test_a_renumbering_after_the_edit_fails_the_sign_off(tmp_path):
    mid = TWO_MID.replace("for (genvar i = 0; i < 2; i++) leaf u", "if (1) leaf u")
    d = Design(tmp_path / "d", {"leaf": LEAF, "mid": mid, "top": TWO_TOP})
    vet = d.vet()
    vet.module("top").instance("u_mid").allow_changes_below()
    vet.module("mid").instance("genblk2.u").set_param("K", 7, waiver=WHY)
    vet.session.refresh()
    data = vet.text(d.path("mid"))
    start, end = data.index(b"  if (1) leaf #(.K(7)) u"), data.index(b"endmodule")
    again = b"  if (0) begin end\n  if (1) leaf #(.K(7)) u (.a(a), .y());\n  if (1) leaf u (.a(a), .y());\n"
    vet.splice(d.path("mid"), start, end, again, old=data[start:end], waiver=WHY)
    assert not vet.finish().ok


# --- UB8 -------------------------------------------------------------------------------------------


def test_a_rewrite_that_keeps_the_names_fails_the_sign_off(tmp_path):
    first, second = b"  if (1) leaf #(.K(7)) u (.a(a), .y());\n", b"  if (1) leaf u (.a(a), .y());\n"
    mid = f"module mid (input logic a);\n{first.decode()}{second.decode()}endmodule\n"
    d = Design(tmp_path / "d", {"leaf": LEAF, "mid": mid, "top": TWO_TOP})
    vet = d.vet()
    vet.module("top").instance("u_mid").allow_changes_below()
    vet.module("mid").instance("genblk2.u").set_param("K", 7, waiver=WHY)
    vet.session.refresh()
    data = vet.text(d.path("mid"))
    start, end = data.index(first), data.index(b"endmodule")
    new = second + b"  if (1) leaf #(.K(7)) u (.a(a), .y());\n"  # the edited statement loses K, a new one has it
    vet.splice(d.path("mid"), start, end, new, old=data[start:end], waiver=WHY)
    assert not vet.finish().ok
