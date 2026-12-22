"""A module with interface ports, compared through a wrapper that has a plain port for each member.

Yosys cannot take a top module with an interface port. The wrapper instantiates each interface with the values
of the instance that the port is connected to, and the module. It exists only in the temporary copies. Every
doubt is a `Case` with a `wrong` text, so the record is "error". The rules: `tests/ops/test_interface_wrap.py`
and `test_interface_wrap_review.py`.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from hdl_vet import equiv
from hdl_vet.slang_adapter import Design, interface_shapes
from hdl_vet.slang_adapter.ifaces import Shape

if TYPE_CHECKING:
    from hdl_vet.equiv_trees import Trees
    from hdl_vet.session import Session

__all__ = ["Case", "cases", "has_interfaces"]

_INSTANCE = "hdl_vet_u"
_PLAIN = re.compile(r"[A-Za-z_][A-Za-z0-9_$]*\Z")
_LITERAL = re.compile(r"-?[A-Za-z0-9_'.]+\Z")


@dataclass
class Case:
    """One comparison of a wrapped module."""

    params: dict[str, str]  # of the record: the values of the module, then `<port>.<parameter>`
    values: dict[str, str]  # of the module alone
    wrong: str | None = None
    sides: tuple[equiv.Source, equiv.Source] | None = None
    wrapper: str = ""
    text: str = ""  # both wrappers: part of the key of an answer
    members: dict[str, str] = field(default_factory=dict)  # wrapper port -> `port.member`

    def clean(self, detail: str) -> str:
        """`detail` with the names of the wrapper written as the names of the design."""
        # IR5: whole names only, a name of the design that starts like one of hdl-vet's stays
        for port, member in self.members.items():
            detail = re.sub(rf"(?<![\w$]){re.escape(port)}(?![\w$])", member, detail)
        detail = re.sub(r"hdl_vet_wrap\d+_(?:gold|gate)\.sv", "the wrapper", detail)
        if self.wrapper:  # slang also names a copy `NAME$wrapper.instance`
            wrapper = re.escape(self.wrapper)
            detail = re.sub(rf"\${wrapper}(?:\.{_INSTANCE})?(?![\w$])", "", detail)
            detail = re.sub(rf"(?<![\w$]){wrapper}(?![\w$])", self.wrapper.removesuffix("__hdl_vet_wrap"), detail)
        detail = re.sub(rf"(?<![\w$]){_INSTANCE}\.", "", detail)
        detail = re.sub(rf"(?<![\w$]){_INSTANCE}(?![\w$])", "the module", detail)
        head, found, names = detail.partition("not proven equal: ")
        return head + found + ", ".join(dict.fromkeys(names.split(", "))) if found else detail  # IR3


def has_interfaces(session: Session, design: Design, module: str) -> bool:
    """True when an instance of `module` has an interface port, in either design."""
    try:
        return bool(design.iface_shapes(module) or session.baseline.iface_shapes(module))
    except Exception:
        return False  # the module is compared as it is: Yosys refuses a top with an interface port


def cases(session: Session, design: Design, module: str, trees: Trees, instance_sets: Callable[..., Any]) -> list[Case]:
    """One case for each set of values of `module`, of its interfaces and of their shape."""
    try:
        new, old = design.iface_shapes(module), session.baseline.iface_shapes(module)
        groups: dict[Any, tuple[dict[str, str], dict[str, str], Shape | str, list[str]]] = {}
        for path, (values, wanted) in instance_sets(design, module, trees).items():
            shape = new.get(path, "the edited design has no interface port where the input design has one")
            key = (tuple(sorted(values.items())), tuple(sorted(wanted.items())), shape)
            groups.setdefault(key, (values, wanted, shape, []))[3].append(path)
        out = []
        for values, wanted, shape, paths in groups.values():
            extra = {}
            if isinstance(shape, Shape):
                extra = {f"{port.name}.{name}": value for port in shape.ifaces for name, value, _ in port.params}
            case = Case({**values, **extra}, values)
            try:
                if wanted:
                    case.wrong = "a type parameter is set in a module with interface ports: the check does not cover it"
                else:
                    case.wrong = _fill(case, session, design, module, trees, shape, paths, old)
            except Exception as exc:  # never proved
                case.wrong = f"the wrapper could not be made: {exc}"
            if case.wrong:
                case.wrong = f"{module}: {case.wrong}"
            out.append(case)
        if out:
            return sorted(out, key=lambda c: sorted(c.params.items()))
        why = "no instance of the module is in the edited design"
    except Exception as exc:
        why = f"the interface ports could not be read: {exc}"
    return [Case({}, {}, f"{module}: {why}")]


def _fill(
    case: Case,
    session: Session,
    design: Design,
    module: str,
    trees: Trees,
    shape: Shape | str,
    paths: list[str],
    old: dict[str, Shape | str],
) -> str | None:
    """Put the wrapper into `case`; else why there is none."""
    if isinstance(shape, str):
        return shape
    before = [old[path] for path in paths if path in old]
    names = ", ".join(port.name for port in shape.ifaces)
    if not before:
        return f"port {names}: the input design has no such instance with an interface port"
    for seen in before:
        if isinstance(seen, str):
            return seen
        if seen.ifaces != shape.ifaces:
            return f"port {names}: the interface, its values or its modport differ in the two designs"
    gold = next(seen for seen in before if isinstance(seen, Shape))
    for port in shape.ifaces:
        was, now = session.baseline.module(port.interface), design.module(port.interface)
        if session.original(was.path)[was.start : was.end] != session.text(now.path)[now.start : now.end]:
            return (
                f"port {port.name}: the interface {port.interface} is not the same in the input and the edited design"
            )
    readings = trees.synthesis(design)
    for known, synth in zip((session.baseline, design), readings, strict=False):
        if synth.iface_shapes(module) != known.iface_shapes(module):
            return f"port {names}: Yosys reads the interfaces of the module in another way (SYNTHESIS defined)"
    case.wrapper = f"{module}__hdl_vet_wrap"
    if case.wrapper in (*design.modules(), *session.baseline.modules()):
        return f"port {names}: the design has a module with the name of the wrapper, {case.wrapper}"
    texts = []
    for side in (gold, shape):
        wrong, text = _text(case, module, side)
        if wrong:
            return wrong
        texts.append(text)
    case.text = "".join(texts)
    case.sides = trees.wrapped(*texts)
    for source, expected in zip(case.sides, (gold, shape), strict=True):
        for synthesis in (False, True)[: 2 if readings else 1]:
            got = interface_shapes(source.files, source.incdirs, source.defines, case.wrapper, module, synthesis)
            if got != [expected]:
                return f"port {names}: the wrapper does not give the module the parameters and ports of its instance"
    return None


def _text(case: Case, module: str, shape: Shape) -> tuple[str | None, str]:
    """(why there is no wrapper, its text)."""
    taken = {name for name, _, _ in shape.ports} | {port.name for port in shape.ifaces}
    heads = [f"{way} logic [{width - 1}:0] {name}" for name, way, width in shape.ports]
    body: list[str] = []
    pins = [f".{name}({name})" for name, _, _ in shape.ports]
    for port in shape.ifaces:
        for name, value, _ in port.params:
            if not _LITERAL.match(value):
                return f"port {port.name}: the value of the parameter {name} cannot be written in a wrapper", ""
        given = ", ".join(f".{name}({value})" for name, value, _ in port.params)
        body.append(f"  {port.interface}{f' #({given})' if given else ''} {port.name} ();")
        for member in port.members:
            flat = f"{port.name}__{member.name}"
            if flat in taken:
                return (
                    f"port {port.name}: the name {flat} of the wrapper port for the member {member.name} "
                    "is also the name of another port",
                    "",
                )
            taken.add(flat)
            case.members[flat] = f"{port.name}.{member.name}"
            heads.append(f"{member.direction} logic [{member.width - 1}:0] {flat}")
            signal = f"{port.name}.{member.name}"
            into = member.direction == "input"
            body.append(f"  assign {{{signal}}} = {flat};" if into else f"  assign {flat} = {signal};")
        pins.append(f".{port.name}({port.name}.{port.modport})")
    words = [module, _INSTANCE, *taken, *(w for p in shape.ifaces for w in (p.interface, p.modport))]
    bad = next((w for w in words if not _PLAIN.match(w)), None)
    if bad is not None or _INSTANCE in taken:
        return f"port {', '.join(p.name for p in shape.ifaces)}: the name {bad or _INSTANCE} cannot be written", ""
    for name, value, _ in shape.params:
        if not _LITERAL.match(value):
            return f"the value of the parameter {name} cannot be written in a wrapper", ""
    given = ", ".join(f".{name}({value})" for name, value, _ in shape.params)
    body.append(f"  {module}{f' #({given})' if given else ''} {_INSTANCE} ({', '.join(pins)});")
    head = ",\n  ".join(heads)
    lines = ["`default_nettype wire", f"module {case.wrapper} (\n  {head}\n);", *body, "endmodule", ""]
    return None, "\n".join(lines)
