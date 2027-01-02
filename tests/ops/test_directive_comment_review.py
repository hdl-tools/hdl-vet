"""Findings of the review of DC1 to DC5 (tests/ops/test_directive_comment.py).

RULES

DC6 Whether slang and Yosys read a comment as a directive depends on the blanks in it: a line end, a no-break
    space, a vertical tab or a form feed between `synopsys` and `translate_off` makes it an ordinary comment.
    So a splice that changes such a blank in a tool directive is a change (DC2). Only runs of spaces and tabs
    count as the same. (Found by the review: all blanks were folded into one space, and a splice that joined
    `/* synopsys` and `translate_off */` onto one line signed off "ok" with no comparison, while Yosys no longer
    read the assignment after it.)
DC7 An operation that writes a text argument into the source as a type, a width or a value (`add_wire`,
    `add_port`, `add_param`) refuses a text that holds a tool directive (DC1). The message starts with the
    operation and the module and names the argument. An ordinary comment is not refused by this rule. (Found by
    the review: `add_wire("w", type="/* synopsys translate_off */ logic")` signed off "ok", and Yosys no longer
    read the assignment after it.)

STATED LIMIT

- The comparison reads the design as Yosys does. A directive that Yosys ignores, such as
  `// synopsys full_case`, is compared and can be "proved", although another synthesis tool reads it.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from hdl_vet import equiv
from hdl_vet.ops import Vet, VetError
from hdl_vet.session import Session

needs_yosys = pytest.mark.skipif(not equiv.available(), reason="Yosys (hdl-vet[equiv]) is not installed")
BODY = "  assign y = a;\n  // synopsys translate_on\n"


def vet_of(tmp_path: Path, body: str = BODY) -> tuple[Vet, Path]:
    root = tmp_path / "design"
    (root / "rtl").mkdir(parents=True)
    path = root / "rtl" / "top.sv"
    path.write_bytes(f"module top (input logic a, output logic y);\n{body}endmodule\n".encode())
    (root / "design.f").write_bytes(b"rtl/top.sv\n")
    return Vet(Session(root / "design.f", top="top")), path


def splice(vet: Vet, path: Path, old: str, new: str) -> None:
    before, after = old.encode(), new.encode()
    at = vet.text(path).index(before)
    vet.splice(path, at, at + len(before), after, old=before)


@pytest.fixture
def no_yosys(monkeypatch):
    monkeypatch.setattr(equiv, "available", lambda: False)


# --- DC6 -------------------------------------------------------------------------------------------

BLANKS = [
    ("/* synopsys\n   translate_off */", "/* synopsys translate_off */"),
    ("/* synopsys translate_off */", "/* synopsys\n   translate_off */"),
    ("// synopsys\u00a0translate_off", "// synopsys translate_off"),
    ("// synopsys\x0btranslate_off", "// synopsys translate_off"),
    ("// synopsys\x0ctranslate_off", "// synopsys translate_off"),
]


@pytest.mark.parametrize(("old", "new"), BLANKS)
def test_a_changed_blank_in_a_directive_is_refused(tmp_path, no_yosys, old, new):
    vet, path = vet_of(tmp_path, f"  {old}\n" + BODY)
    with pytest.raises(VetError) as caught:
        splice(vet, path, old, new)
    assert str(caught.value).startswith("splice top.sv: the equivalence check needs Yosys"), caught.value


@pytest.mark.parametrize("new", ["//  synopsys\ttranslate_off", "// synopsys   translate_off"])
def test_spaces_and_tabs_in_a_directive_need_nothing(tmp_path, no_yosys, new):
    vet, path = vet_of(tmp_path, "  // synopsys translate_off\n" + BODY)
    splice(vet, path, "// synopsys translate_off", new)
    result = vet.finish()
    assert result.ok, result.report()
    assert result.equivalence == [] and result.outside == [], result.report()


@needs_yosys
@pytest.mark.equiv
def test_a_directive_joined_onto_one_line_is_compared(tmp_path):
    vet, path = vet_of(tmp_path, "  /* synopsys\n   translate_off */\n" + BODY)
    splice(vet, path, "/* synopsys\n   translate_off */", "/* synopsys translate_off */")
    result = vet.finish()
    assert [r.module for r in result.equivalence] == ["top"], result.report()
    assert not result.ok and result.equivalence[0].status != "proved", result.report()


# --- DC7 -------------------------------------------------------------------------------------------

DIRECTIVE = "/* synopsys translate_off */"
CALLS = [
    ("add_wire", "type", lambda m: m.add_wire("w", type=f"{DIRECTIVE} logic")),
    ("add_wire", "width", lambda m: m.add_wire("w", width=f"[0:0] {DIRECTIVE}")),
    ("add_port", "type", lambda m: m.add_port("p", "input", type=f"{DIRECTIVE} logic")),
    ("add_param", "default", lambda m: m.add_param("P", f"1 {DIRECTIVE}")),
    ("add_param", "type", lambda m: m.add_param("P", 1, type=f"int {DIRECTIVE}")),
]


@pytest.mark.parametrize(("op", "arg", "call"), CALLS, ids=[f"{c[0]}-{c[1]}" for c in CALLS])
def test_an_argument_with_a_directive_is_refused(tmp_path, op, arg, call):
    vet, _ = vet_of(tmp_path)
    with pytest.raises(VetError) as caught:
        call(vet.module("top"))
    message = str(caught.value)
    assert message.startswith(f"{op} top: "), message
    assert arg in message and "directive" in message, message


def test_an_ordinary_comment_in_a_type_is_not_refused_by_dc7(tmp_path, no_yosys):
    vet, path = vet_of(tmp_path)
    vet.module("top").add_wire("w", type="/* one bit */ logic")
    vet.session.refresh()
    assert b"/* one bit */ logic" in vet.text(path)


# --- stated limit ----------------------------------------------------------------------------------


@needs_yosys
@pytest.mark.equiv
def test_a_directive_that_yosys_ignores_can_be_proved(tmp_path):
    vet, path = vet_of(
        tmp_path,
        "  always_comb begin\n    case (a)\n      1'b0: y = 1'b1;\n      default: y = 1'b0;\n    endcase\n  end\n",
    )
    splice(vet, path, "case (a)", "case (a) // synopsys full_case")
    result = vet.finish()
    assert [(r.module, r.status) for r in result.equivalence] == [("top", "proved")], result.report()
