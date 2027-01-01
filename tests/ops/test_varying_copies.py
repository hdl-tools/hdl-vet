"""An instance in a generate block whose number of copies differs between the copies of its module
(phase 9, item (c); owner decisions 26 and 27 of 2027-01-01).

`vet.module(m, instances=K).instance("g.u", copies=N)` confirms that the statement elaborates into N
copies under each copy of module `m` (#60 part 1). When `m` has several parameter sets, the number can
differ between its copies: a loop of `N` steps gives 0 copies in `mid #(.N(0))` and 2 in
`mid #(.N(2))`. Every instance edit refused that: "the copies of module mid hold 0 and 2 copies of the
instance". The phase 9 spike measured it on 4 modules of demo_ss (axi_cut, axi_dw_downsizer, lzc, and
through them override_net): it blocked tying a new port in 5 of 20 modules.

RULES

VC1 `copies=` takes a tuple of the distinct numbers of copies, smallest first, when they differ:
    `copies=(0, 2)`. The edit is done only when the tuple is exactly the numbers found. A tuple of one
    number is the same as that number.
VC2 An int when the numbers differ, or a tuple that is not the numbers found, is refused. The message
    starts with the operation and the target, and gives the tuple to pass.
VC3 A tuple must hold ints of 0 or more, at least one that is not 0, each once, smallest first;
    anything else is refused as a wrong argument before the design is looked at.
VC4 `connect`, `disconnect` and `set_param` accept it, with their other rules unchanged. The
    statement is edited once, so every elaborated copy changes.
VC5 A copy of module `m` in which the statement elaborates into no copy is allowed (decision 27).
    The sign-off cannot check the statement there: it is a stated limit.
VC6 In the corpus, a new input of `lzc` tied in every host signs off.

STATED LIMIT

- In a copy of the module where the statement elaborates into no copy, nothing checks the edit, for
  example that a new port is connected there.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from hdl_vet import equiv
from hdl_vet.ops import Vet, VetError
from hdl_vet.session import Session
from override_design import Design

LEAF = "module leaf #(parameter int K = 0) (input logic a, output logic y);\n  assign y = a;\nendmodule\n"
MID = (
    "module mid #(parameter int N = 1) (input logic [1:0] a, output logic [1:0] y);\n"
    "  for (genvar i = 0; i < N; i++) begin : g\n    leaf u (.a(a[i]), .y(y[i]));\n  end\n"
    "  if (N == 0) begin : g_none\n    assign y = a;\n  end\nendmodule\n"
)
TOP = (
    "module top (input logic [1:0] a, output logic [1:0] y, output logic [1:0] z);\n"
    "  mid #(.N(0)) m0 (.a(a), .y(y));\n  mid #(.N(2)) m1 (.a(a), .y(z));\nendmodule\n"
)


@pytest.fixture(autouse=True)
def no_yosys(monkeypatch):
    monkeypatch.setattr(equiv, "available", lambda: False)


@pytest.fixture
def design(tmp_path) -> Design:
    return Design(tmp_path / "d", {"leaf": LEAF, "mid": MID, "top": TOP})


def inst(vet: Vet, copies: object):
    return vet.module("mid", instances=2).instance("g.u", copies=copies)  # type: ignore[arg-type]


# --- VC1, VC4, VC5 ---------------------------------------------------------------------------------


def test_a_new_port_is_tied_with_the_tuple_of_counts(design):
    vet = design.vet()
    vet.module("leaf", instances=2).add_port("en", "input")
    inst(vet, (0, 2)).connect("en", "1'b0")
    result = vet.finish()
    assert result.ok, result.report()
    assert ".en(1'b0)" in design.text(vet, "mid")


def test_set_param_and_disconnect_accept_the_tuple(design, monkeypatch):
    vet = design.vet()
    inst(vet, (0, 2)).set_param("K", 0, waiver="the reviewer looked at it")
    inst(vet, (0, 2)).disconnect("y")
    assert [r.status for r in vet.log][-2:] == ["applied", "applied"], vet.log


def test_a_tuple_of_one_count_is_that_count(tmp_path):
    top = TOP.replace("mid #(.N(0)) m0", "mid #(.N(2)) m0")
    d = Design(tmp_path / "d", {"leaf": LEAF, "mid": MID, "top": top})
    vet = d.vet()
    vet.module("leaf", instances=4).add_port("en", "input")
    vet.module("mid", instances=2).instance("g.u", copies=(2,)).connect("en", "1'b0")  # type: ignore[arg-type]
    assert vet.finish().ok


# --- VC2 -------------------------------------------------------------------------------------------


@pytest.mark.parametrize("copies", [2, 1, (2,), (0, 1), (0, 2, 3)])
def test_a_count_that_is_not_the_counts_found_is_refused(design, copies):
    vet = design.vet()
    vet.module("leaf", instances=2).add_port("en", "input")
    with pytest.raises(VetError) as caught:
        inst(vet, copies).connect("en", "1'b0")
    message = str(caught.value)
    assert message.startswith("connect mid.g.u: "), message
    assert "copies=(0, 2)" in message, message


# --- VC3 -------------------------------------------------------------------------------------------


@pytest.mark.parametrize("copies", [(), (0,), (2, 0), (0, 0, 2), (-1, 2), (0, "2"), (0, 2.0), [0, 2], (True, 2)])
def test_a_wrong_tuple_is_refused_as_an_argument(design, copies):
    vet = design.vet()
    with pytest.raises(VetError) as caught:
        inst(vet, copies)
    assert "copies" in str(caught.value), caught.value


# --- VC6 -------------------------------------------------------------------------------------------


@pytest.mark.corpus
def test_a_new_input_of_lzc_tied_in_every_host_of_the_corpus():
    import corpus  # tests/support

    (d,) = [d for d in corpus.designs() if d.id == "demo_ss-flat"]
    built = d.build(Path(__file__).resolve().parents[2] / ".corpus")
    vet = Vet(Session(built.filelist, top=built.top))
    vet.module("lzc", instances=len(vet.module_paths("lzc"))).add_port("spk_i", "input")
    snap = vet._snap()
    found: dict[tuple[str, str], dict[str, int]] = {}  # (host module, statement name) -> copies per host path
    for p in vet.module_paths("lzc"):
        parts = p.split(".")
        k = next(k for k in range(len(parts) - 1, 0, -1) if ".".join(parts[:k]) in snap)
        parent = ".".join(parts[:k])
        key = (snap[parent].module, re.sub(r"\[\d+\]", "", ".".join(parts[k:])))
        per = found.setdefault(key, {})
        per[parent] = per.get(parent, 0) + 1
    for (host, name), per in found.items():
        owners = vet.module_paths(host)
        counts = tuple(sorted({per.get(o, 0) for o in owners}))
        copies = counts[0] if len(counts) == 1 else counts
        vet.module(host, instances=len(owners)).instance(name, copies=copies).connect("spk_i", "1'b0")
    result = vet.finish()
    assert result.ok, result.report()
