"""A refusal of an operation that is made of other operations names the operation called (issue #190).

`punch_port` and `propagate_param` do their work through the plans of other operations: `add_port`,
`add_assign`, `connect`, `add_param`, `set_param`. A refusal that came from such a plan started
with the name of the inner operation. Measured on `main` at 557bd22:

    vet.punch_port("d_o", "output", to="top.u_mid.u_leaf", signal="dbg")
    -> add_port mid: the name 'd_o' is already used by a net or variable

The script has no call `add_port`. `AGENTS.md` says that a refusal starts with the operation.
The owner decided on 2026-12-03 to fix this, and to look for other operations with the same fault.
No other operation calls the plan of another one: `punch_port` and `propagate_param` are the two.

RULES

P1  A refusal of `punch_port` starts with `punch_port: `, and a refusal of `propagate_param`
    starts with `propagate_param: `, whichever step refused.
P2  The message of the inner step follows unchanged, with its own operation and module:
    `punch_port: add_port mid: the name 'd_o' is already used by a net or variable`.
    It says which step refused and where.
P3  The kind of the error stays: a `DriftError` of a step is a `DriftError` of the call.
P4  A refusal that the call raises itself is unchanged and is not prefixed twice.
P5  A refused call leaves the session as it was, as before.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from hdl_vet.ops import DriftError, Vet, VetError
from hdl_vet.session import Session

LEAF = (
    "module leaf #(parameter int W = 1) (input logic a, output logic y);\n"
    "  logic dbg;\n"
    "{extra}"
    "  assign dbg = a;\n"
    "  assign y = dbg;\n"
    "endmodule\n"
)
MID = "module mid (input logic a, output logic y);\n{decl}  leaf {inst};\nendmodule\n"
TOP = "module top (input logic a, output logic y);\n  mid u_mid (.a(a), .y(y));\nendmodule\n"
NAMED = "u_leaf (.a(a), .y(y))"
TO = "top.u_mid.u_leaf"


def build(root: Path, leaf_extra: str = "", mid_decl: str = "", inst: str = NAMED) -> Vet:
    (root / "rtl").mkdir(parents=True)
    files = {"leaf": LEAF.format(extra=leaf_extra), "mid": MID.format(decl=mid_decl, inst=inst), "top": TOP}
    for name, text in files.items():
        (root / "rtl" / f"{name}.sv").write_bytes(text.encode())
    filelist = root / "design.f"
    filelist.write_bytes("".join(f"rtl/{name}.sv\n" for name in files).encode())
    build.root = root  # the folder of the design built last, for `texts`
    return Vet(Session(filelist, top="top"))


def texts(vet: Vet) -> dict[str, bytes]:
    return {name: vet.text(build.root / "rtl" / f"{name}.sv") for name in ("leaf", "mid", "top")}


def punch(vet: Vet, signal: str = "dbg") -> None:
    vet.punch_port("d_o", "output", to=TO, signal=signal)


def refusal(call, vet: Vet) -> VetError:
    before = texts(vet)
    with pytest.raises(VetError) as caught:
        call(vet)
    assert texts(vet) == before  # P5
    return caught.value


# --- P1, P2, P3: refusals of real steps -------------------------------------------------------------


def test_a_port_name_that_is_taken_on_the_way(tmp_path):
    error = refusal(punch, build(tmp_path / "d", mid_decl="  logic d_o;\n"))
    assert str(error) == "punch_port: add_port mid: the name 'd_o' is already used by a net or variable"
    assert isinstance(error, DriftError)


def test_an_instance_with_positional_connections_on_the_way(tmp_path):
    error = refusal(punch, build(tmp_path / "d", inst="u_leaf (a, y)"))
    assert str(error) == "punch_port: connect mid.u_leaf: the instance uses positional or .* connections"
    assert not isinstance(error, DriftError)


def test_a_signal_of_one_configuration(tmp_path):
    """The case of the issue: the refusal comes from the plan of the assign."""
    vet = build(tmp_path / "d", leaf_extra="`ifndef NO_DBG\n  logic cond;\n  assign cond = a;\n`endif\n")
    error = refusal(lambda v: punch(v, "cond"), vet)
    assert str(error).startswith("punch_port: "), str(error)
    assert not str(error).startswith("punch_port: punch_port"), str(error)


# --- P1, P2, P3: every step, by a plan that refuses -------------------------------------------------

STEPS = [
    ("punch_port", "_plan_add_port", Vet),
    ("punch_port", "_plan_assign", Vet),
    ("punch_port", "_plan_connect", None),
    ("propagate_param", "_plan_add_param", Vet),
    ("propagate_param", "_plan_set_param", None),
]


@pytest.mark.parametrize(("op", "plan", "owner"), STEPS, ids=[plan for _, plan, _ in STEPS])
@pytest.mark.parametrize("kind", [VetError, DriftError])
def test_a_refusal_of_each_step_starts_with_the_call(tmp_path, monkeypatch, op, plan, owner, kind):
    from hdl_vet.ops.instance import Instance

    def refuse(*args, **kwargs):
        raise kind("inner_op some_module: no")

    monkeypatch.setattr(owner or Instance, plan, refuse)
    vet = build(tmp_path / "d")
    call = punch if op == "punch_port" else (lambda v: v.propagate_param("W", to=TO))
    error = refusal(call, vet)
    assert str(error) == f"{op}: inner_op some_module: no"
    assert type(error) is kind


# --- P4 ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("call", "message"),
    [
        (lambda v: punch(v, "nope"), "punch_port: module 'leaf' has no net, variable or port 'nope'"),
        (lambda v: punch(v, "dbg & a"), "punch_port: the signal must be a plain identifier, not 'dbg & a'"),
        (lambda v: v.propagate_param("DEPTH", to=TO), "propagate_param: module 'leaf' has no parameter 'DEPTH'"),
    ],
    ids=["no-signal", "not-a-name", "no-parameter"],
)
def test_a_refusal_of_the_call_itself_is_unchanged(tmp_path, call, message):
    assert str(refusal(call, build(tmp_path / "d"))) == message


def test_a_call_that_is_accepted_is_unchanged(tmp_path):
    vet = build(tmp_path / "d")
    punch(vet)
    vet.propagate_param("W", to=TO)
    assert b"d_o" in texts(vet)["top"]
