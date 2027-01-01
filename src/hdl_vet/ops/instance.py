"""`Instance`: the handle of an instance, and `replace_module`."""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING, Any

from hdl_vet.listedit import edit_list, remove_all
from hdl_vet.ops import args
from hdl_vet.ops.common import DriftError, VetError, _Check, _Plan, cut, short
from hdl_vet.ops.raw import _check_waiver
from hdl_vet.ops.text import (
    _DIRECTIONS,
    _append_to_list,
    _common_width,
    _did_you_mean,
    _eol,
    _instance_name,
    _list_gap,
    _name_width,
    _refuse_directive,
    _renamed_field,
    _same,
    _same_value,
    _segment,
    _type_key,
)
from hdl_vet.slang_adapter import (
    AdapterError,
    ConnInfo,
    InstanceInfo,
    ModuleInfo,
    driven_bases,
    is_wiring,
    tokens,
)

if TYPE_CHECKING:
    from hdl_vet.ops.vet import Vet


# --- Instance handle ---------------------------------------------------------------


def _deep_equal(a: str | None, b: str | None) -> bool:
    """The deep keys agree. A key that could not be read is no agreement."""
    return a is not None and b is not None and _type_key(a) == _type_key(b)


class Instance:
    def __init__(
        self, vet: Vet, module: str, name: str, instances: int | None = None, copies: tuple[int, ...] = (1,)
    ) -> None:
        self.vet = vet
        self._mod = module
        self._name = _instance_name(name)
        self._instances = instances  # the confirmed number of copies of the enclosing module
        self._copies = copies  # ... and the distinct numbers of this instance under one copy (a generate block)

    @property
    def name(self) -> str:
        return self._name.lstrip("\0")  # the key of an unnamed generate block (`InstanceInfo.reach`)

    @property
    def target(self) -> str:
        return f"{self._mod}.{self.name}"

    @property
    def info(self) -> InstanceInfo:
        self.vet._sync()
        keys = [k for k in self.vet._dirty if len(k) == 3 and k[1:] == (self._mod, self._name)]
        self.vet._refresh_if(keys)
        return self.vet._instance_info(self._mod, self._name)

    def __getattr__(self, attr: str) -> Any:
        if attr.startswith("_"):
            raise AttributeError(attr)
        return getattr(self.info, attr)

    @property
    def paths(self) -> list[str]:
        v = self.vet
        inst = v._instance_info(self._mod, self._name)
        snap = v._snap()
        swapped = v._swapped.get((self._mod, self._name), ())
        out = []
        for base in v.module_paths(self._mod):
            for p in self._under(base, inst):
                found = snap.get(p)
                if found is not None and (found.module == inst.module or found.module in swapped):
                    out.append(p)
        return sorted(out)

    def _under(self, base: str, inst: InstanceInfo) -> list[str]:
        """The paths that the statement can have under the module copy `base`: one per generate loop step."""
        if not inst.block:
            return [f"{base}.{_segment(inst.name)}"]
        # from the elaborated design: a path alone does not say whether a step is a block or an instance
        return self.vet.session.baseline.generate_copies(base, inst.block, inst.name)

    def allow_changes_below(self) -> None:
        """Permit (not require) any structural change strictly below this instance."""
        for p in self.paths:
            self.vet.session.permit("*", p, "*", below=True, script=True)

    # --- lookup helpers

    def _lookup(self, own: tuple[str, ...], module_kinds: tuple[str, ...]) -> tuple[InstanceInfo, ModuleInfo]:
        v = self.vet
        inst = v._instance_info(self._mod, self._name)
        keys = [(k, self._mod, self._name) for k in own] + [(k, inst.module) for k in module_kinds]
        v._refresh_if(keys)
        inst = v._instance_info(self._mod, self._name)
        return inst, v._info(inst.module)

    def _paths(self, op: str) -> list[str]:
        owners = self.vet.module_paths(self._mod)
        if len(owners) > 1 and self._instances != len(owners):
            raise VetError(
                f"{op} {self.target}: the enclosing module is elaborated {len(owners)} times "
                f"({', '.join(owners)}) and an instance edit changes every copy; "
                f"pass instances={len(owners)} to vet.module({short(self._mod)}) to confirm"
            )
        paths = self.paths
        inst = self.vet._instance_info(self._mod, self._name)
        if inst.in_generate:
            found = [sum(p in paths for p in self._under(base, inst)) for base in owners]
            if not any(found):
                raise VetError(f"{op} {self.target}: the instance has no elaborated copy")
            counts = tuple(sorted(set(found)))
            if counts != self._copies:
                given = self._copies[0] if len(self._copies) == 1 else self._copies
                if len(counts) == 1:
                    raise VetError(
                        f"{op} {self.target}: the instance has {counts[0]} cop{'y' if counts[0] == 1 else 'ies'} "
                        f"under one copy of module "
                        f"{short(self._mod)}, not {given}; an edit changes every copy, so pass the number as "
                        f"copies= to instance() to confirm"
                    )
                raise VetError(
                    f"{op} {self.target}: the copies of module {short(self._mod)} hold "
                    f"{', '.join(map(str, counts[:-1]))} and {counts[-1]} copies of the instance, not {given}; "
                    f"an edit changes every "
                    f"copy, so pass copies={counts} to instance() to confirm"
                )
        elif self._copies != (1,):
            given = self._copies[0] if len(self._copies) == 1 else self._copies
            raise VetError(f"{op} {self.target}: the instance has 1 copy, not {given}")
        if not paths:
            raise VetError(f"{op} {self.target}: the instance is not elaborated under the top at a known path")
        return paths

    def _refuse_macro(self, op: str, inst: InstanceInfo, generate_ok: bool = False) -> None:
        """Refuse what cannot be edited; `generate_ok`: the operation edits a generate instance named by its block."""
        if inst.from_macro:
            raise VetError(f"{op} {self.target}: the instance comes from a macro and cannot be edited")
        if inst.in_generate and not (generate_ok and inst.dotted == self._name):
            if inst.dotted is None:
                why = " without a name; name the generate block in the source to reach it"
            elif generate_ok:
                why = f"; name it {short(inst.dotted)}"
            else:
                why = ", which is not supported"
            raise VetError(f"{op} {self.target}: the instance is inside a generate block{why}")
        if inst.is_array:
            raise VetError(f"{op} {self.target}: the instance is an instance array, which is not supported")

    def _refuse_connection_list(self, op: str, inst: InstanceInfo, generate_ok: bool = False) -> None:
        self._refuse_macro(op, inst, generate_ok)
        if any(c.port is None or c.port == "*" for c in inst.connections):
            raise VetError(f"{op} {self.target}: the instance uses positional or .* connections")
        _refuse_directive(f"{op} {self.target}", "connection", inst.conn_directive)

    def _conn(self, inst: InstanceInfo, port: str) -> ConnInfo | None:
        return next((c for c in inst.connections if c.port == port), None)

    def _port_check(self, op: str, inst: InstanceInfo, im: ModuleInfo, port: str) -> None:
        if not any(p.name == port for p in im.ports):
            raise VetError(
                f"{op} {self.target}: module {short(inst.module)} has no port {short(port)}"
                f"{_did_you_mean(port, [p.name for p in im.ports])}"
            )

    def _is_interface_port(self, port: str) -> bool:
        snap = self.vet._snap()
        return any(
            (found := snap.get(p)) is not None and found.ports.get(port, ("",))[0] == "interface" for p in self.paths
        )

    def _tie_message(self, port: str, inst: InstanceInfo, cur: ConnInfo | None) -> str:
        hint = f", was={short(cur.expr)}" if cur is not None and tokens(cur.expr) else ""
        return (
            f"cannot disconnect input port {short(port)} of {self.target}: the input would be left floating. "
            f"Either tie it to a value with connect({short(port)}, <value>{hint}), "
            f"or remove the port from module {short(inst.module)}."
        )

    # --- operations

    def connect(self, port: str, expr: object, was: object | None = None, *, waiver: str | None = None) -> None:
        """Connect `port` to `expr`. An expression with logic in it needs a proof or a waiver (see `is_wiring`)."""
        v = self.vet
        v._refuse_scope("connect", self._mod)
        _check_waiver(f"connect {self.target}", waiver)
        args.name(f"connect {self.target}", "port", port)
        args.expression(f"connect {self.target}", "expr", expr, blank=True)
        inst, im = self._lookup(("conns",), ("ports",))
        self._refuse_connection_list("connect", inst, generate_ok=True)
        paths = self._paths("connect")
        self._port_check("connect", inst, im, port)
        host = v._info(self._mod)
        names = {*host.param_kinds, *host.other_names}
        v._refuse_conditional("connect", self._mod, str(expr))
        v._refuse_member("connect", self._mod, inst.module, port)
        known = {*host.resolved(), *v._added.get(host.name, {})}
        if inst.in_generate:
            v._refuse_shadowed(f"connect {self.target}", self._mod, str(expr), paths, names | known)
        logic = not is_wiring(str(expr), names, known)
        if logic:
            # a port that the input design lacks, tied to a bare interface instance or interface port of the
            # host: wiring, not compared until logic uses it (#60, decision 18)
            base = v.session.baseline_snapshot()
            words = tokens(str(expr))
            # `bus_if bus` reads like a variable port in the syntax, so the compiler says what it is
            new = len(words) == 1 and all(p in base and port not in base[p].ports for p in paths)
            if new and port in v.session.loaded.interface_ports(inst.module):
                ifaces = v.session.loaded.interfaces()
                bare = {i.name for i in host.instances if i.module in ifaces}
                logic = words[0] not in bare | v.session.loaded.interface_ports(host.name)
        v._logic_commit(
            self._plan_connect(inst, im, paths, port, expr, was),
            f"connect {self.target}",
            self._mod,
            f"connect {self.target}.{port}",
            waiver,
            logic,
        )

    def _plan_connect(
        self, inst: InstanceInfo, im: ModuleInfo, paths: list[str], port: str, expr: object, was: object | None
    ) -> _Plan:
        v = self.vet
        data = v.session.text(inst.path)
        cur = self._conn(inst, port)
        text = str(expr)
        if not tokens(text):
            if im.port(port).direction == "input" and not self._is_interface_port(port):
                raise VetError(self._tie_message(port, inst, cur))
            raise VetError(
                f"connect {self.target}: the expression for port {short(port)} is empty; "
                f"use disconnect({short(port)}) to leave an output unconnected"
            )
        if cur is not None and tokens(cur.expr):
            if _same(cur.expr, text):
                return _Plan("connect", self.target, skip=True)
            if was is None or not _same(was, cur.expr):
                note = "" if was is None else f" (was={short(str(was))} does not match)"
                raise DriftError(
                    f"connect {self.target} {port}: currently connected to {short(cur.expr)}, not {short(text)}{note}"
                )
        if cur is not None:
            if cur.open is not None:
                splices = [(cur.open + 1, cur.end - 1, text.encode())]
            else:  # `.p`: the implicit connection becomes explicit
                splices = [(cur.start, cur.end, f".{port}({text})".encode())]
        else:
            item = f".{port:<{_name_width(inst.connections)}}({text})".encode()
            if inst.connections:
                last = inst.connections[-1]
                splices = _append_to_list(data, last.start, last.end, inst.ports_close, item, _eol(data))
            else:
                splices = [(inst.ports_open + 1, inst.ports_open + 1, item)]
        # an interface port: the connection text names the instance, and the modport is in its own field, so
        # the call permits both changes and requires none (the check of the connection holds the text)
        iface = self._is_interface_port(port)
        back = self._is_input_design(port, text)  # the connection goes back: what earlier calls required is moot
        return _Plan(
            "connect",
            self.target,
            path=inst.path,
            splices=splices,
            mark=("conns", self._mod, self._name),
            expects=[] if iface or back else [("connection-changed", p, port) for p in paths],
            cancels=[("connection-changed", p, port) for p in paths] if back else [],
            permits=[(k, p, port) for p in paths for k in ("connection-changed", "modport-changed")] if iface else [],
            check=_Check(("conn", self._mod, self._name, port), "conn", (self._mod, self._name, port, text)),
        )

    def _is_input_design(self, port: str, text: str) -> bool:
        """True when `text` is the connection of `port` in the input design; False when it has none there."""
        try:
            found = self.vet.session.baseline.module(self._mod).instance(self._name).connections
        except AdapterError:
            return False
        return any(c.port == port and _same(c.expr, text) for c in found)

    def _is_open_in_input_design(self, port: str, paths: list[str]) -> bool:
        """True when `port` is there and unconnected at every path in the input design, as the sign-off sees it.

        A port that this run added is not there, so a `disconnect` of it keeps its requirement.
        """
        base = self.vet.session.baseline_snapshot()
        return bool(paths) and all(p in base and base[p].connections.get(port) == "" for p in paths)

    def disconnect(self, port: str, was: object | None = None) -> None:
        v = self.vet
        v._refuse_scope("disconnect", self._mod)
        args.name(f"disconnect {self.target}", "port", port)
        inst, im = self._lookup(("conns",), ("ports",))
        self._refuse_connection_list("disconnect", inst, generate_ok=True)
        paths = self._paths("disconnect")
        self._port_check("disconnect", inst, im, port)
        pinfo = im.port(port)
        cur = self._conn(inst, port)
        if self._is_interface_port(port):
            raise VetError(f"disconnect {self.target}: port {short(port)} is an interface port")
        if pinfo.direction == "input":
            raise VetError(self._tie_message(port, inst, cur))
        if pinfo.direction not in ("output", "inout"):
            article = "an" if pinfo.direction[:1] in "aeiou" else "a"
            raise VetError(f"disconnect {self.target}: port {short(port)} is {article} {pinfo.direction} port")
        if cur is None or not tokens(cur.expr):
            v._record("disconnect", self.target, "skipped")
            return
        if was is not None and not _same(was, cur.expr):
            raise DriftError(
                f"disconnect {self.target} {port}: currently connected to {short(cur.expr)}, not {short(str(was))}"
            )
        if cur.open is not None:
            splices = [(cur.open + 1, cur.end - 1, b"")]
        else:
            splices = [(cur.start, cur.end, f".{port}()".encode())]
        v._need_editable(f"disconnect {self.target}", inst.path)
        v._queue(inst.path, splices)
        v._mark("conns", self._mod, self._name)
        if self._is_open_in_input_design(port, paths):  # back to the input design: what earlier calls required is moot
            v.session.drop_expect("connection-changed", paths, port)
        else:
            for p in paths:
                v.session.expect("connection-changed", p, port, exact=True)
        v._set_check(_Check(("conn", self._mod, self._name, port), "conn", (self._mod, self._name, port, None)))
        v._record("disconnect", self.target, "applied")

    def set_param(self, name: str, value: object, was: object | None = None, *, waiver: str | None = None) -> None:
        """Give the parameter `name` of the child another value. It needs a proof or a waiver."""
        v = self.vet
        v._refuse_scope("set_param", self._mod)
        _check_waiver(f"set_param {self.target}", waiver)
        args.name(f"set_param {self.target}", "name", name)
        args.value(f"set_param {self.target}", "value", value)
        inst, im = self._lookup(("overrides",), ("params",))
        v._refuse_conditional("set_param", self._mod, str(value))
        v._refuse_member("set_param", self._mod, inst.module, name, kind="parameter")
        self._guard_overrides("set_param", inst, generate_ok=True)
        paths = self._paths("set_param")
        kind = im.param_kinds.get(name)
        if kind is None:
            values = [n for n, k in im.param_kinds.items() if k == "value"]
            raise VetError(
                f"set_param {self.target}: module {short(inst.module)} has no parameter {short(name)}"
                f"{_did_you_mean(name, values)}"
            )
        if kind != "value":
            what = "a localparam" if kind == "local" else "a type parameter"
            raise VetError(
                f"set_param {self.target}: parameter {short(name)} of module {short(inst.module)} is {what}, "
                f"not an overridable value"
            )
        v._logic_commit(
            self._plan_set_param(inst, paths, name, value, was),
            f"set_param {self.target}",
            self._mod,
            f"set_param {self.target}.{name}",
            waiver,
        )

    def _guard_overrides(self, op: str, inst: InstanceInfo, generate_ok: bool = False) -> None:
        v = self.vet
        self._refuse_macro(op, inst, generate_ok)
        mi = v._info(self._mod)
        if any(o.name is None for o in inst.param_overrides):
            raise VetError(f"{op} {self.target}: the instance uses positional parameter overrides")
        _refuse_directive(f"{op} {self.target}", "parameter override", inst.override_directive)
        if sum(1 for i in mi.instances if i.path == inst.path and i.stmt_start == inst.stmt_start) > 1:
            raise VetError(f"{op} {self.target}: the instance shares its parameter list with others")

    def _plan_set_param(
        self,
        inst: InstanceInfo,
        paths: list[str],
        name: str,
        value: object,
        was: object | None,
        *,
        force: bool = False,
        permit: bool = True,
    ) -> _Plan:
        """`force`: replace a different existing override without `was`; `permit`: allow the value change."""
        v = self.vet
        data = v.session.text(inst.path)
        text = str(value)
        cur = next((o for o in inst.param_overrides if o.name == name), None)
        if cur is not None:
            if _same(cur.value, text):
                return _Plan("set_param", self.target, skip=True)
            if not force and (was is None or not _same(was, cur.value)):
                note = "" if was is None else f" (was={short(str(was))} does not match)"
                raise DriftError(
                    f"set_param {self.target} {name}: currently {short(cur.value)}, not {short(text)}{note}"
                )
            if cur.open is not None:
                splices = [(cur.open + 1, cur.end - 1, text.encode())]
            else:
                splices = [(cur.start, cur.end, f".{name}({text})".encode())]
        elif inst.params_close is None:
            splices = [(inst.module_end, inst.module_end, f" #(.{name}({text}))".encode())]
        else:
            item = f".{name:<{_name_width(inst.param_overrides)}}({text})".encode()
            if inst.param_overrides:
                last = inst.param_overrides[-1]
                splices = _append_to_list(data, last.start, last.end, inst.params_close, item, _eol(data))
            else:
                splices = [(inst.params_close, inst.params_close, item)]
        return _Plan(
            "set_param",
            self.target,
            path=inst.path,
            splices=splices,
            mark=("overrides", self._mod, self._name),
            permits=[("param-changed", p, name) for p in paths] if permit else [],
            decl_permits=list(paths) if permit else [],
            check=_Check(("param", self._mod, self._name, name), "param", (self._mod, self._name, name, text)),
        )

    # --- replace_module (a checked operation)

    def replace_module(
        self,
        module: str,
        *,
        ports: dict[str, str] | None = None,
        params: dict[str, str] | None = None,
        connect: dict[str, object] | None = None,
        set_params: dict[str, object] | None = None,
        drop_ports: Iterable[str] = (),
        drop_params: Iterable[str] = (),
        unconnected: Iterable[str] = (),
        accept_types: Iterable[str] = (),
        was: str | None = None,
        waiver: str | None = None,
    ) -> None:
        """Instantiate `module` instead of the current one; it needs a proof or a waiver."""
        self.vet._refuse_scope("replace_module", self._mod)
        _check_waiver(f"replace_module {self.target}", waiver)
        label = f"replace_module {self.target}"
        args.mapping(label, "ports", ports, texts=True)
        args.mapping(label, "params", params, texts=True)
        args.mapping(label, "connect", connect, values=True)
        args.mapping(label, "set_params", set_params, values=True)
        args.name(label, "module", module)
        drop_ports = args.texts(label, "drop_ports", drop_ports)
        drop_params = args.texts(label, "drop_params", drop_params)
        unconnected = args.texts(label, "unconnected", unconnected)
        accept_types = args.texts(label, "accept_types", accept_types)
        call = (
            module,
            dict(ports or {}),
            dict(params or {}),
            {k: str(v) for k, v in (connect or {}).items()},
            {k: str(v) for k, v in (set_params or {}).items()},
            list(drop_ports),
            list(drop_params),
            list(unconnected),
            list(accept_types),
            was,
            waiver,
        )
        self.vet._checked("replace_module", self.target, lambda: self._replace(*call), tried=True)

    def _replace(
        self,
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
                    problems.append(
                        f"{what} names {short(n)}, which is not a {kind} of {target}{_did_you_mean(n, pool)}"
                    )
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
                    why = (
                        f"a {'value' if is_type else 'type'} parameter, and override {short(old)} is a {word} parameter"
                    )
                else:
                    why = f"not an overridable {word} parameter of module {short(module)}{_did_you_mean(new, targets)}"
                problems.append(f"params maps {short(old)} to {short(new)}, which is {why}")
        for n, expr in connect.items():
            if n not in new_ports:
                problems.append(
                    f"connect names {short(n)}, which is not a port of module "
                    f"{short(module)}{_did_you_mean(n, new_ports)}"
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
                    or (
                        _type_key(tx) == _type_key(ty)
                        and _deep_equal(before.port_deep(p, old), after.port_deep(p, new))
                    )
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
