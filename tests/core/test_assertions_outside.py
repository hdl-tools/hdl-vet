"""Which assertions belong to no module (#263), in the reading of `hdl_vet.slang_adapter.assertions`.

AA6 An assertion counts as outside every module (the key "") only when no module declaration holds it: one of a
    package, an interface or the file level. An assertion written in a module counts for that module alone, also
    when the design has many modules and files. The reading gives the same answer every time. Found in the
    review: the nodes of the modules were told apart by their `id`, which is free again when a wrapper dies, so
    the group "" held the nodes of the modules and could miss one of a package.
"""

from __future__ import annotations

from hdl_vet.filelist import Filelist
from hdl_vet.slang_adapter import load
from hdl_vet.slang_adapter.assertions import acting_assertions

WRITES = "  logic h;\n  always_comb assert (a) else h = 1'b1;\n"
PACKAGE = (
    "package pk;\n  function automatic void f(logic a);\n    static logic h;\n"
    "    assert (a) else h = 1'b1;\n  endfunction\nendpackage\n"
)


def module(name: str, body: str = "  assign y = a;\n") -> str:
    return f"module {name} (input logic a, output logic y);\n{body}endmodule\n"


def acting(tmp_path, *texts: str) -> dict[str, int]:
    files = []
    for number, text in enumerate(texts):
        files.append(tmp_path / f"f{number}.sv")
        files[-1].write_text(text, encoding="utf-8")
    found = acting_assertions(load(Filelist(files, [], {}, tmp_path), None))
    return {name: line for name, (_, line) in found.items()}


def test_an_assertion_of_a_module_is_not_outside(tmp_path):
    """AA6."""
    others = "".join(module(f"m{i}") for i in range(5))
    for _ in range(5):
        assert acting(tmp_path, others, module("one", WRITES), module("last")) == {"one": 3}


def test_an_assertion_of_a_package_is_outside(tmp_path):
    """AA6: beside modules, in one file and in a file of its own."""
    modules = "".join(module(f"m{i}") for i in range(5))
    for _ in range(5):
        assert acting(tmp_path, PACKAGE + modules) == {"": 4}
        assert acting(tmp_path, modules, PACKAGE) == {"": 4}


def test_a_member_call_is_not_a_sequence(tmp_path):
    """AA9 (in the review file of #263): `first` is a sequence and a method of the array; the call writes `k`."""
    body = "  int aa[int];\n  int k;\n  sequence first;\n    a;\n  endsequence\n  always_comb assert (aa.first(k));\n"
    assert acting(tmp_path, module("one", body)) == {"one": 7}
