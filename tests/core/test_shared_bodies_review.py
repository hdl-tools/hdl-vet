"""The review of the fix of #269 (tests/core/test_shared_bodies.py).

The review took SB1 to SB7 and the corpus. It found two regressions, and two answers that were
already wrong on `main` and stay so.

RULES

SB8  An instance that slang shares is never an error. The copy is checked against the values of the
     body it is a copy of, as slang compares them: a type parameter given through two typedef names
     of one type (`ta_t` and `tb_t`, both `logic [7:0]`) is the same value. Measured: 560 instances
     of the corpus design demo_ss-flat raised "the driver analysis did not look at it".
SB9  An operation never lets an `AdapterError` of the driver analysis out: it refuses, and the
     message starts with the operation and the module.
SB10 `drivers_of` of a member of an interface instance gives the drivers of that instance only. It
     does not borrow the drivers of a sibling instance (`ifc i0(); ifc i1();`, only `i0.q` written),
     and it does not count one driver twice.

STATED LIMITS (in the manual)

- A question on a member of an interface instance that slang shares with a sibling instance is
  answered from the sibling that slang analysed. An undriven member of the other one is not seen.
- The interface shape of a pin whose interface instance is such a sibling cannot always be told: the
  check then says why, and the result is "error".
"""

from __future__ import annotations

from pathlib import Path

import pytest

from hdl_vet import equiv
from hdl_vet.ops import Vet, VetError
from hdl_vet.session import Session

TYPES = (
    "module q #(parameter type T = logic) (input T d, output T y);\n  assign y = d;\nendmodule\n"
    "module a (input logic [7:0] d, output logic [7:0] y);\n"
    "  typedef logic [7:0] ta_t;\n  q #(.T(ta_t)) u (.d(d), .y(y));\nendmodule\n"
    "module b (input logic [7:0] d, output logic [7:0] y);\n"
    "  typedef logic [7:0] tb_t;\n  q #(.T(tb_t)) u (.d(d), .y(y));\nendmodule\n"
    "module top (input logic [7:0] d, output logic [7:0] y0, output logic [7:0] y1, output logic [7:0] y2);\n"
    "  a x (.d(d), .y(y0));\n  b b0 (.d(d), .y(y1));\n  b b1 (.d(d), .y(y2));\nendmodule\n"
)


def build(tmp_path: Path, text: str) -> Session:
    root = tmp_path / "design"
    (root / "rtl").mkdir(parents=True)
    (root / "rtl" / "all.sv").write_bytes(text.encode())
    (root / "design.f").write_bytes(b"rtl/all.sv\n")
    return Session(root / "design.f", top="top")


# --- SB8 -------------------------------------------------------------------------------------------


def test_a_type_parameter_through_two_typedef_names_is_no_error(tmp_path):
    design = build(tmp_path, TYPES).loaded
    details = design.driver_details("q", "y")
    assert details and all([d.kind for d in ds] == ["assign"] for _w, ds in details), details
    assert design.drivers_in("q", "y")
    assert all(v for v in design.driven_bits([("q", "y")])[("q", "y")].values())
    assert len(design.drivers_of("top.b1.u.y")) == 1


@pytest.mark.corpus
def test_no_instance_of_the_corpus_is_an_error():
    import corpus  # tests/support

    (d,) = [d for d in corpus.designs() if d.id == "demo_ss-flat"]
    built = d.build(Path(__file__).resolve().parents[2] / ".corpus")
    design = Session(built.filelist, top=built.top).loaded
    for module, net in (("delta_counter", "q_o"), ("lzc", "empty_o"), ("spill_register", "valid_o")):
        assert design.driver_details(module, net), module
        assert design.drivers_in(module, net), module


# --- SB9 -------------------------------------------------------------------------------------------


def test_override_net_refuses_and_lets_no_adapter_error_out(tmp_path, monkeypatch):
    monkeypatch.setattr(equiv, "available", lambda: False)
    vet = Vet(build(tmp_path, TYPES))
    q = vet.module("q", instances=3)
    q.add_port("en", "input")
    vet.module("a").instance("u").connect("en", "1'b0")
    vet.module("b", instances=2).instance("u").connect("en", "1'b0")
    try:
        q.override_net("y", "'0", enable="en", waiver="review of #269")
    except VetError as e:
        assert str(e).startswith("override_net q: "), e
    # either refused with the operation's message, or applied; an AdapterError fails the test


# --- SB10 ------------------------------------------------------------------------------------------

IFC = "interface ifc;\n  logic q;\nendinterface\n"


def test_a_sibling_interface_instance_borrows_no_driver(tmp_path):
    text = IFC + (
        "module top (input logic a, output logic y);\n"
        "  ifc i0 ();\n  ifc i1 ();\n  assign i0.q = a;\n  assign y = i0.q;\nendmodule\n"
    )
    design = build(tmp_path, text).loaded
    assert len(design.drivers_of("top.i0.q")) == 1
    assert design.drivers_of("top.i1.q") == []


def test_a_driver_of_an_interface_member_is_counted_once(tmp_path):
    text = IFC + (
        "module mid (ifc p, input logic a);\n  assign p.q = a;\nendmodule\n"
        "module top (input logic a, output logic y, output logic z);\n"
        "  ifc i0 ();\n  ifc i1 ();\n"
        "  mid m0 (.p(i0), .a(a));\n  mid m1 (.p(i1), .a(a));\n"
        "  assign y = i0.q;\n  assign z = i1.q;\nendmodule\n"
    )
    design = build(tmp_path, text).loaded
    assert len(design.drivers_of("top.i0.q")) == 1
    assert len(design.drivers_of("top.i1.q")) == 1
