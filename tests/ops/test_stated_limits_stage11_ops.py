"""Stated limits of the sign-off that had no test (#106, stage 11).

Each test pins one item of the chapter on limits that was `open`. A test that fails means that the
limit is gone or is stated wrongly, and the chapter has to change with it.

U4  A child with a waived raw splice under a parent that is marked itself: hdl-vet compares the parent
    with the child inside, so the waived change of the child shows in the record of the parent. A
    waiver on the splice of the parent too lets the run pass (item "A child with a waived raw
    splice").
U5  A module that only carries an enable has no comparison: a punched enable through `core` to an
    override in `timer` gives a record for `timer` only, and the sign-off trusts the connections of
    `core` (item "A module that only carries an enable").
"""

from __future__ import annotations

import pytest

from override_design import Design, needs_yosys, records

pytestmark = [pytest.mark.equiv]

WHY = "the timer is checked in its own bench"
CHILD = (b"assign irq_o = &count_o;", b"assign irq_o = ~&count_o;")
PARENT = (b"assign rst_o    = rst_sync_n;", b"assign rst_o    = (rst_sync_n);")


@needs_yosys
@pytest.mark.parametrize(("parent_waiver", "core"), [(None, "refuted"), (WHY, "waived")], ids=["plain", "waived"])
def test_a_waived_change_of_a_child_shows_in_the_record_of_its_parent(tmp_path, parent_waiver, core):
    design = Design(tmp_path / "d")
    vet = design.vet()
    design.replace(vet, "timer", *CHILD, waiver=WHY)
    design.replace(vet, "core", *PARENT, waiver=parent_waiver)
    result = vet.finish()
    status = {r.module: r.status for r in result.equivalence}
    assert status == {"timer": "waived", "core": core}, result.report()
    assert result.ok == (core == "waived"), result.report()
    if parent_waiver is None:
        (record,) = [r for r in result.equivalence if r.module == "core"]
        assert "u_timer.irq_o" in record.detail, record  # the change of the child, seen from inside


@needs_yosys
def test_the_splice_of_the_parent_alone_is_proved(tmp_path):
    """The other side: without the change of the child, the same splice of the parent is proved."""
    design = Design(tmp_path / "d")
    vet = design.vet()
    design.replace(vet, "core", *PARENT)
    result = vet.finish()
    assert {r.module: r.status for r in result.equivalence} == {"core": "proved"}, result.report()


@needs_yosys
def test_a_module_that_only_carries_an_enable_has_no_comparison(tmp_path):
    design = Design(tmp_path / "d")
    vet = design.vet()
    vet.punch_port("test_en_i", "input", to="top.u_core.u_timer")
    vet.module("timer").override_net("irq_o", "1'b0", enable="test_en_i")
    result = vet.finish()
    assert records(result) == [("timer", "proved")], result.report()
    assert {(e.module, e.status) for e in result.enables} == {("core", "carried"), ("top", "carried")}
    assert result.ok, result.report()
