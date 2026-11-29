"""The order of the wires that one run adds (issue #170).

`Module.add_wire` writes the declaration on the first line behind the header of the module. Two
calls with nothing between them are written in the order of the calls. But when the design was
loaded again between the two calls, the second declaration went on the first line again, above
the first one. A load happens for many reasons that a script does not see: another operation that
needs the drivers (`add_assign`), `Session.refresh`, and `Vet.save` with `Vet.restore`. Measured
on `main` at 9856206 for three calls `fz_a`, `fz_b`, `fz_c`:

    nothing between            fz_a fz_b fz_c
    a refresh after the first  fz_b fz_c fz_a
    a save and restore after each call   fz_c fz_b fz_a

So a session that was saved and restored did not write the tree that one run writes. The fuzzing
of issue #44 found it with seed 12.

RULES

J1  The declarations that the calls of `add_wire` of one session add to a module stand in the
    order of the calls, as one block on the lines behind the header, whatever lies between the
    calls: nothing, a load of the design, another operation, a check, a save and a restore.
J2  So a session that is saved and restored between any two calls writes the same text as the
    one run does.
J3  A wire that the run added and then removed again leaves no gap that changes the order of the
    others.
J4  `add_port` and `add_param` already keep the order of the calls. They are pinned here too.

STATED LIMITS

- The order holds for the wires of one session. A second run of a script on a tree that already
  has some of the wires skips those, and writes the new ones on the first lines behind the header.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from hdl_vet import equiv
from hdl_vet.ops import Vet
from override_design import CORE, Design

NAMES = ["fz_a", "fz_b", "fz_c"]


@pytest.fixture(autouse=True)
def no_yosys(monkeypatch):
    monkeypatch.setattr(equiv, "available", lambda: False)


@pytest.fixture
def design(tmp_path: Path) -> Design:
    return Design(tmp_path / "design")


def nothing(vet: Vet, tmp_path: Path) -> Vet:
    return vet


def a_refresh(vet: Vet, tmp_path: Path) -> Vet:
    vet.session.refresh()
    return vet


def a_check(vet: Vet, tmp_path: Path) -> Vet:
    vet.check()
    return vet


def an_assign(vet: Vet, tmp_path: Path) -> Vet:
    count = sum(1 for record in vet.log if record.op == "add_assign")
    vet.module("core").add_wire(f"fz_x{count}")
    vet.module("core").add_assign(f"fz_x{count}", "1'b0")
    return vet


def a_wire_elsewhere(vet: Vet, tmp_path: Path) -> Vet:
    count = sum(1 for record in vet.log if record.target == "top")
    vet.module("top").add_wire(f"fz_t{count}")
    return vet


def a_save(vet: Vet, tmp_path: Path) -> Vet:
    vet.save(tmp_path / "saved.vet")
    return Vet.restore(tmp_path / "saved.vet")


BETWEEN = [nothing, a_refresh, a_check, an_assign, a_wire_elsewhere, a_save]
ADD = {
    "add_wire": lambda module, name: module.add_wire(name),
    "add_port": lambda module, name: module.add_port(name, "input"),
    "add_param": lambda module, name: module.add_param(name.upper(), 1),
}


def text_after(design: Design, tmp_path: Path, op: str, between) -> str:
    vet = design.vet()
    for name in NAMES:
        ADD[op](vet.module("core"), name)
        vet = between(vet, tmp_path)
    return design.text(vet, "core")


def order(text: str) -> list[str]:
    lowered = text.lower()
    return sorted(NAMES, key=lowered.index)


# --- J1, J2, J4 -------------------------------------------------------------------------------------


@pytest.mark.parametrize("between", BETWEEN, ids=lambda f: f.__name__)
@pytest.mark.parametrize("op", ADD)
def test_the_additions_stand_in_the_order_of_the_calls(design, tmp_path, op, between):
    assert order(text_after(design, tmp_path, op, between)) == NAMES


@pytest.mark.parametrize("between", [a_refresh, a_check, a_save], ids=lambda f: f.__name__)
def test_the_text_is_the_one_of_a_run_with_nothing_between(tmp_path, between):
    plain = text_after(Design(tmp_path / "one"), tmp_path, "add_wire", nothing)
    assert text_after(Design(tmp_path / "two"), tmp_path, "add_wire", between) == plain


def test_the_wires_are_one_block_behind_the_header(design, tmp_path):
    text = text_after(design, tmp_path, "add_wire", a_save)
    block = "".join(f"  logic {name};\n" for name in NAMES)
    assert ");\n" + block + "  logic       rst_sync_n;\n" in text
    assert text.replace(block, "") == CORE


# --- J3 ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("between", [nothing, a_refresh, a_save], ids=lambda f: f.__name__)
def test_a_wire_that_is_removed_again_leaves_the_order_of_the_others(design, tmp_path, between):
    vet = design.vet()
    for name in ("fz_a", "fz_gone", "fz_b"):
        vet.module("core").add_wire(name)
        vet = between(vet, tmp_path)
    vet.module("core").remove_wire("fz_gone")
    vet = between(vet, tmp_path)
    vet.module("core").add_wire("fz_c")
    text = design.text(vet, "core")
    assert "fz_gone" not in text
    assert order(text) == NAMES
    assert vet.finish().ok
