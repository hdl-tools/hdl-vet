"""`Module.add_interface_port`: a new port whose type is an interface (#60, the second part).

There was no operation that adds an interface port. A new one is written like a port of `add_port`,
at the end of the ANSI port list, as `interface.modport name` or `interface name`. The parent is
connected with a separate `Instance.connect` at each instance of the module, to an instance of the
interface that the parent already holds, or to an interface port of the parent. The port and its
connection are wiring, so nothing new is compared until logic uses them:

    leaf = vet.module("leaf")
    leaf.add_interface_port("bus", "bus_if", modport="mp")
    vet.module("top").instance("u").connect("bus", "b")

The owner decided the form and the scope (decisions 17 and 18 of plan/next-session.md) and the
refusals and the undo (decisions 21 to 24).

RULES

IP1  `add_interface_port(name, interface, modport=None)` writes `interface.modport name`, or
     `interface name` when `modport` is None, at the end of the ANSI port list. It places the text as
     `add_port` does. With the connection at each instance the sign-off is ok, with Yosys and without
     it. The port and its connection are wiring and are not compared.
IP1b The connection is wiring only when the port is one that the input design does not have and the
     expression is the bare name of an interface instance, or interface port, of the parent. A new
     connection of an interface port that the input design has is logic: without Yosys it needs a
     waiver, as any other logic connection.
IP2  It refuses, before anything changes, a name of `interface` that is no interface of the design: a
     name that the design does not have, and the name of a module. It refuses a `modport` that the
     interface does not have. The message names the interface or the modport.
IP3  It refuses a `name`, an `interface` or a `modport` that is not a `str` or not a simple identifier,
     and a `name` that is a keyword, when it is called.
IP4  It refuses what `add_port` refuses for the module: a non-ANSI port list and a header with a macro.
IP5  A name already used, as `add_port`: the same interface port (the same interface and modport) is
     skipped, in the input design and when this run added it. A port of that name with another
     declaration, or another use of the name in the module, is a drift error that names it.
IP6  A module that is elaborated several times needs `instances=N` to confirm, as `add_port`.
IP7  The check of the operation fails at finish when an instance of the module has no connection for
     the port. It names the path of each such instance. The result is not ok.
IP8  `remove_port` undoes it. It takes the port away, and its connection at every instance. An add
     and a remove of the same port in one run leave no file changed and no change.
IP9  The connection may name an interface port of the parent with the same modport: the port passes
     through the parent.
IP10 Every refusal message starts with `add_interface_port <module>: `. A refusal queues nothing and
     records nothing.
IP12 An interface that is declared inside a conditional directive is refused.
IP13 A modport that is declared inside a conditional directive is refused.
IP14 An `interface` name that resolves to something else inside the module (a typedef of the module,
     or a name it imports from a package) is refused. The check at finish also fails when the final
     port is not an interface port of that interface and modport.
IP15 A module with an instance that connects by `.*` or by position is refused before anything
     changes: `remove_port` could not undo the port there (IP8). The top module is refused too: it
     has no parent to connect the port.
IP16 A name that the module, or a module below it, reads from a package, `$unit` or above is a drift
     error, as for `add_port` (#267).
IP11 The manual has an entry for the operation and a row in the table of operations, and `api.tex`
     a line for it (the tests of tests/docs check the last).

STATED LIMITS (in the manual):

- An array of interface ports, and the generic form `interface name`, cannot be added.
- The operation does not choose the parameters of the interface: the connection decides them.
- An instance of the module in a generate branch that the run does not elaborate is not checked for
  its connection (one reading per run, decision 20).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from hdl_vet import equiv
from hdl_vet.ops import DriftError, Vet, VetError
from hdl_vet.session import Session

IFC = "interface bus_if;\n  logic v;\n  modport mp (input v);\n  modport drv (output v);\nendinterface\n"
LEAF = "module leaf (input logic a, output logic y);\n  assign y = a;\nendmodule\n"
TOP = (
    "module top (input logic a, output logic y);\n"
    "  bus_if b ();\n"
    "  assign b.v = a;\n"
    "  leaf u (.a(a), .y(y));\n"
    "endmodule\n"
)
TWO = (
    "module top (input logic a, output logic y, output logic z);\n"
    "  bus_if b ();\n"
    "  assign b.v = a;\n"
    "  leaf u0 (.a(a), .y(y));\n"
    "  leaf u1 (.a(a), .y(z));\n"
    "endmodule\n"
)


def build(tmp_path: Path, files: dict[str, str]) -> Vet:
    root = tmp_path / "design"
    (root / "rtl").mkdir(parents=True)
    for name, text in files.items():
        (root / "rtl" / name).write_bytes(text.encode())
    (root / "design.f").write_bytes("".join(f"rtl/{name}\n" for name in files).encode())
    return Vet(Session(root / "design.f", top="top"))


def simple(tmp_path: Path, leaf: str = LEAF, top: str = TOP) -> Vet:
    return build(tmp_path, {"ifc.sv": IFC, "leaf.sv": leaf, "top.sv": top})


def leaf_text(result) -> str:
    return next(t.decode() for p, t in result.files.items() if p.name == "leaf.sv")


def clean(result) -> None:
    assert [str(c) for c in result.failed_checks] == []
    assert result.ok, result.report()


@pytest.fixture
def no_yosys(monkeypatch):
    monkeypatch.setattr(equiv, "available", lambda: False)


def refused(call, kind: type[Exception] = VetError) -> str:
    with pytest.raises(kind) as caught:
        call()
    return str(caught.value)


# --- IP1 -------------------------------------------------------------------------------------------


@pytest.mark.equiv
def test_a_port_with_a_modport_is_added(tmp_path):
    vet = simple(tmp_path)
    vet.module("leaf").add_interface_port("bus", "bus_if", modport="mp")
    vet.module("top").instance("u").connect("bus", "b")
    result = vet.finish()
    clean(result)
    assert "module leaf (input logic a, output logic y, bus_if.mp bus);" in leaf_text(result)


def test_without_yosys_the_port_and_its_connection_need_no_waiver(tmp_path, no_yosys):
    vet = simple(tmp_path)
    vet.module("leaf").add_interface_port("bus", "bus_if", modport="mp")
    vet.module("top").instance("u").connect("bus", "b")
    clean(vet.finish())


def test_without_yosys_a_port_with_no_modport_needs_no_waiver(tmp_path, no_yosys):
    """The syntax reads `bus_if bus` like a data port; the compiler says it is an interface port."""
    vet = simple(tmp_path)
    vet.module("leaf").add_interface_port("bus", "bus_if")
    vet.module("top").instance("u").connect("bus", "b")
    clean(vet.finish())


def test_a_new_connection_of_an_existing_interface_port_is_logic(tmp_path, no_yosys):
    leaf = "module leaf (input logic a, output logic y, bus_if.mp bus);\n  assign y = a & bus.v;\nendmodule\n"
    top = TOP.replace("  bus_if b ();\n", "  bus_if b ();\n  bus_if c ();\n  assign c.v = 1'b0;\n").replace(
        ".y(y));", ".y(y), .bus(b));"
    )
    vet = simple(tmp_path, leaf=leaf, top=top)
    message = refused(lambda: vet.module("top").instance("u").connect("bus", "c", was="b"))
    assert message.startswith("connect top.u"), message
    vet.module("top").instance("u").connect("bus", "c", was="b", waiver="w")


@pytest.mark.equiv
def test_a_port_with_no_modport_is_added(tmp_path):
    vet = simple(tmp_path)
    vet.module("leaf").add_interface_port("bus", "bus_if")
    vet.module("top").instance("u").connect("bus", "b")
    result = vet.finish()
    clean(result)
    assert "module leaf (input logic a, output logic y, bus_if bus);" in leaf_text(result)


def test_the_port_goes_on_its_own_line_as_add_port_places_it(tmp_path, no_yosys):
    leaf = "module leaf (\n  input  logic a,\n  output logic y\n);\n  assign y = a;\nendmodule\n"
    vet = simple(tmp_path, leaf=leaf)
    vet.module("leaf").add_interface_port("bus", "bus_if", modport="mp")
    vet.module("top").instance("u").connect("bus", "b")
    result = vet.finish()
    clean(result)
    assert "  output logic y,\n  bus_if.mp bus\n);" in leaf_text(result).replace("\r\n", "\n")


def test_the_record_names_the_operation_and_the_module(tmp_path, no_yosys):
    vet = simple(tmp_path)
    vet.module("leaf").add_interface_port("bus", "bus_if", modport="mp")
    assert [(r.op, r.target, r.status) for r in vet.log] == [("add_interface_port", "leaf", "applied")]


# --- IP2, IP10 -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("interface", "modport", "named"),
    [
        ("no_such_if", None, "'no_such_if'"),  # not in the design
        ("leaf", None, "'leaf'"),  # a module, not an interface
        ("bus_if", "nope", "'nope'"),  # no such modport
    ],
)
def test_an_interface_or_modport_the_design_does_not_have_is_refused(tmp_path, no_yosys, interface, modport, named):
    vet = simple(tmp_path)
    message = refused(lambda: vet.module("leaf").add_interface_port("bus", interface, modport=modport))
    assert message.startswith("add_interface_port leaf: "), message
    assert named in message, message
    assert vet.log == []
    result = vet.finish()
    assert result.files == {}
    assert result.changes == []


# --- IP3 -------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "call",
    [
        {"name": "a b", "interface": "bus_if"},
        {"name": "wire", "interface": "bus_if"},
        {"name": 3, "interface": "bus_if"},
        {"name": "bus", "interface": "bus if"},
        {"name": "bus", "interface": None},
        {"name": "bus", "interface": "bus_if", "modport": "m p"},
        {"name": "bus", "interface": "bus_if", "modport": 1},
    ],
)
def test_a_name_that_is_not_a_simple_identifier_is_refused(tmp_path, no_yosys, call):
    vet = simple(tmp_path)
    message = refused(lambda: vet.module("leaf").add_interface_port(**call))
    assert message.startswith("add_interface_port leaf: "), message
    assert vet.log == []


# --- IP4 -------------------------------------------------------------------------------------------


def test_a_non_ansi_port_list_is_refused(tmp_path, no_yosys):
    leaf = "module leaf (a, y);\n  input logic a;\n  output logic y;\n  assign y = a;\nendmodule\n"
    vet = simple(tmp_path, leaf=leaf)
    message = refused(lambda: vet.module("leaf").add_interface_port("bus", "bus_if", modport="mp"))
    assert message.startswith("add_interface_port leaf: "), message
    assert "ANSI" in message, message


def test_a_header_with_a_macro_is_refused(tmp_path, no_yosys):
    leaf = "`define W logic\nmodule leaf (input `W a, output logic y);\n  assign y = a;\nendmodule\n"
    vet = simple(tmp_path, leaf=leaf)
    message = refused(lambda: vet.module("leaf").add_interface_port("bus", "bus_if", modport="mp"))
    assert message.startswith("add_interface_port leaf: "), message
    assert "macro" in message, message


# --- IP5 -------------------------------------------------------------------------------------------


def test_the_same_port_in_the_input_design_is_skipped(tmp_path, no_yosys):
    leaf = "module leaf (input logic a, output logic y, bus_if.mp bus);\n  assign y = a;\nendmodule\n"
    top = TOP.replace(".y(y));", ".y(y), .bus(b));")
    vet = simple(tmp_path, leaf=leaf, top=top)
    vet.module("leaf").add_interface_port("bus", "bus_if", modport="mp")
    assert [(r.op, r.status) for r in vet.log] == [("add_interface_port", "skipped")]
    result = vet.finish()
    clean(result)
    assert result.files == {}


def test_the_same_call_twice_in_one_run_is_skipped(tmp_path, no_yosys):
    vet = simple(tmp_path)
    vet.module("leaf").add_interface_port("bus", "bus_if", modport="mp")
    vet.module("leaf").add_interface_port("bus", "bus_if", modport="mp")
    assert [r.status for r in vet.log] == ["applied", "skipped"]


@pytest.mark.parametrize("existing", ["bus_if.drv bus", "bus_if bus", "input logic bus"])
def test_a_port_of_that_name_with_another_declaration_is_drift(tmp_path, no_yosys, existing):
    leaf = f"module leaf (input logic a, output logic y, {existing});\n  assign y = a;\nendmodule\n"
    conn = ".bus(b)" if "bus_if" in existing else ".bus(a)"
    top = TOP.replace(".y(y));", f".y(y), {conn});")
    vet = simple(tmp_path, leaf=leaf, top=top)
    message = refused(lambda: vet.module("leaf").add_interface_port("bus", "bus_if", modport="mp"), DriftError)
    assert message.startswith("add_interface_port leaf: "), message
    assert "'bus'" in message, message


def test_a_second_call_with_another_modport_in_one_run_is_drift(tmp_path, no_yosys):
    vet = simple(tmp_path)
    vet.module("leaf").add_interface_port("bus", "bus_if", modport="mp")
    message = refused(lambda: vet.module("leaf").add_interface_port("bus", "bus_if", modport="drv"), DriftError)
    assert message.startswith("add_interface_port leaf: "), message


def test_a_name_that_a_signal_uses_is_drift(tmp_path, no_yosys):
    leaf = (
        "module leaf (input logic a, output logic y);\n  logic bus;\n  assign bus = a;\n  assign y = bus;\nendmodule\n"
    )
    vet = simple(tmp_path, leaf=leaf)
    message = refused(lambda: vet.module("leaf").add_interface_port("bus", "bus_if", modport="mp"), DriftError)
    assert message.startswith("add_interface_port leaf: "), message
    assert "'bus'" in message, message


# --- IP6 -------------------------------------------------------------------------------------------


def test_a_module_elaborated_twice_needs_the_count(tmp_path, no_yosys):
    vet = simple(tmp_path, top=TWO)
    message = refused(lambda: vet.module("leaf").add_interface_port("bus", "bus_if", modport="mp"))
    assert message.startswith("add_interface_port leaf: "), message
    assert "instances=2" in message, message
    assert vet.log == []


@pytest.mark.equiv
def test_with_the_count_and_both_connections_it_signs_off(tmp_path):
    vet = simple(tmp_path, top=TWO)
    vet.module("leaf", instances=2).add_interface_port("bus", "bus_if", modport="mp")
    vet.module("top").instance("u0").connect("bus", "b")
    vet.module("top").instance("u1").connect("bus", "b")
    clean(vet.finish())


# --- IP7 -------------------------------------------------------------------------------------------


def test_an_instance_left_unconnected_fails_the_check_and_is_named(tmp_path, no_yosys):
    vet = simple(tmp_path, top=TWO)
    vet.module("leaf", instances=2).add_interface_port("bus", "bus_if", modport="mp")
    vet.module("top").instance("u0").connect("bus", "b")
    result = vet.finish()
    assert not result.ok
    failed = [str(c) for c in result.failed_checks]
    assert any("add_interface_port leaf" in f and "top.u1" in f for f in failed), failed
    assert not any("top.u0" in f for f in failed), failed


def test_no_connection_at_all_fails_the_check(tmp_path, no_yosys):
    vet = simple(tmp_path)
    vet.module("leaf").add_interface_port("bus", "bus_if", modport="mp")
    result = vet.finish()
    assert not result.ok
    failed = [str(c) for c in result.failed_checks]
    assert any("add_interface_port leaf" in f and "top.u" in f for f in failed), failed


# --- IP8 -------------------------------------------------------------------------------------------


def test_remove_port_undoes_the_port_and_its_connection(tmp_path, no_yosys):
    vet = simple(tmp_path)
    vet.module("leaf").add_interface_port("bus", "bus_if", modport="mp")
    vet.module("top").instance("u").connect("bus", "b")
    vet.module("leaf").remove_port("bus")
    result = vet.finish()
    clean(result)
    assert result.files == {}
    assert result.changes == []


def test_remove_port_takes_the_connection_away_at_every_instance(tmp_path, no_yosys):
    vet = simple(tmp_path, top=TWO)
    vet.module("leaf", instances=2).add_interface_port("bus", "bus_if", modport="mp")
    vet.module("top").instance("u0").connect("bus", "b")
    vet.module("top").instance("u1").connect("bus", "b")
    vet.module("leaf", instances=2).remove_port("bus")
    result = vet.finish()
    clean(result)
    assert result.files == {}


# --- IP9 -------------------------------------------------------------------------------------------


@pytest.mark.equiv
def test_the_port_passes_through_an_interface_port_of_the_parent(tmp_path):
    mid = "module mid (bus_if.mp b, input logic a, output logic y);\n  leaf u (.a(a), .y(y));\nendmodule\n"
    top = (
        "module top (input logic a, output logic y);\n"
        "  bus_if b ();\n"
        "  assign b.v = a;\n"
        "  mid m (.b(b), .a(a), .y(y));\n"
        "endmodule\n"
    )
    vet = build(tmp_path, {"ifc.sv": IFC, "leaf.sv": LEAF, "mid.sv": mid, "top.sv": top})
    vet.module("leaf").add_interface_port("bus", "bus_if", modport="mp")
    vet.module("mid").instance("u").connect("bus", "b")
    clean(vet.finish())


# --- IP12 ------------------------------------------------------------------------------------------


def test_an_interface_inside_a_conditional_directive_is_refused(tmp_path, no_yosys):
    ifc = "`ifndef NO_BUS\n" + IFC + "`endif\n"
    vet = build(tmp_path, {"ifc.sv": ifc, "leaf.sv": LEAF, "top.sv": TOP})
    message = refused(lambda: vet.module("leaf").add_interface_port("bus", "bus_if", modport="mp"))
    assert message.startswith("add_interface_port leaf: "), message


# --- IP11 ------------------------------------------------------------------------------------------


def test_the_manual_describes_the_operation():
    root = Path(__file__).resolve().parents[2] / "docs" / "manual"
    ops = (root / "chapters" / "operations.tex").read_text(encoding="utf-8")
    assert "\\sig{Module.add_interface_port}" in ops
    assert "\\apiname{Module.add_interface_port} & the module" in ops
    limits = (root / "chapters" / "limits.tex").read_text(encoding="utf-8")
    assert "add_interface_port" in limits


# --- IP13 ------------------------------------------------------------------------------------------


def test_a_modport_inside_a_conditional_directive_is_refused(tmp_path, no_yosys):
    ifc = (
        "interface bus_if;\n  logic v;\n`ifdef FOO\n  modport mp (input v);\n`else\n"
        "  modport mq (input v);\n`endif\nendinterface\n"
    )
    vet = build(tmp_path, {"ifc.sv": ifc, "leaf.sv": LEAF, "top.sv": TOP})
    message = refused(lambda: vet.module("leaf").add_interface_port("bus", "bus_if", modport="mq"))
    assert message.startswith("add_interface_port leaf: "), message
    assert vet.log == []


# --- IP14 ------------------------------------------------------------------------------------------


def test_an_interface_name_that_a_package_typedef_shadows_is_refused(tmp_path, no_yosys):
    pkg = "package p;\n  typedef logic bus_if;\nendpackage\n"
    leaf = "module leaf import p::*; (output logic y, input logic a);\n  assign y = a;\nendmodule\n"
    vet = build(tmp_path, {"ifc.sv": IFC, "pkg.sv": pkg, "leaf.sv": leaf, "top.sv": TOP})
    message = refused(lambda: vet.module("leaf").add_interface_port("bus", "bus_if"))
    assert message.startswith("add_interface_port leaf: "), message
    assert "'bus_if'" in message, message


def test_an_interface_name_that_a_typedef_of_the_module_shadows_is_refused(tmp_path, no_yosys):
    leaf = "module leaf (input logic a, output logic y);\n  typedef logic bus_if;\n  assign y = a;\nendmodule\n"
    vet = simple(tmp_path, leaf=leaf)
    message = refused(lambda: vet.module("leaf").add_interface_port("bus", "bus_if", modport="mp"))
    assert message.startswith("add_interface_port leaf: "), message


# --- IP15 ------------------------------------------------------------------------------------------


@pytest.mark.parametrize("conns", ["(.*)", "(a, y)"], ids=["dot-star", "positional"])
def test_an_instance_with_dot_star_or_positional_connections_is_refused(tmp_path, no_yosys, conns):
    top = TOP.replace("leaf u (.a(a), .y(y));", f"leaf u {conns};")
    vet = simple(tmp_path, top=top)
    message = refused(lambda: vet.module("leaf").add_interface_port("bus", "bus_if", modport="mp"))
    assert message.startswith("add_interface_port leaf: "), message
    assert "top.u" in message or "'u'" in message, message
    assert vet.log == []


def test_the_top_module_is_refused(tmp_path, no_yosys):
    vet = simple(tmp_path)
    message = refused(lambda: vet.module("top").add_interface_port("bus", "bus_if", modport="mp"))
    assert message.startswith("add_interface_port top: "), message
    assert vet.log == []


# --- IP16 ------------------------------------------------------------------------------------------


def test_a_name_read_from_a_package_is_drift(tmp_path, no_yosys):
    pkg = "package p;\n  localparam logic bus = 1'b1;\nendpackage\n"
    leaf = "module leaf import p::*; (input logic a, output logic y);\n  assign y = bus;\nendmodule\n"
    vet = build(tmp_path, {"ifc.sv": IFC, "pkg.sv": pkg, "leaf.sv": leaf, "top.sv": TOP})
    message = refused(lambda: vet.module("leaf").add_interface_port("bus", "bus_if", modport="mp"), DriftError)
    assert message.startswith("add_interface_port leaf: "), message
    assert "'bus'" in message, message
