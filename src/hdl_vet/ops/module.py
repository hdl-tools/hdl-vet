"""`Module`: the handle of a module, its ports, parameters, wires and assigns."""

from __future__ import annotations

from collections.abc import Iterable
from fnmatch import fnmatchcase
from typing import TYPE_CHECKING, Any

from hdl_vet.listedit import edit_list, line_rule, remove_all
from hdl_vet.ops import args
from hdl_vet.ops.common import DriftError, VetError, _Check, _exact, _Plan, short
from hdl_vet.ops.insert_cell import insert_cell_on_net as _insert_cell_on_net
from hdl_vet.ops.insert_text import insert_text as _insert_text
from hdl_vet.ops.instance import Instance
from hdl_vet.ops.override import override_net as _override_net
from hdl_vet.ops.raw import _check_waiver
from hdl_vet.ops.replace_expr import replace_expr as _replace_expr
from hdl_vet.ops.text import (
    _DIRECTIONS,
    _IDENT,
    _did_you_mean,
    _eol,
    _header_line_in_comment,
    _instance_name,
    _judged_width,
    _list_gap,
    _norm,
    _range,
    _refuse_directive,
    _same,
    _segment,
    _unsegment,
)
from hdl_vet.slang_adapter import (
    AdapterError,
    AssignInfo,
    ModuleInfo,
    check_expression,
    driven_bases,
    is_simple_identifier,
    is_wiring,
    tokens,
)

if TYPE_CHECKING:
    from hdl_vet.ops.vet import Vet


# --- Module handle -----------------------------------------------------------------


