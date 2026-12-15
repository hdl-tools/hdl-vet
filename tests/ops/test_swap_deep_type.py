"""`Instance.replace_module` compares a port type at every level (#217).

A swap refuses a carried port whose type differs from the port it replaces (#59). The key
of that comparison was the printed canonical type. That form names a typedef inside a type
by its name only: the member `i_t m` of a struct prints `i_t m` whatever `i_t` is. Two files
can each declare an `i_t` of their own. A member that is `logic` on one side and `bit` on the
other then printed the same, and the swap passed. Yosys has no four-state value, so the
sign-off passed too. A flat `bit` port in place of a `logic` port is refused for that reason.

Rules
    S1  The port types are compared at every level: a member of a struct or union, an
        element of an array and the base of an enum. A difference inside the type is refused
        as a difference at the top is: two-state against four-state, and signed against
        unsigned.
    S2  A type that is the same at every level is not a difference, also when its typedefs
        are declared again in another file.
    S3  `reg` is `logic` under another keyword at every level, as at the top.
    S4  The refusal tells the two types apart. When both print the same text, it says that
        they differ inside.
    S5  `accept_types` waives a difference inside a type, as it waives one at the top.

Not checked
    Whether a waived swap is equivalent: see `test_swap_accept.py`.
"""

from __future__ import annotations

import re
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


TOP = "module top (input s_t d, output s_t q);\n  old_m u (.d(d), .q(q));\nendmodule\n"


def mixed(base: str, name: str) -> str:
    """A struct of one `logic` and one member of type `i_t`: four-state as a whole on both sides."""
    return (
        f"typedef {base} [1:0] i_t;\ntypedef struct packed {{logic a; i_t m;}} s_t;\n"
        f"module {name} (input s_t d, output s_t q);\n  assign q = d;\nendmodule\n"
    )


def array(base: str, name: str) -> str:
    return (
        f"typedef {base} [1:0] i_t;\ntypedef struct packed {{logic a; i_t [1:0] m;}} s_t;\n"
        f"module {name} (input s_t d, output s_t q);\n  assign q = d;\nendmodule\n"
    )


def enum(base: str, name: str) -> str:
    return (
        f"typedef enum {base} [1:0] {{A, B}} e_t;\ntypedef struct packed {{logic a; e_t m;}} s_t;\n"
        f"module {name} (input s_t d, output s_t q);\n  assign q = d;\nendmodule\n"
    )


INSIDE = [
    (mixed, "logic", "bit"),
    (mixed, "logic", "logic signed"),
    (array, "logic", "bit"),
    (enum, "logic", "bit"),
]
INSIDE_IDS = ["member-two-state", "member-signed", "element-two-state", "enum-base-two-state"]


@pytest.mark.parametrize(("shape", "old", "new"), INSIDE, ids=INSIDE_IDS)
def test_a_difference_inside_a_port_type_is_refused(tmp_path, shape, old, new):
    """S1: the struct is four-state as a whole on both sides; the member is not."""
    vet = design(tmp_path, {"old.sv": shape(old, "old_m") + TOP, "new.sv": shape(new, "new_m")})
    with pytest.raises(VetError, match=r"^replace_module top\.u: .*'d'"):
        vet.module("top").instance("u").replace_module("new_m")
    assert vet.log == []


@pytest.mark.parametrize(("shape", "base"), [(mixed, "logic"), (array, "bit"), (enum, "logic")])
def test_the_same_type_declared_again_is_no_difference(tmp_path, shape, base):
    """S2: each file declares its own `i_t` and `s_t`, and they are the same at every level."""
    vet = design(tmp_path, {"old.sv": shape(base, "old_m") + TOP, "new.sv": shape(base, "new_m")})
    vet.module("top").instance("u").replace_module("new_m")
    r = vet.finish()
    assert r.ok, r.report()


def test_reg_is_logic_inside_a_type(tmp_path):
    """S3."""
    vet = design(tmp_path, {"old.sv": mixed("logic", "old_m") + TOP, "new.sv": mixed("reg", "new_m")})
    vet.module("top").instance("u").replace_module("new_m")
    r = vet.finish()
    assert r.ok, r.report()


def test_the_refusal_tells_the_types_apart(tmp_path):
    """S4: both ports print `struct packed{logic a;i_t m;}s`."""
    vet = design(tmp_path, {"old.sv": mixed("logic", "old_m") + TOP, "new.sv": mixed("bit", "new_m")})
    with pytest.raises(VetError) as e:
        vet.module("top").instance("u").replace_module("new_m")
    message = str(e.value)
    for one, other in re.findall(r"has type (.+?) but port .+? has type (.+?)(?:;|$)", message):
        assert one != other or "inside" in message, message
    assert "inside" in message, message


def test_accept_types_waives_a_difference_inside(tmp_path):
    """S5: the waiver leaves its note, as at the top."""
    vet = design(tmp_path, {"old.sv": mixed("logic", "old_m") + TOP, "new.sv": mixed("bit", "new_m")})
    vet.module("top").instance("u").replace_module("new_m", accept_types=["d", "q"])
    r = vet.finish()
    assert "accept_types accepts the type of port 'd'" in r.report(), r.report()
