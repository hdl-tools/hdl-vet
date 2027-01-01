"""`Instance`: the handle of an instance, and `replace_module`."""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING, Any

from hdl_vet.ops import args
from hdl_vet.ops.checks import _keeps_constructs
from hdl_vet.ops.common import DriftError, VetError, _Check, _Plan, short
from hdl_vet.ops.raw import _check_waiver
from hdl_vet.ops.replace_module import replace
from hdl_vet.ops.text import (
    _append_to_list,
    _did_you_mean,
    _eol,
    _instance_name,
    _name_width,
    _refuse_directive,
    _same,
    _segment,
)
from hdl_vet.slang_adapter import (
    AdapterError,
    ConnInfo,
    InstanceInfo,
    ModuleInfo,
    is_wiring,
    tokens,
)

if TYPE_CHECKING:
    from hdl_vet.ops.vet import Vet


# --- Instance handle ---------------------------------------------------------------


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
        return self._name.lstrip("\0")  # the key when a block name is not known (`InstanceInfo.reach`)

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
                why = " whose name the elaborated design does not give"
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

    @_keeps_constructs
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

    @_keeps_constructs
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

    @_keeps_constructs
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
        self.vet._checked("replace_module", self.target, lambda: replace(self, *call), tried=True)
