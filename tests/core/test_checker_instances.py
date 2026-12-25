"""A checker that holds an instance is refused before slang elaborates it (#61).

pyslang 12.1.0 dies with an access violation while it elaborates a checker that holds a module instance, when a
`bind` is in the design as well. Measured on 2026-12-24: 12.2.0 and 12.3.0, the latest release, die the same way.
They also die on a checker instance inside a checker that names a checker not visible from there: a package checker
with no import, a checker of another file. A rule over names cannot see visibility. The owner decided on 2026-12-25
to refuse every instance inside a checker. The `bind` is not needed for the refusal: hdl-vet adds a `bind` of its
own when it probes the width of a value, so a design with such an instance alone would die at the first probe.

CK1 Loading a design is refused with an `AdapterError` when a checker declaration, also in a generate block of it,
    holds an instance of any kind: a module, an interface, a program, a primitive or a checker. The message names
    the file, the checker and the type. With a `bind` in the design or without one, the process does not die.
CK2 A checker that holds no instance loads, also with a `bind` in the design. So does a checker instance in a
    module.
CK3 An operation that would bring such a checker into the design is refused with a message that starts with the
    operation, and the design is left as it was.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from checkerkit import BAD, BIND, LEAF, TOP, load_in_child, refused, run


def test_a_module_in_a_checker_with_a_bind_is_refused(tmp_path):
    """CK1: the combination that kills slang."""
    refused(load_in_child(tmp_path, LEAF + BAD + TOP.replace("endmodule", BIND + "endmodule")), "d.sv", "chk", "leaf")


def test_a_module_in_a_checker_without_a_bind_is_refused(tmp_path):
    """CK1: a probe of hdl-vet would add the bind."""
    refused(load_in_child(tmp_path, LEAF + BAD + TOP), "d.sv", "chk", "leaf")


def test_a_bind_of_the_checker_is_refused(tmp_path):
    """CK1: the checker reaches the design through a bind."""
    top = "module top (input logic x);\n  bind top chk c0 (x);\nendmodule\n"
    refused(load_in_child(tmp_path, LEAF + BAD + top), "d.sv", "chk", "leaf")


def test_a_module_in_a_generate_block_of_a_checker_is_refused(tmp_path):
    """CK1."""
    bad = "checker chk (logic v);\n  if (1) begin : g\n    leaf u_leaf (.a(v), .b());\n  end\nendchecker\n"
    refused(load_in_child(tmp_path, LEAF + bad + TOP + BIND), "d.sv", "chk", "leaf")


@pytest.mark.parametrize(
    "inner",
    ["c2 u_c2 (v);", "p::c3 u_c3 (v);", "c3 u_c3 (v);", "other_file_chk u_o (v);"],
    ids=["checker", "scoped", "not_imported", "unknown"],
)
def test_a_checker_in_a_checker_is_refused(tmp_path, inner):
    """CK1: the last two are the cases that kill slang even as checkers."""
    text = (
        LEAF
        + "package p;\n  checker c3 (logic v);\n    assert final (v);\n  endchecker\nendpackage\n"
        + "checker c2 (logic v);\n  assert final (v);\nendchecker\n"
        + f"checker chk (logic v);\n  {inner}\nendchecker\n"
        + TOP.replace("endmodule", BIND + "endmodule")
    )
    refused(load_in_child(tmp_path, text), "d.sv", "chk", inner.split()[0].split("::")[-1])


def test_a_gate_in_a_checker_is_refused(tmp_path):
    """CK1: a built-in gate is an instance too."""
    bad = "checker chk (logic v);\n  wire w;\n  and g0 (w, v, v);\nendchecker\n"
    refused(load_in_child(tmp_path, LEAF + bad + TOP.replace("endmodule", BIND + "endmodule")), "d.sv", "chk", "and")


@pytest.mark.parametrize("block", ["always @(v) c2 u_c2 (v);", "initial p::c3 u_c3 (v);"], ids=["always", "initial"])
def test_a_procedural_checker_instance_is_refused(tmp_path, block):
    """CK1: an instance in a procedural block of the checker."""
    text = (
        LEAF
        + "package p;\n  checker c3 (logic v);\n    assert final (v);\n  endchecker\nendpackage\n"
        + "checker c2 (logic v);\n  assert final (v);\nendchecker\n"
        + f"checker chk (logic v);\n  {block}\nendchecker\n"
        + TOP.replace("endmodule", BIND + "endmodule")
    )
    refused(load_in_child(tmp_path, text), "d.sv", "chk")


def test_a_checker_with_no_instance_loads(tmp_path):
    """CK2: with a bind, and a checker instance in a module."""
    text = (
        LEAF
        + "checker chk (logic v);\n  assert final (v);\nendchecker\n"
        + TOP.replace("endmodule", BIND + "endmodule")
    )
    result = load_in_child(tmp_path, text)
    assert result.returncode == 0, (result.returncode, result.stderr[-2000:])
    assert result.stdout.strip() == "LOADED", result.stdout


def test_add_file_refuses_a_checker_that_instantiates_a_module(tmp_path):
    """CK3: the added file is refused, and the design keeps its files."""
    (tmp_path / "chk.sv").write_text(BAD, encoding="utf-8")
    support = str(Path(__file__).parents[1] / "support")
    top = "module top (input logic x);\nendmodule\n" + BIND
    code = (
        f"import sys\nsys.path.insert(0, {support!r})\n"
        "from pathlib import Path\nfrom hdl_vet.ops import VetError\nfrom override_design import Design\n"
        f"root = Path({str(tmp_path)!r})\n"
        f"d = Design(root / 'd', {{'top': {top!r}, 'leaf': {LEAF!r}}})\n"
        "vet = d.vet()\n"
        "try:\n    vet.add_file(root / 'chk.sv')\n"
        "except VetError as e:\n    print('REFUSED', e)\n    print('CHANGED', sorted(d.changed(vet)))\n"
        "else:\n    print('ACCEPTED')\n"
    )
    result = run(code)
    refused(result, "chk", "leaf")
    assert "REFUSED add_file chk.sv: " in result.stdout, result.stdout
    assert "CHANGED []" in result.stdout, result.stdout
