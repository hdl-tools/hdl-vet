"""`replace_module` of an instance handle: the edit that instantiates another module (moved out of instance.py)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from hdl_vet.listedit import edit_list, remove_all
from hdl_vet.ops.common import DriftError, VetError, _Check, _Plan, cut, short
from hdl_vet.ops.text import (
    _DIRECTIONS,
    _common_width,
    _did_you_mean,
    _eol,
    _list_gap,
    _refuse_directive,
    _renamed_field,
    _same,
    _same_value,
    _type_key,
)
from hdl_vet.slang_adapter import (
    AdapterError,
    driven_bases,
    tokens,
)

if TYPE_CHECKING:
    from hdl_vet.ops.instance import Instance


def _deep_equal(a: str | None, b: str | None) -> bool:
    """The deep keys agree. A key that could not be read is no agreement."""
    return a is not None and b is not None and _type_key(a) == _type_key(b)


def replace(
    self: Instance,
    module: str,
    ports: dict[str, str],
    params: dict[str, str],
    connect: dict[str, str],
    set_params: dict[str, str],
    drop_ports: list[str],
    drop_params: list[str],
    unconnected: list[str],
    accept_types: list[str],
    was: str | None,
    waiver: str | None,
) -> None:
    v, op, target = self.vet, "replace_module", self.target
    inst = v._instance_info(self._mod, self._name)
    self._refuse_connection_list(op, inst)
    host = v._info(self._mod)
    for given in (*connect.values(), *set_params.values()):
        v._refuse_conditional(op, self._mod, given)
    if sum(1 for i in host.instances if i.path == inst.path and i.stmt_start == inst.stmt_start) > 1:
        raise VetError(
            f"{op} {target}: the statement declares several instances, which would all change module; "
            f"edit it by hand or with a raw splice"
        )
    if any(o.name is None for o in inst.param_overrides):
        raise VetError(f"{op} {target}: the instance uses positional parameter overrides")
    _refuse_directive(f"{op} {target}", "parameter override", inst.override_directive)
    known = v.session.loaded.modules()
    if module not in known:
        raise VetError(f"{op} {target}: no module {short(module)} in the design{_did_you_mean(module, known)}")
    cur = inst.module

    if cur == module:
        # Only the new side is compared: the maps describe the module that is gone.
        for port, expr in connect.items():
            c = self._conn(inst, port)
            if c is None:
                raise DriftError(
                    f"{op} {target}: the instance already instantiates {short(module)} but has no connection for "
                    f"{short(port)} (expected {short(expr)})"
                )
            if not _same(c.expr, expr):
                raise DriftError(f"{op} {target}: connection {short(port)} is {short(c.expr)}, not {short(expr)}")
        for name, value in set_params.items():
            o = next((o for o in inst.param_overrides if o.name == name), None)
            if o is None:
                raise DriftError(
                    f"{op} {target}: the instance already instantiates {short(module)} but does not override "
                    f"{short(name)} (expected {short(value)})"
                )
            if not _same(o.value, value):
                raise DriftError(f"{op} {target}: override {short(name)} is {short(o.value)}, not {short(value)}")
        v._record(op, target, "skipped")
        return
    if was is not None and cur != was:
        raise DriftError(
            f"{op} {target}: the instance instantiates {short(cur)}, not {short(was)} (or {short(module)})"
        )
    v._refuse_member(op, self._mod, module, None)
    # every name the statement has after the call; a name that is taken away (dropped, or renamed) is not one
    pnames = [ports.get(c.port, c.port) for c in inst.connections if c.port and c.port not in drop_ports]
    v._refuse_member(op, self._mod, module, *connect, *pnames, *ports.values(), *unconnected)
    onames = [params.get(o.name, o.name) for o in inst.param_overrides if o.name and o.name not in drop_params]
    v._refuse_member(op, self._mod, module, *set_params, *onames, *params.values(), kind="parameter")
    paths = self._paths(op)

    old_info, new_info = v._info(cur), v._info(module)
    for mi in (old_info, new_info):
        if mi.port_list_kind == "nonansi":
            raise VetError(f"{op} {target}: module {short(mi.name)} has a non-ANSI port list")
        # `ifc i` has no keyword: the module information calls it an input. The compiler knows the kind.
        try:
            ifcs = v.session.loaded.interface_ports(mi.name)
        except AdapterError as e:
            raise VetError(f"{op} {target}: {e}") from e
        odd = [p.name for p in mi.ports if p.direction not in _DIRECTIONS or p.name in ifcs]
        if odd:
            raise VetError(
                f"{op} {target}: module {short(mi.name)} has an interface or ref port "
                f"({', '.join(repr(n) for n in odd)})"
            )

    old_conns = {c.port: c for c in inst.connections if c.port is not None}
    old_ovr = {o.name: o for o in inst.param_overrides if o.name is not None}
    new_ports = {p.name: p for p in new_info.ports}
    new_values = [n for n, k in new_info.param_kinds.items() if k == "value"]
    new_types = [n for n, k in new_info.param_kinds.items() if k == "type"]
    problems: list[str] = []

    for what, names, pool in (
        ("ports", ports, old_conns),
        ("drop_ports", drop_ports, old_conns),
        ("params", params, old_ovr),
        ("drop_params", drop_params, old_ovr),
    ):
        for n in names:
            if n not in pool:
                kind = "connection" if "port" in what else "parameter override"
                problems.append(f"{what} names {short(n)}, which is not a {kind} of {target}{_did_you_mean(n, pool)}")
    for n in ports:
        if n in drop_ports:
            problems.append(f"connection {short(n)} is both renamed and dropped")
    for n in params:
        if n in drop_params:
            problems.append(f"override {short(n)} is both renamed and dropped")
    for old, new in ports.items():
        if new not in new_ports:
            problems.append(
                f"ports maps {short(old)} to {short(new)}, which is not a port of module {short(module)}"
                f"{_did_you_mean(new, new_ports)}"
            )
    for old, new in params.items():
        is_type = old_info.param_kinds.get(old) == "type"
        targets = new_types if is_type else new_values
        if new not in targets:
            word = "type" if is_type else "value"
            other = new_values if is_type else new_types
            if new in other:
                why = f"a {'value' if is_type else 'type'} parameter, and override {short(old)} is a {word} parameter"
            else:
                why = f"not an overridable {word} parameter of module {short(module)}{_did_you_mean(new, targets)}"
            problems.append(f"params maps {short(old)} to {short(new)}, which is {why}")
    for n, expr in connect.items():
        if n not in new_ports:
            problems.append(
                f"connect names {short(n)}, which is not a port of module {short(module)}{_did_you_mean(n, new_ports)}"
            )
        elif not tokens(expr):
            problems.append(f"connect gives port {short(n)} an empty expression; use unconnected= for an output")
    for n in unconnected:
        if n not in new_ports:
            problems.append(
                f"unconnected names {short(n)}, which is not a port of module "
                f"{short(module)}{_did_you_mean(n, new_ports)}"
            )
        elif new_ports[n].direction == "input":
            problems.append(f"unconnected names {short(n)}, an input port, which cannot be left unconnected")
    for n in accept_types:
        if n not in new_ports:
            problems.append(
                f"accept_types names {short(n)}, which is not a port of module "
                f"{short(module)}{_did_you_mean(n, new_ports)}"
            )
    for n in set_params:
        if n not in new_values:
            pkind = new_info.param_kinds.get(n)
            why = "is not a parameter" if pkind is None else "is not an overridable value parameter"
            problems.append(
                f"set_params names {short(n)}, which {why} of module {short(module)}{_did_you_mean(n, new_values)}"
            )

    landing: dict[str, list[str]] = {}
    for n in old_conns:
        if n in drop_ports:
            continue
        if n in ports:
            landing.setdefault(ports[n], []).append(f"connection {short(n)}")
        elif n in new_ports:
            landing.setdefault(n, []).append(f"connection {short(n)}")
        else:
            problems.append(
                f"connection {short(n)} is not accounted for: module {short(module)} has no port {short(n)} "
                f"(rename it with ports= or remove it with drop_ports=)"
            )
    for n in connect:
        landing.setdefault(n, []).append("connect")
    for n in unconnected:
        landing.setdefault(n, []).append("unconnected")
    for t, who in landing.items():
        if len(who) > 1:
            problems.append(f"{' and '.join(who)} both land on port {short(t)}")
    for n in new_ports:
        if n not in landing:
            problems.append(
                f"port {short(n)} of module {short(module)} is not accounted for: connect it with connect= "
                f"(an output or inout may be listed in unconnected=)"
            )

    carried: dict[str, list[tuple[str, str]]] = {}  # new parameter -> [(how, old name)]
    for n in old_ovr:
        if n in drop_params:
            continue
        if n in params:
            carried.setdefault(params[n], []).append(("renamed", n))
        elif n in (new_types if old_info.param_kinds.get(n) == "type" else new_values):
            carried.setdefault(n, []).append(("kept", n))
        elif old_info.param_kinds.get(n) == "type":
            hint = (
                "rename it with params= onto one of its type parameters"
                if new_types
                else "it has no type parameter to rename onto"
            )
            problems.append(
                f"override {short(n)} is not accounted for: module {short(module)} has no type "
                f"parameter {short(n)} "
                f"({hint}, or remove it with drop_params=, which leaves the port types of {short(module)} in force)"
            )
        else:
            hint = "rename it with params= or remove it" if new_values else "remove it"
            problems.append(
                f"override {short(n)} is not accounted for: module {short(module)} has no "
                f"overridable parameter {short(n)} "
                f"({hint} with drop_params=)"
            )
    for t, olds in carried.items():
        if len(olds) > 1:
            problems.append(f"overrides {' and '.join(repr(n) for _, n in olds)} both land on parameter {short(t)}")
    for n in set_params:
        if any(how == "renamed" for how, _ in carried.get(n, [])):
            problems.append(f"set_params and the renamed override both land on parameter {short(n)}")
    if problems:
        raise VetError(f"{op} {target}: " + "; ".join(problems))

    data = v.session.text(inst.path)
    eol = _eol(data)
    splices: list[tuple[int, int, bytes]] = []
    if data[inst.module_start : inst.module_end] != cur.encode():
        raise VetError(f"{op} {target}: cannot find the module name in the text")
    splices.append((inst.module_start, inst.module_end, module.encode()))

    conns = inst.connections
    drop = {i for i, c in enumerate(conns) if c.port in drop_ports}
    w = _common_width(
        _renamed_field(c.start, c.open, c.port or "", ports.get(c.port or ""))
        for i, c in enumerate(conns)
        if i not in drop
    )
    fresh = [f".{n:<{w}}({e})".encode() for n, e in connect.items()]
    fresh += [f".{n:<{w}}()".encode() for n in unconnected]
    items = [(c.start, c.end) for c in conns]
    if conns:
        sp = edit_list(data, items, drop, inst.ports_close, eol, fresh)
        if sp is None:
            sp = [(items[0][0], items[-1][1], b", ".join(fresh))] if fresh else [remove_all(data, items)]
        splices += sp
    elif fresh:
        splices.append((inst.ports_open + 1, inst.ports_open + 1, b", ".join(fresh)))
    for i, c in enumerate(conns):
        if i in drop or c.port not in ports:
            continue
        assert c.port is not None  # noqa: S101 - `c.port in ports` above, and None is never a key
        if c.open is None:
            splices.append((c.start, c.end, f".{ports[c.port]}({c.port})".encode()))
            continue
        a = c.start + 1
        if data[a : a + len(c.port)] != c.port.encode():
            raise VetError(f"{op} {target}: cannot find the name of connection {short(c.port)} in the text")
        splices.append((a, a + len(c.port), ports[c.port].encode()))

    ovs = inst.param_overrides
    odrop = {i for i, o in enumerate(ovs) if o.name in drop_params}
    replaced = {
        o.name: o for i, o in enumerate(ovs) if i not in odrop and o.name not in params and o.name in set_params
    }
    w = _common_width(
        _renamed_field(o.start, o.open, o.name or "", params.get(o.name or ""))
        for i, o in enumerate(ovs)
        if i not in odrop
    )
    fresh = [f".{n:<{w}}({x})".encode() for n, x in set_params.items() if n not in replaced]
    oitems = [(o.start, o.end) for o in ovs]
    if ovs:
        assert inst.params_close is not None  # noqa: S101 - overrides exist, so the list has its paren
        sp = edit_list(data, oitems, odrop, inst.params_close, eol, fresh)
        if sp is None:
            whole = b" #(" + b", ".join(fresh) + b")" if fresh else _list_gap(data, inst.params_close)
            sp = [(inst.module_end, inst.params_close + 1, whole)]
        splices += sp
    elif fresh:
        if inst.params_close is None:
            splices.append((inst.module_end, inst.module_end, b" #(" + b", ".join(fresh) + b")"))
        else:
            splices.append((inst.params_close, inst.params_close, b", ".join(fresh)))
    for i, o in enumerate(ovs):
        if i in odrop:
            continue
        assert o.name is not None  # noqa: S101 - positional overrides were refused above
        if o.name in replaced:
            text = set_params[o.name].encode()
            splices.append(
                (o.open + 1, o.end - 1, text)
                if o.open is not None
                else (o.start, o.end, f".{o.name}({set_params[o.name]})".encode())
            )
        elif o.name in params:
            if o.open is None:
                splices.append((o.start, o.end, f".{params[o.name]}({o.name})".encode()))
                continue
            a = o.start + 1
            if data[a : a + len(o.name)] != o.name.encode():
                raise VetError(f"{op} {target}: cannot find the name of override {short(o.name)} in the text")
            splices.append((a, a + len(o.name), params[o.name].encode()))

    mod_name, inst_name = self._mod, self._name
    v._logic_gate(f"{op} {target}", waiver)

    before = v.session.loaded
    # ADR-0006 D2
    base = v.session.baseline_snapshot()
    back = [p for p in paths if p in base and base[p].module == module]
    fresh_paths = [p for p in paths if p not in back]
    v._commit_all(
        op,
        [
            _Plan(
                op,
                target,
                path=inst.path,
                splices=splices,
                mark=("conns", mod_name, inst_name),
                expects=[("module-changed", p, "*") for p in fresh_paths],
                cancels=[("module-changed", p, "*") for p in back],
                permits=[("*", p, "*") for p in paths],
                decl_permits=list(paths),
                attr_permits=list(paths),
                check=_Check((op, mod_name, inst_name), op, (mod_name, inst_name, module)),
            )
        ],
    )
    v._mark("overrides", mod_name, inst_name)
    v._logic_mark(mod_name, f"{op} {target}", waiver)
    for p in paths:
        v.session.permit("*", p, "*", below=True)
    v._swapped.setdefault((mod_name, inst_name), set()).add(cur)

    # The checks of this operation alone, on the edited design (slang's own
    # PortWidthExpand and PortWidthTruncate do not name the port).
    try:
        v._refresh()
    except AdapterError as e:
        raise VetError(f"{op} {target}: the edited design cannot be loaded: {e}") from e
    v._sync()
    after = v.session.loaded
    compared: dict[str, str] = {}  # waived port -> note, for the whole swap
    wrong: list[str] = []
    for p in paths:
        old_snap, new_snap = before.instance_snap(p), after.instance_snap(p)
        if new_snap is None:
            raise VetError(f"{op} {target}: there is no instance at {p} in the edited design")
        if old_snap is None:
            continue
        found = len(wrong)
        for old in old_conns:
            if old in drop_ports:
                continue
            new = ports.get(old, old)
            x, y = old_snap.ports.get(old), new_snap.ports.get(new)
            if x is None or y is None:
                continue
            tx, ty = old_snap.port_resolved.get(old), new_snap.port_resolved.get(new)
            same = (
                tx is None
                or ty is None
                or (_type_key(tx) == _type_key(ty) and _deep_equal(before.port_deep(p, old), after.port_deep(p, new)))
            )
            if x[0] != y[0]:
                wrong.append(
                    f"port {short(old)} of {short(cur)} is an {x[0]} but port {short(new)} of "
                    f"{short(module)} is an {y[0]}"
                )
            elif x[1] != y[1] and x[1] > 0 and y[1] > 0:
                wrong.append(
                    f"port {short(old)} of {short(cur)} is {x[1]} bits wide but port {short(new)} of "
                    f"{short(module)} "
                    f"is {y[1]} bits wide"
                )
            elif tx is not None and ty is not None and new in accept_types:
                if same:
                    continue
                compared.setdefault(
                    new,
                    f"replace_module {target}: accept_types accepts the type of port {short(new)}: "
                    f"{tx} in {short(cur)}, {ty} in {short(module)}",
                )
            elif not same:
                inside = "; the types differ inside" if tx == ty else ""
                wrong.append(
                    f"port {short(old)} of {short(cur)} has type {tx} but port {short(new)} of "
                    f"{short(module)} has type {ty}{inside}"
                )
        if len(wrong) > found:
            continue
        for n in new_values:
            if n in set_params:
                continue
            src = carried[n][0][1] if n in carried else n  # the parameter it takes over from
            if src == n and old_info.param_kinds.get(n) != "value":
                continue
            xv, yv = old_snap.params.get(src), new_snap.params.get(n)
            if xv is not None and yv is not None and not _same_value(xv, yv):
                raise VetError(
                    f"{op} {target}: parameter {short(n)} would change from {cut(str(xv))} to {cut(str(yv))}: "
                    f"{short(module)} takes "
                    f"the value differently from {short(cur)}; keep the value with set_params={{{short(n)}: ...}} "
                    f"or accept the new one with an explicit set_params"
                )
    wrong += [
        f"accept_types names {short(n)}, which covers nothing: the port is not carried, or its types agree"
        for n in accept_types
        if n not in compared
    ]
    if wrong:
        raise VetError(f"{op} {target}: " + "; ".join(wrong))
    v.notes.extend(compared[n] for n in accept_types if n in compared)
    for old in drop_ports:
        conn = old_conns[old]
        direction = next((q.direction for q in old_info.ports if q.name == old), None)
        if direction in ("output", "inout"):
            v._drove.extend((self._mod, base) for base in driven_bases(conn.expr))
