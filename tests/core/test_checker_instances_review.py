"""Findings of the review of #61 (2026-12-24).

CK4 An instance in a checker is refused when its type is the name of a module, an interface, a program or a
    primitive that the design declares, also when a checker of that name is declared somewhere else. Found: with
    `package p; checker leaf ...` in the design, `leaf u_leaf (...)` in a checker passed the scan, it named the
    module `leaf`, and slang died. This over-refuses a design whose checker has the name of a module.
CK5 The type of a scoped checker instance is read from the name token of the syntax, so a comment, a line break
    or an escaped name after `::` loads: `p:: /*c*/ c3`, `p:: // c` with a new line, `p::\\c3 `.
CK6 The scan of a syntax tree is done once: a load that reuses the tree of an earlier load of the session does
    not scan it again. The scan of a tree starts with `api._declarations(tree.root)`; the test counts those calls.
"""

from __future__ import annotations

import pytest

from checkerkit import BIND, LEAF, TOP, load_in_child, refused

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
def test_a_scoped_checker_name_is_read_from_the_syntax(tmp_path, use):
    """CK5."""
    text = (
        LEAF
        + "package p;\n  checker c3 (logic v);\n    assert final (v);\n  endchecker\nendpackage\n"
        + f"checker chk (logic v);\n  {use}\nendchecker\n"
        + TOP_BIND
    )
    result = load_in_child(tmp_path, text)
    assert result.returncode == 0, (result.returncode, result.stderr[-2000:])
    assert result.stdout.strip() == "LOADED", result.stdout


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
