"""Review of the deep port type check of `Instance.replace_module` (#217).

The first fix read the deep type of a port by looking up the instance's path with slang's
name lookup. That lookup does not find every path that a snapshot names: an ancestor in an
unnamed generate block (`top.genblk1.a.u`) and a name that is an escaped keyword
(`top.module`) are not found. The deep key was then missing on both sides, and the printed
key alone decided, which is the hole of #217.

Rules
    S6  The deep type is read for every instance that a swap compares, wherever it sits.
        Where it cannot be read, the types are not taken as the same.
    S7  An instance under an unnamed generate block or with an escaped keyword name is
        still swapped when its port types are the same at every level.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from hdl_vet.ops import Vet, VetError
from hdl_vet.session import Session


def design(tmp_path: Path, files: dict[str, str]) -> Vet:
    root = tmp_path / "d"
    root.mkdir()
    for name, text in files.items():
        (root / name).write_bytes(text.encode())
    (root / "d.f").write_bytes("".join(f"{n}\n" for n in files).encode())
    return Vet(Session(root / "d.f", top="top"))


def side(base: str, name: str) -> str:
    """A struct of one `logic` and one member of type `i_t`: four-state as a whole on both sides."""
    return (
        f"typedef {base} [1:0] i_t;\ntypedef struct packed {{logic a; i_t m;}} s_t;\n"
        f"module {name} (input s_t d, output s_t q);\n  assign q = d;\nendmodule\n"
    )


MID = "module mid (input s_t d, output s_t q);\n  old_m u (.d(d), .q(q));\nendmodule\n"
PLACES = {
    # (the rest of the old file, the module that holds the instance, the instance name)
    "unnamed-generate-above": (
        MID + "module top (input s_t d, output s_t q);\n  if (1) begin\n    mid a (.d(d), .q(q));\n  end\nendmodule\n",
        "mid",
        "u",
    ),
    "case-generate-above": (
        MID + "module top (input s_t d, output s_t q);\n  case (1)\n    1: begin\n      mid a (.d(d), .q(q));\n"
        "    end\n  endcase\nendmodule\n",
        "mid",
        "u",
    ),
    "keyword-instance": (
        "module top (input s_t d, output s_t q);\n  old_m \\module  (.d(d), .q(q));\nendmodule\n",
        "top",
        "module",
    ),
    "keyword-ancestor": (
        MID + "module top (input s_t d, output s_t q);\n  mid \\if  (.d(d), .q(q));\nendmodule\n",
        "mid",
        "u",
    ),
}


@pytest.mark.parametrize("place", list(PLACES))
def test_a_difference_inside_is_refused_wherever_the_instance_is(tmp_path, place):
    """S6."""
    rest, module, name = PLACES[place]
    vet = design(tmp_path, {"old.sv": side("logic", "old_m") + rest, "new.sv": side("bit", "new_m")})
    with pytest.raises(VetError, match=r"^replace_module "):
        vet.module(module).instance(name).replace_module("new_m")
    assert vet.log == []


@pytest.mark.parametrize("place", list(PLACES))
def test_the_same_type_is_swapped_wherever_the_instance_is(tmp_path, place):
    """S7."""
    rest, module, name = PLACES[place]
    vet = design(tmp_path, {"old.sv": side("logic", "old_m") + rest, "new.sv": side("logic", "new_m")})
    vet.module(module).instance(name).replace_module("new_m")
    r = vet.finish()
    assert r.ok, r.report()
