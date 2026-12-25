"""Findings of the review of #61 (2026-12-24).

CK4 An instance in a checker is refused when its type is the name of a module, an interface, a program or a
    primitive that the design declares, also when a checker of that name is declared somewhere else. Found: with
    `package p; checker leaf ...` in the design, `leaf u_leaf (...)` in a checker passed the scan, it named the
    module `leaf`, and slang died. This over-refuses a design whose checker has the name of a module.
CK5 A scoped checker instance written with a comment, a line break or an escaped name after `::` is refused too,
    by CK1: `p:: /*c*/ c3`, `p:: // c` with a new line, `p::\\c3 `.
CK6 The scan of a syntax tree is done once: a load that reuses the tree of an earlier load of the session does
    not scan it again. The scan of a tree starts with `api._declarations(tree.root)`; the test counts those calls.

A review on 2026-12-25 of the refusal of every instance in a checker found one more route:

CK7 `insert_text` that would bring a checker with an instance into a file is refused at once, with a message that
    starts with `insert_text <module>: `, and nothing is queued. Found: the text was taken, and every later operation
    then failed with a bare `AdapterError` that named no operation. The check is on the whole file after the
    insert, so a text that closes the module and opens a checker is refused too.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from checkerkit import BIND, LEAF, TOP, load_in_child, refused, run

USE = "checker chk (logic v);\n  leaf u_leaf (.a(v), .b());\nendchecker\n"
TOP_BIND = TOP.replace("endmodule", BIND + "endmodule")


@pytest.mark.parametrize(
    "other",
    [
        "package p;\n  checker leaf (logic v);\n  endchecker\nendpackage\n",
        "module other;\n  checker leaf (logic v);\n  endchecker\nendmodule\n",
        "checker sib (logic v);\n  checker leaf (logic w);\n  endchecker\nendchecker\n",
    ],
    ids=["package", "module", "checker"],
)
def test_a_checker_of_the_same_name_elsewhere_lets_no_module_through(tmp_path, other):
    """CK4."""
    refused(load_in_child(tmp_path, LEAF + other + USE + TOP_BIND), "d.sv", "chk", "leaf")


def test_a_primitive_in_a_checker_with_a_checker_of_its_name_is_refused(tmp_path):
    """CK4: a user-defined primitive."""
    udp = "primitive u1 (output o, input i);\n  table\n    0 : 0;\n    1 : 1;\n  endtable\nendprimitive\n"
    text = (
        LEAF
        + udp
        + "package p;\n  checker u1 (logic v);\n  endchecker\nendpackage\n"
        + "checker chk (logic v);\n  wire w;\n  u1 g (w, v);\nendchecker\n"
        + TOP_BIND
    )
    refused(load_in_child(tmp_path, text), "d.sv", "chk", "u1")


@pytest.mark.parametrize("use", ["p:: /*c*/ c3 u_c3 (v);", "p:: // c\n  c3 u_c3 (v);", "p::\\c3  u_c3 (v);"])
def test_a_scoped_checker_name_is_refused(tmp_path, use):
    """CK5."""
    text = (
        LEAF
        + "package p;\n  checker c3 (logic v);\n    assert final (v);\n  endchecker\nendpackage\n"
        + f"checker chk (logic v);\n  {use}\nendchecker\n"
        + TOP_BIND
    )
    refused(load_in_child(tmp_path, text), "d.sv", "chk")


def test_a_reused_tree_is_not_scanned_again(tmp_path, monkeypatch):
    """CK6."""
    from hdl_vet import slang_adapter
    from hdl_vet.slang_adapter import api

    (tmp_path / "a.sv").write_text(LEAF, encoding="utf-8")
    (tmp_path / "b.sv").write_text("module top (input logic x);\nendmodule\n", encoding="utf-8")
    (tmp_path / "d.f").write_text("a.sv\nb.sv\n", encoding="utf-8")
    cache = slang_adapter.LoadCache()
    slang_adapter.load(tmp_path / "d.f", top="top", cache=cache)
    scanned: list[object] = []
    real = api._declarations
    monkeypatch.setattr(api, "_declarations", lambda root: scanned.append(root) or real(root))
    slang_adapter.load(
        tmp_path / "d.f",
        top="top",
        cache=cache,
        overrides={(tmp_path / "b.sv").resolve(): b"module top (input logic x);\n  logic y;\nendmodule\n"},
    )
    assert len(scanned) == 1, scanned  # only the changed file b.sv


@pytest.mark.parametrize(
    "text",
    [
        "checker bad (logic v);\n  leaf u (.a(v), .b());\nendchecker\nbad b0 (x);",
        "endmodule\nchecker bad (logic v);\n  leaf u (.a(v), .b());\nendchecker\nmodule zz;",
    ],
    ids=["inside", "split"],
)
def test_insert_text_refuses_a_checker_with_an_instance(tmp_path, text):
    """CK7: in a child process, as the other checker tests."""
    support = str(Path(__file__).parents[1] / "support")
    top = "module top (input logic x);\nendmodule\n"
    code = (
        f"import sys\nsys.path.insert(0, {support!r})\n"
        "from pathlib import Path\nfrom hdl_vet.ops import VetError\nfrom override_design import Design\n"
        f"d = Design(Path({str(tmp_path)!r}) / 'd', {{'top': {top!r}, 'leaf': {LEAF!r}}})\n"
        "vet = d.vet()\n"
        f"try:\n    vet.module('top').insert_text({text!r}, before='endmodule', waiver='a test')\n"
        "except VetError as e:\n    print('REFUSED', e)\nelse:\n    print('ACCEPTED')\n"
        "vet.module('top').add_port('p_i', 'input')\nprint('CHANGED', sorted(d.changed(vet)))\n"
    )
    result = run(code)
    assert result.returncode == 0, (result.returncode, result.stderr[-2000:])
    assert "REFUSED insert_text top: " in result.stdout and "bad" in result.stdout, result.stdout
    assert "CHANGED ['top']" in result.stdout, result.stdout