class Module:
    def __init__(self, vet: Vet, name: str, instances: int | None) -> None:
        self.vet = vet
        self._name = name
        self._instances = instances

    @property
    def name(self) -> str:
        return self._name

    @property
    def info(self) -> ModuleInfo:
        mod = self._name
        self.vet._sync()
        keys = [k for k in self.vet._dirty if k[1] == mod]
        return self.vet._info(mod, keys)

    def __getattr__(self, attr: str) -> Any:
        if attr.startswith("_"):
            raise AttributeError(attr)
        return getattr(self.info, attr)

    @property
    def paths(self) -> list[str]:
        return self.vet.module_paths(self._name)

    # --- selectors

    def instance(self, name: str, copies: int | tuple[int, ...] = 1) -> Instance:
        """The instance `name`; inside a named generate block `block.name`, with its number of `copies`.

        When the number differs between the copies of the module, `copies` is the tuple of the numbers.
        """
        args.name(f"instance {self._name}", "name", name)
        counts = args.copies(f"instance {self._name}", copies)
        name = _instance_name(name)
        info = self.vet._instance_info(self._name, name)
        if not info.in_generate:
            name = info.reach  # one key, whatever the spelling; a generate instance by plain name is refused later
        return Instance(self.vet, self._name, name, self._instances, counts)

    def instances(self, module: str | None = None, name: str | None = None, *, count: int) -> list[Instance]:
        label = f"instances {self._name}"
        args.name(label, "module", module, none=True)
        args.name(label, "name", name, none=True)
        args.count(label, "count", count)
        found = [
            i
            for i in self.vet._info(self._name).instances
            if (module is None or i.module == module) and (name is None or fnmatchcase(i.name, name))
        ]
        if len(found) != count:
            listing = ", ".join(i.name for i in found) or "none"
            raise VetError(
                f"module {short(self._name)}: expected {count} matching instances, found {len(found)} ({listing})"
            )
        return [Instance(self.vet, self._name, i.reach, self._instances) for i in found]

    # --- operations

    def _confirm_instances(self, op: str) -> list[str]:
        paths = self.paths
        if len(paths) > 1 and self._instances != len(paths):
            raise VetError(
                f"{op} {self._name}: the module is elaborated {len(paths)} times ({', '.join(paths)}) and a "
                f"module-level edit changes every instance; pass instances={len(paths)} to confirm"
            )
        return paths

    def _expect_param(self, name: str, paths: list[str]) -> None:
        for p in paths:
            self.vet.session.expect("param-changed", p, name, exact=True)

    def add_port(self, name: str, direction: str, type: str = "logic", width: int | str | None = None) -> None:
        v, mod = self.vet, self._name
        v._refuse_scope("add_port", mod)
        args.type_text(f"add_port {mod}", "type", type)
        args.width(f"add_port {mod}", width)
        if direction not in _DIRECTIONS:
            raise VetError(f"add_port {mod}: direction must be 'input', 'output' or 'inout', not {short(direction)}")
        if not is_simple_identifier(name):
            raise VetError(f"add_port {mod}: {short(name)} is not a simple identifier (or is a SystemVerilog keyword)")
        paths = self._confirm_instances("add_port")
        decl = f"{direction:<6} {type}{_range(width)} {name}"
        v._refresh_instances()
        info = v._info(mod, [("ports", mod)])
        v._refuse_conditional("add_port", mod, str(width or ""))
        v._refuse_conditional("add_port", mod, type, True)
        v._commit(v._plan_add_port(mod, name, decl, info, paths, _judged_width(width)))

    def add_interface_port(self, name: str, interface: str, modport: str | None = None) -> None:
        v, mod, op = self.vet, self._name, "add_interface_port"
        v._refuse_scope(op, mod)
        words = [("name", name), ("interface", interface)] + ([] if modport is None else [("modport", modport)])
        for arg, word in words:
            if not (isinstance(word, str) and is_simple_identifier(word)):
                raise VetError(
                    f"{op} {mod}: {arg} {short(word)} is not a simple identifier (or is a SystemVerilog keyword)"
                )
        paths = self._confirm_instances(op)
        v._refresh_instances()
        info = v._info(mod, [("ports", mod)])
        if any("." not in p for p in paths):
            raise VetError(f"{op} {mod}: it is the top module, which has no parent to connect the port")
        for host, inst in v._instances_of(mod):
            if any(c.port is None or c.port == "*" for c in inst.connections):
                raise VetError(
                    f"{op} {mod}: instance {short(inst.name)} in module {short(host)} uses positional or .* "
                    f"connections, so the port could not be connected or removed there"
                )
        design = v.session.loaded
        if interface not in design.interfaces():
            raise VetError(f"{op} {mod}: the design has no interface {short(interface)}")
        if modport is not None and modport not in design.modports(interface):
            raise VetError(f"{op} {mod}: interface {short(interface)} has no modport {short(modport)}")
        v._refuse_member(op, mod, interface, None)
        directive = None if modport is None else design.conditional_modport(interface, modport)
        if directive is not None:
            raise VetError(
                f"{op} {mod}: modport {short(modport)} of interface {short(interface)} is declared inside "
                f"{directive}, so another configuration may not have it. Use a raw splice."
            )
        if design.shadows(mod, interface):
            raise VetError(
                f"{op} {mod}: in module {short(mod)} the name {short(interface)} is not the interface: "
                f"a declaration or an import of that name hides it"
            )
        decl = f"{interface}{'' if modport is None else '.' + modport} {name}"
        v._commit(v._plan_add_port(mod, name, decl, info, paths, op=op))

    def add_param(self, name: str, default: object, type: str = "int") -> None:
        v, mod = self.vet, self._name
        v._refuse_scope("add_param", mod)
        args.type_text(f"add_param {mod}", "type", type)
        args.value(f"add_param {mod}", "default", default)
        if not is_simple_identifier(name):
            raise VetError(f"add_param {mod}: {short(name)} is not a simple identifier (or is a SystemVerilog keyword)")
        paths = self._confirm_instances("add_param")
        v._refresh_instances()
        info = v._info(mod, [("params", mod)])
        v._refuse_conditional("add_param", mod, str(default))
        v._refuse_conditional("add_param", mod, type, True)
        v._commit(v._plan_add_param(mod, name, type, default, info, paths))

    def add_wire(self, name: str, width: int | str | None = None, type: str = "logic") -> None:
        v, mod = self.vet, self._name
        v._refuse_scope("add_wire", mod)
        args.type_text(f"add_wire {mod}", "type", type)
        args.width(f"add_wire {mod}", width)
        paths = self._confirm_instances("add_wire")
        if not is_simple_identifier(name):
            raise VetError(f"add_wire {mod}: {short(name)} is not a simple identifier (or is a SystemVerilog keyword)")
        type_text = f"{type}{_range(width)}"
        v._refresh_instances()
        info = v._info(mod)
        v._refuse_conditional("add_wire", mod, str(width or ""))
        v._refuse_conditional("add_wire", mod, type, True)
        # ADR-0007 D1
        gone = any(c.kind == "remove_wire" and c.key == ("wire", mod, name) for c in v._checks)
        existing = None if gone else next((d for d in info.decls if d.name == name), None)
        if existing is not None:
            if _same(existing.type_text, type_text):
                v._record("add_wire", mod, "skipped")
                return
            raise DriftError(
                f"add_wire {mod}: {short(name)} is declared as {short(existing.type_text)}, not {short(type_text)}"
            )
        other = v._other_use(info, name, "decl")
        if other is not None:
            raise DriftError(f"add_wire {mod}: the name {short(name)} is already used by {other}")
        added = v._added.get(mod, {}).get(name)
        if added is not None:
            if added == ("decl", _norm(type_text)):
                v._record("add_wire", mod, "skipped")
                return
            raise DriftError(f"add_wire {mod}: {short(name)} was already added with a different type")
        v._refuse_capture(f"add_wire {mod}", mod, name)
        v._refuse_disabled("add_wire", mod, info, name)
        data = v.session.text(info.path)
        nl = data.find(b"\n", info.header_end)
        if nl < 0 or nl + 1 > info.body_end:
            raise VetError(f"add_wire {mod}: the module header shares its last line with the body")
        if _header_line_in_comment(data, info.header_end, nl):
            raise VetError(f"add_wire {mod}: the module header line ends inside a block comment")
        eol = _eol(data)
        text = info.body_indent.encode() + f"{type_text} {name};".encode() + eol
        v._need_editable(f"add_wire {mod}", info.path)
        # ADR-0007 D2
        where = nl + 1
        mine = {c.key[2] for c in v._checks if c.kind == "add_wire" and c.key[:2] == ("wire", mod)}
        for d in info.decls:
            if d.name in mine and d.stmt_end >= 0 and d.stmt_count == 1:
                end = data.find(b"\n", d.stmt_end)
                if where < end + 1 <= info.body_end:
                    where = end + 1
        v._queue(info.path, [(where, where, text)])
        v._mark("decls", mod)
        v._added.setdefault(mod, {})[name] = ("decl", _norm(type_text))
        # a remove_wire of this run keeps its expectation when the type differs from the baseline's
        exact = _exact(name)
        undone = set(v.session.expected_at("declaration-changed", exact))
        if gone and self._baseline_type(name) is not None and _same(self._baseline_type(name) or "", type_text):
            v.session.drop_expect("declaration-changed", paths, exact)
        for p in paths:
            if p not in undone:
                v.session.expect("declaration-changed", p, exact, exact=True)

        v._set_check(_Check(("wire", mod, name), "add_wire", (mod, name, type_text, _judged_width(width))))
        v._record("add_wire", mod, "applied", ("wire", mod, name))

    def add_assign(self, target: str, expr: object, *, waiver: str | None = None) -> None:
        """`assign target = expr;`. An expression with logic in it needs a proof or a waiver (see `is_wiring`)."""
        v, mod = self.vet, self._name
        v._refuse_scope("add_assign", mod)
        _check_waiver(f"add_assign {mod}", waiver)
        args.name(f"add_assign {mod}", "target", target)
        args.expression(f"add_assign {mod}", "expr", expr)
        self._confirm_instances("add_assign")
        if not _IDENT.fullmatch(target):
            raise VetError(f"add_assign {mod}: the target must be a plain identifier, not {short(target)}")
        v._refresh()  # drivers depend on everything queued
        v._sync()
        info = v._info(mod)
        names = {*info.param_kinds, *info.other_names}
        v._logic_commit(
            v._plan_assign(mod, info, target, expr),
            f"add_assign {mod}",
            mod,
            f"add_assign {mod}.{target}",
            waiver,
            not is_wiring(str(expr), names, {*info.resolved(), *v._added.get(info.name, {})}),
        )

    def override_net(
        self, net: str, value: object, *, enable: str, keep: str | None = None, waiver: str | None = None
    ) -> None:
        """Put a mux on `net`: `assign net = enable ? value : keep;`. The driver of `net` then drives `keep`.

        `enable` is a one bit input port of the module. `keep` names the new signal that holds the original
        value (default `<net>_pre`). The sign-off proves the module equal when `enable` is 0, or `waiver`
        (a text) says why it is not needed. Without Yosys the call needs a waiver.
        """
        _override_net(self, net, value, enable, keep, waiver)

    def insert_cell_on_net(
        self,
        net: str,
        cell: str,
        *,
        name: str,
        data_in: str,
        data_out: str,
        enable_pin: str,
        enable: str,
        connect: dict[str, object] | None = None,
        unconnected: Iterable[str] = (),
        params: dict[str, object] | None = None,
        keep: str | None = None,
        waiver: str | None = None,
    ) -> None:
        """Put an instance `name` of the module `cell` between the driver of `net` and its readers.

        The old driver drives `keep` (default `<net>_pre`), `data_in` of the cell reads it, and `data_out` drives
        `net`. `enable_pin` is connected to `enable`, a one bit input port of the module. The sign-off proves the
        module equal when `enable` is 0, or `waiver` (a text) says why it is not needed.
        """
        _insert_cell_on_net(
            self, net, cell, name, data_in, data_out, enable_pin, enable, connect, unconnected, params, keep, waiver
        )

    # --- removals (checked operations)

    def _fresh(self) -> ModuleInfo:
        v = self.vet
        return v._info(self._name, [k for k in v._dirty if k[1] == self._name])

    def remove_instance(self, name: str, module: str | None = None) -> None:
        v, mod, op = self.vet, self._name, "remove_instance"
        v._refuse_scope(op, mod)
        if not isinstance(name, str):
            raise VetError(f"{op} {mod}: the name must be a str, not {type(name).__name__}")
        asked = _instance_name(name)
        name = _unsegment(asked)
        # An escaped name is any run of non-blank characters (`u/esc`), so only an empty or blank-holding
        # name that the module does not list cannot be an instance name.
        if (not name or any(c.isspace() for c in name)) and name not in [i.name for i in self._fresh().instances]:
            raise VetError(f"{op} {mod}: {short(name)} cannot be an instance name")
        target = f"{mod}.{name}"
        self._confirm_instances(op)

        def run() -> None:
            info = self._fresh()
            generate = [i for i in info.instances if i.in_generate and i.reach == asked]
            found = generate or [i for i in info.instances if i.name == name]
            if not found:
                v._record(op, target, "skipped")
                return
            if len(found) > 1:
                raise VetError(f"{op} {target}: module {short(mod)} has {len(found)} instances named {short(name)}")
            inst = found[0]
            if module is not None and inst.module != module:
                raise DriftError(f"{op} {target}: the instance instantiates {short(inst.module)}, not {short(module)}")
            Instance(v, mod, asked)._refuse_macro(op, inst)
            v._refuse_disabled(op, mod, info, name)
            sharing = [i.name for i in info.instances if i.path == inst.path and i.stmt_start == inst.stmt_start]
            if len(sharing) > 1:
                raise VetError(
                    f"{op} {target}: the statement declares several instances ({', '.join(sharing)}); "
                    f"edit it by hand or with a raw splice"
                )
            data = v.session.text(inst.path)
            # the attributes written before the instantiation go with it
            a, b = line_rule(data, inst.attr_start if inst.attr_start >= 0 else inst.stmt_start, inst.stmt_end)
            snap = v._snap()
            seg = _segment(inst.name)
            where = [f"{base}.{seg}" for base in self.paths if f"{base}.{seg}" in snap]
            # What earlier operations expected of this instance is moot once it is gone: the plan
            # carries it, and `_commit` applies it, so a refused call forgets nothing.

            v._commit_all(
                op,
                [
                    _Plan(
                        op,
                        target,
                        path=inst.path,
                        splices=[(a, b, b"")],
                        mark=("decls", mod),
                        forgets=where,
                        drops=(mod, inst.reach),
                        drove=v._driven_by(mod, inst),
                        expects=[("instance-removed", p, "") for p in where],
                        check=_Check((op, mod, name), op, (mod, name)),
                    )
                ],
            )
            for p in where:
                v.session.permit("*", p, "*", below=True)

        v._checked(op, target, run)

    def _refuse_name(self, op: str, name: object, declared: list[str]) -> None:
        mod = self._name
        if not isinstance(name, str):
            raise VetError(f"{op} {mod}: the name must be a str, not {type(name).__name__}")
        if name.startswith("\\"):
            hint = _did_you_mean(name, declared)
            raise VetError(
                f"{op} {mod}: {short(name)} is an escaped spelling; give the identifier without the backslash{hint}"
            )
        # An escaped name is any run of non-blank characters, so only an empty or blank-holding name that
        # the module does not declare cannot be a name.
        if (not name or any(c.isspace() for c in name)) and name not in declared:
            raise VetError(f"{op} {mod}: {short(name)} cannot be a name")

    def _baseline_type(self, name: str) -> str | None:
        """The type text of the declaration `name` in the baseline of this module; None when it has none."""
        try:
            found = next((d for d in self.vet.session.baseline.module(self._name).decls if d.name == name), None)
        except AdapterError:
            return None
        return None if found is None else found.type_text

    def remove_wire(self, name: str) -> None:
        v, mod, op = self.vet, self._name, "remove_wire"
        v._refuse_scope(op, mod)
        self._refuse_name(op, name, [d.name for d in self._fresh().decls])
        paths = self._confirm_instances(op)

        def run() -> None:
            info = self._fresh()
            found = [d for d in info.decls if d.name == name]
            if not found:
                if name in info.generate_decls:
                    raise VetError(
                        f"{op} {mod}: {short(name)} is declared inside a generate block, which is not supported"
                    )
                other = v._other_use(info, name, "decl")
                if other is not None:
                    raise VetError(f"{op} {mod}: {short(name)} is {other}, not a net or variable")
                v._record(op, mod, "skipped")
                return
            decl = found[0]
            if len(found) > 1:
                raise VetError(f"{op} {mod}: {short(name)} is declared {len(found)} times")
            v._refuse_disabled(op, mod, info, name)
            if decl.stmt_start < 0:
                raise VetError(f"{op} {mod}: the declaration of {short(name)} comes from a macro or an include")
            if decl.stmt_count > 1:
                raise VetError(
                    f"{op} {mod}: the declaration of {short(name)} declares {decl.stmt_count} names; "
                    f"edit it by hand or with a raw splice"
                )
            data = v.session.text(info.path)
            a, b = line_rule(data, decl.stmt_start, decl.stmt_end)
            exact = _exact(name)
            known = set(v.session.expected_at("declaration-changed", exact))
            # an add_wire of this run is undone (a name of the baseline is not: it stays removed)
            added = known if self._baseline_type(name) is None else set()
            v._commit_all(
                op,
                [
                    _Plan(
                        op,
                        mod,
                        path=info.path,
                        splices=[(a, b, b"")],
                        mark=("decls", mod),
                        expects=[("declaration-changed", p, exact) for p in paths if p not in added and p not in known],
                        cancels=[("declaration-changed", p, exact) for p in paths if p in added],
                        check=_Check(("wire", mod, name), op, (mod, name)),
                    )
                ],
            )

        v._checked(op, mod, run)

    def _one_assign(self, op: str, info: ModuleInfo, target: str, was: object | None) -> AssignInfo | None:
        """The one plain-text assign to `target` (None when there is none); VetError or DriftError for the rest."""
        mod = self._name
        found = [a for a in info.assigns if a.left == target]
        if not found:
            if any(b in info.generate_assigned for b in driven_bases(target)):
                raise VetError(
                    f"{op} {mod}: {short(target)} is assigned inside a generate block, which is not supported"
                )
            return None
        if len(found) > 1:
            raise VetError(f"{op} {mod}: {len(found)} assignments to {short(target)}; edit them by hand")
        assign = found[0]
        if was is not None and not _same(was, assign.right):
            raise DriftError(f"{op} {mod}: {short(target)} is assigned {short(assign.right)}, not {short(str(was))}")
        if assign.stmt_start < 0:
            raise VetError(f"{op} {mod}: the assignment to {short(target)} comes from a macro or an include")
        if assign.stmt_count > 1:
            raise VetError(
                f"{op} {mod}: the statement assigning {short(target)} holds {assign.stmt_count} assignments; "
                f"edit it by hand or with a raw splice"
            )
        return assign

    def replace_expr(self, target: str, expr: object, *, was: object | None = None, waiver: str | None = None) -> None:
        """Another expression for the one `assign target = ...;`.

        The sign-off proves the module equal, or `waiver` says why not. `was`, when given, must be the
        expression the assign has now. Without Yosys the call needs a waiver.
        """
        _replace_expr(self, target, expr, was, waiver)

    def insert_text(
        self,
        text: str,
        *,
        before: str | None = None,
        after: str | None = None,
        kind: str | None = None,
        waiver: str | None = None,
    ) -> None:
        """Raw `text` on lines of its own: before or after the statement of a named instance, declaration or
        assign, or (`before="endmodule"`) in front of `endmodule`.

        `kind` ("instance", "declaration" or "assign") settles a name that is more than one. The text is not
        parsed: the sign-off proves the module equal (blanks and comments need nothing), or `waiver` says why not.
        Without Yosys the call needs a waiver. The same text at the same place is skipped.
        """
        _insert_text(self, text, before, after, kind, waiver)

    def remove_assign(self, target: str, was: object | None = None) -> None:
        v, mod, op = self.vet, self._name, "remove_assign"
        v._refuse_scope(op, mod)
        if not isinstance(target, str):
            raise VetError(f"{op} {mod}: the target must be a str, not {type(target).__name__}")
        if target.startswith("\\"):
            hint = _did_you_mean(target[1:].rstrip(), [a.left for a in self._fresh().assigns])
            raise VetError(
                f"{op} {mod}: {short(target)} is an escaped spelling; give the name without the backslash{hint}"
            )
        if (why := check_expression(target)) is not None:
            raise VetError(f"{op} {mod}: {short(target)} is not an assign target: {why}")
        self._confirm_instances(op)

        def run() -> None:
            info = self._fresh()
            assign = self._one_assign(op, info, target, was)
            if assign is None:
                v._record(op, mod, "skipped")
                return
            data = v.session.text(info.path)
            a, b = line_rule(data, assign.stmt_start, assign.stmt_end)
            v._drove.extend((mod, base) for base in driven_bases(assign.left))
            v._commit_all(
                op,
                [
                    _Plan(
                        op,
                        mod,
                        path=info.path,
                        splices=[(a, b, b"")],
                        mark=("decls", mod),
                        check=_Check(("assign", mod, target), op, (mod, target)),
                    )
                ],
            )

        v._checked(op, mod, run)

    def remove_port(self, name: str) -> None:
        v, mod, op = self.vet, self._name, "remove_port"
        v._refuse_scope_with_hosts(op, mod)
        self._refuse_name(op, name, [d.name for d in v._info(mod).ports])
        paths = self._confirm_instances(op)

        def run() -> None:
            v._refresh_all_dirty()
            info = v._info(mod)
            port = next((p for p in info.ports if p.name == name), None)
            if port is None:
                v._record(op, mod, "skipped")
                return
            if info.port_list_kind != "ansi":
                what = "a non-ANSI" if info.port_list_kind == "nonansi" else "no"
                raise VetError(f"{op} {mod}: the module has {what} port list; only ANSI port lists can be edited")
            if info.header_has_macros:
                raise VetError(f"{op} {mod}: the module header contains macros, so it cannot be edited safely")
            _refuse_directive(f"{op} {mod}", "port", info.ports_directive)
            if info.ports_close is None:
                raise VetError(f"{op} {mod}: cannot find the end of the port list")
            v._refuse_disabled(op, mod, info, name)
            data = v.session.text(info.path)
            at = info.ports.index(port)
            if at + 1 < len(info.ports):
                nxt = info.ports[at + 1]
                if tokens(data[nxt.start : nxt.end].decode("utf-8", errors="replace"))[:1] == [nxt.name]:
                    raise VetError(
                        f"{op} {mod}: port {short(nxt.name)} takes its direction and type from {short(name)}; "
                        f"remove or declare it first"
                    )
            # ADR-0006 D3
            base = v.session.baseline_snapshot()
            had = any(name in base[p].ports for p in paths if p in base)
            added = set(v.session.expected_at("port-added", name))
            items = [(p.attr_start if p.attr_start >= 0 else p.start, p.end) for p in info.ports]
            splices = edit_list(data, items, {at}, info.ports_close, _eol(data))
            if splices is None:
                splices = [remove_all(data, items)]
            hosts = v._instances_of(mod)
            snap = v._snap()
            v._refuse_generate_copies(op, [mod])
            plans = [
                _Plan(
                    op,
                    mod,
                    path=info.path,
                    splices=splices,
                    mark=("ports", mod),
                    expects=[("port-removed", p, name) for p in paths] if had else [],
                    cancels=[("port-added", p, name) for p in paths if p in added],
                    permits=[("connection-changed", p, name) for p in paths],
                    check=_Check(("port", mod, name), op, (mod, name)),
                )
            ]
            for host, inst in hosts:
                handle = Instance(v, host, inst.reach)
                handle._refuse_connection_list(op, inst)
                conns = [(c.start, c.end) for c in inst.connections]
                drop = {i for i, c in enumerate(inst.connections) if c.port == name}
                if not drop:
                    continue
                idata = v.session.text(inst.path)
                sp = edit_list(idata, conns, drop, inst.ports_close, _eol(idata))
                if sp is None:
                    sp = [remove_all(idata, conns)]
                if port.direction in ("output", "inout"):
                    v._drove.extend(
                        (host, base) for c in inst.connections if c.port == name for base in driven_bases(c.expr)
                    )
                # ADR-0006 D4
                seg = _segment(inst.name)
                at_paths = [f"{b}.{seg}" for b in v.module_paths(host) if f"{b}.{seg}" in snap]
                cancels = [
                    ("connection-changed", p, name) for p in at_paths if not (p in base and name in base[p].connections)
                ]
                plans.append(
                    _Plan(
                        op,
                        mod,
                        path=inst.path,
                        splices=sp,
                        mark=("conns", host, inst.reach),
                        cancels=cancels,
                        retires=[("conn", host, inst.reach, name)],
                        quiet=True,
                    )
                )
            v._commit_all(op, plans)

        v._checked(op, mod, run)

    def remove_param(self, name: str) -> None:
        v, mod, op = self.vet, self._name, "remove_param"
        v._refuse_scope_with_hosts(op, mod)
        self._refuse_name(op, name, [d.name for d in v._info(mod).params])
        paths = self._confirm_instances(op)

        def run() -> None:
            v._refresh_all_dirty()
            info = v._info(mod)
            param = next((p for p in info.params if p.name == name), None)
            if param is None:
                if name in info.param_kinds:
                    raise VetError(
                        f"{op} {mod}: parameter {short(name)} is declared in the module body, not in the "
                        f"parameter port list"
                    )
                v._record(op, mod, "skipped")
                return
            if info.header_has_macros:
                raise VetError(f"{op} {mod}: the module header contains macros, so it cannot be edited safely")
            _refuse_directive(f"{op} {mod}", "parameter", info.params_directive)
            if info.params_close is None or info.params_open is None or param.decl_start < 0:
                raise VetError(f"{op} {mod}: cannot find the parameter port list")
            if param.decl_count > 1:
                raise VetError(
                    f"{op} {mod}: the declaration of {short(name)} declares {param.decl_count} names; "
                    f"edit it by hand or with a raw splice"
                )
            v._refuse_disabled(op, mod, info, name)
            data = v.session.text(info.path)
            decls: list[tuple[int, int]] = []
            for p in info.params:
                if (p.decl_start, p.decl_end) not in decls:
                    decls.append((p.decl_start, p.decl_end))
            at = decls.index((param.decl_start, param.decl_end))
            splices = edit_list(data, decls, {at}, info.params_close, _eol(data))
            if splices is None:
                if data[info.name_end : info.params_open].strip(b" \t\r\n") == b"":
                    splices = [(info.name_end, info.params_close + 1, _list_gap(data, info.params_close))]
                else:
                    splices = [remove_all(data, decls)]
            # ADR-0006 D5
            base = v.session.baseline_snapshot()
            undone = all(name not in base[p].params for p in paths if p in base)
            hosts = v._instances_of(mod)
            plans = [
                _Plan(
                    op,
                    mod,
                    path=info.path,
                    splices=splices,
                    mark=("params", mod),
                    expects=[] if undone else [("param-changed", p, name) for p in paths],
                    cancels=[("param-changed", p, name) for p in paths] if undone else [],
                    check=_Check(("param", mod, name), op, (mod, name)),
                    # the override goes at every instance, so the four-part check of a `set_param` to it
                    # can say nothing; also where the text has no override (a key not there is no error)
                    retires=[("param", host, inst.reach, name) for host, inst in hosts],
                )
            ]
            for host, inst in hosts:
                handle = Instance(v, host, inst.reach)
                handle._guard_overrides(op, inst)
                drop = {i for i, o in enumerate(inst.param_overrides) if o.name == name}
                if not drop:
                    continue
                assert inst.params_close is not None  # noqa: S101 - it has overrides, so a parameter list
                idata = v.session.text(inst.path)
                items = [(o.start, o.end) for o in inst.param_overrides]
                sp = edit_list(idata, items, drop, inst.params_close, _eol(idata))
                if sp is None:
                    sp = [(inst.module_end, inst.params_close + 1, _list_gap(idata, inst.params_close))]
                plans.append(
                    _Plan(op, mod, path=inst.path, splices=sp, mark=("overrides", host, inst.reach), quiet=True)
                )
            v._commit_all(op, plans)

        v._checked(op, mod, run)
