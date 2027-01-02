"""The new line goes after a statement only when the rest of its line is blanks and comments.

`override_net` and `insert_cell_on_net` write the declaration of the kept signal on the line after the
declaration of the net, and the new assign or cell on the line after the last driver. A review of item (g)
found that when the rest of that line opens a block comment, the new line is inside the comment. The net is
then left undriven; the sign-off fails, so it was no wrong "ok", but the operation accepted a broken edit.
When the rest of the line holds code, such as `endmodule`, the compile check refused it with a message that
did not start with the operation and the module.

RULES

LA1 The rest of the line after the statement, where the new line follows, must be blanks and comments that
    end on that line. Otherwise the operation is refused when called, with a VetError that starts with
    "override_net <module>: " (or "insert_cell_on_net <module>: ") and names the net, and nothing queued.
    This holds for the line of the last driver and for the line of the declaration of the net.
LA2 A line comment or a block comment that closes on the line is no reason to refuse: the new line follows.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from hdl_vet import equiv
from hdl_vet.ops import Vet, VetError
from hdl_vet.session import Session

WHY = "the reviewer looked at it"
ISO = (
    "module iso (input logic [3:0] d_i, input logic en_i, output logic [3:0] q_o);\n"
    "  assign q_o = en_i ? 4'h0 : d_i;\nendmodule\n"
)
PORTS = "input logic [1:0] b, output logic [3:0] q_o"


def vet_of(tmp_path: Path, body: str) -> tuple[Vet, Path]:
    root = tmp_path / "design"
    (root / "rtl").mkdir(parents=True)
    files = {"iso": ISO, "m": f"module m ({PORTS});\n{body}endmodule\n"}
    for name, text in files.items():
        (root / "rtl" / f"{name}.sv").write_bytes(text.encode())
    (root / "design.f").write_bytes("".join(f"rtl/{n}.sv\n" for n in files).encode())
    return Vet(Session(root / "design.f", top="m")), root / "rtl" / "m.sv"


@pytest.fixture
def no_yosys(monkeypatch):
    monkeypatch.setattr(equiv, "available", lambda: False)


def text(vet: Vet, path: Path) -> str:
    vet.session.refresh()
    return vet.text(path).decode()


def override(vet: Vet, net: str) -> None:
    m = vet.module("m")
    m.add_port("test_en_i", "input")
    m.override_net(net, "'0", enable="test_en_i", waiver=WHY)


def insert(vet: Vet, net: str) -> None:
    m = vet.module("m")
    m.add_port("test_en_i", "input")
    m.insert_cell_on_net(
        net, "iso", name="u_iso", data_in="d_i", data_out="q_o", enable_pin="en_i", enable="test_en_i", waiver=WHY
    )


OPS = {"override_net": override, "insert_cell_on_net": insert}

# --- LA1 -------------------------------------------------------------------------------------------

REFUSED = {
    "the driver line opens a block comment": ("q_o", "  assign q_o = {b, ~b}; /* a comment\n     that goes on */\n"),
    "the driver line holds code": ("q_o", "  assign q_o = {b, ~b}; "),
    "the declaration line opens a block comment": (
        "w",
        "  logic [3:0] w; /* a comment\n     that goes on */\n  assign w = {b, ~b};\n  assign q_o = w;\n",
    ),
}


@pytest.mark.parametrize("op", OPS, ids=list(OPS))
@pytest.mark.parametrize(("net", "body"), REFUSED.values(), ids=list(REFUSED))
def test_a_line_that_goes_on_is_refused(tmp_path, no_yosys, op, net, body):
    vet, path = vet_of(tmp_path, body)
    vet.module("m").add_port("test_en_i", "input")
    before = text(vet, path)
    with pytest.raises(VetError) as caught:
        OPS[op](vet, net)
    message = str(caught.value)
    assert message.startswith(f"{op} m: ") and net in message, message
    assert text(vet, path) == before


# --- LA2 -------------------------------------------------------------------------------------------

ACCEPTED = {
    "a line comment": "  assign q_o = {b, ~b}; // the value\n",
    "a closed block comment": "  assign q_o = {b, ~b}; /* the value */\n",
    "a closed block comment then a line comment": "  assign q_o = {b, ~b}; /* a */ // b\n",
}


@pytest.mark.parametrize("body", ACCEPTED.values(), ids=list(ACCEPTED))
def test_a_comment_that_ends_on_the_line_is_accepted(tmp_path, no_yosys, body):
    vet, path = vet_of(tmp_path, body)
    override(vet, "q_o")
    t = text(vet, path)
    assert re.search(r"\n  assign q_o = test_en_i \? '0 : q_o_pre;\n", t), t
