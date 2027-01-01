"""The walk over the design: what a net of a module drives through the modules above it (#241)."""

from __future__ import annotations

from typing import Any

import pyslang

from hdl_vet.slang_adapter.childbody import _below
from hdl_vet.slang_adapter.closure import (
    _Body,
    _children,
    _instance_of,
    _is_output,
    _port_names,
    _register_events,
)
from hdl_vet.slang_adapter.host import _DesignHost
from hdl_vet.slang_adapter.pure import _unfollowed_call

_INTERFACE = pyslang.ast.DefinitionKind.Interface


def _is_input(port: Any) -> bool:
    """Whether the parent can drive `port`."""
    return bool(port.kind != pyslang.ast.SymbolKind.Port or port.direction != pyslang.ast.ArgumentDirection.Out)


def _cannot_follow(scope: Any) -> bool:
    """Whether the logic of `scope` holds a call that is not followed, a black box or a checker."""
    sk = pyslang.ast.SymbolKind
    found: list[Any] = []

    def look(n: Any) -> None:
        if _unfollowed_call(n):
            found.append(n)

    for m in scope:
        if m.kind in (sk.UninstantiatedDef, sk.CheckerInstance):
            return True
        if m.kind in (sk.InstanceArray, sk.GenerateBlock, sk.GenerateBlockArray):
            if not getattr(m, "isUninstantiated", False) and _cannot_follow(m):
                return True
        elif m.kind == sk.Instance:
            for c in m.portConnections:
                if c.port.kind != sk.InterfacePort and c.expression is not None:
                    c.expression.visit(look)
        elif m.kind in (sk.Net, sk.Variable):
            if m.initializer is not None:
                m.initializer.visit(look)
        elif m.kind in (sk.ContinuousAssign, sk.PrimitiveInstance) or (
            m.kind == sk.ProceduralBlock and _register_events(m) is None
        ):
            m.visit(look)
    return bool(found)


class _LoopOps(_DesignHost):
    """`loop_closure`."""

    def loop_closure(self, module: str, net: str) -> frozenset[str]:
        """Every name of `module` that `net` drives, inside the module or through the modules above it (#241).

        To `combinational_closure` it adds what depends on an input, inout or `ref` port that the walk over the
        design reaches. The walk starts at the ports of every instance of `module` that the parent can see, follows
        the logic of each parent with the same rules, goes up, and enters again only the instances above the one it
        started in. A top-level port ends it. It reaches every port when it cannot follow: a parent that holds a
        call that may read more than its arguments,
        a black box, an `alias` or a `force`, an interface that the parent only passes on, a port that is not
        a plain name, or a hierarchical name that goes past a port of the module or leaves a parent.
        """
        inner = self.combinational_closure(module, net)
        instances = {str(s.hierarchicalPath): s for s in self._instances()}
        mine = [p for p, s in instances.items() if s.body.definition.name == module]
        ports: set[str] = set()  # the ports of the module that the walk reaches, by the name in the body
        every = False
        for start in mine:
            found = self._outer_walk(module, start, inner | {net}, instances)
            every = every or found is None
            ports |= found or set()
        every = every or self._bypassed(mine, instances)
        if every:
            for b in (self._body(instances[p]) for p in mine):
                for port in b.portList:
                    ports |= _port_names(port) or {str(p) for p in self._bodies_of(module, b).names}
        outer: set[str] = set()
        for body in self._walk_bodies(module).values():
            outer |= ports & body.names
            outer |= body.closure(ports & body.names)
        return inner | outer

    def _bodies_of(self, module: str, body: Any) -> _Body:
        """The walk data of the elaborated body that stands for `body`."""
        return self._walk_bodies(module)[str(body.hierarchicalPath)]

    def _bypassed(self, mine: list[str], instances: dict[str, Any]) -> bool:
        """Whether a hierarchical name reads or writes past a port of the module, or out of a module above it."""
        above = {p for m in mine for p in instances if m != p and _below(m, {p})}
        interfaces = {p for p, s in instances.items() if s.body.definition.definitionKind == _INTERFACE}
        for ref in self.hierarchical_refs():
            if not ref.signal:
                continue
            owner = max((p for p in instances if _below(ref.target, {p})), key=len, default="")
            if owner == ref.host or (owner in interfaces and owner.rpartition(".")[0] == ref.host):
                continue
            if ref.host in above or any(_below(ref.host, {m}) != _below(ref.target, {m}) for m in mine):
                return True
        return False

    def _outer_walk(
        self, module: str, start: str, driven: set[str] | frozenset[str], instances: dict[str, Any]
    ) -> set[str] | None:
        """The ports of `module` that the walk reaches from the names `driven` of `start`; None for every port."""
        sk = pyslang.ast.SymbolKind
        reached: set[str] = set()
        seeds: dict[str, set[str]] = {}  # per instance above `start`, the names that are reached
        todo: list[str] = []

        def add(path: str, names: set[str]) -> None:
            if names - seeds.get(path, set()):
                seeds.setdefault(path, set()).update(names)
                todo.append(path)

        def up(path: str, names: set[str] | frozenset[str]) -> bool:
            """Leave the instance `path` with the changed names; False when the pin cannot be followed."""
            inst = instances[path]
            above = _instance_of(inst)
            if above not in instances:  # a port of the top
                return True
            parent = instances[above]
            data = self._bodies_of(parent.body.definition.name, self._body(parent))
            key = str(data.body.hierarchicalPath)
            twin = next((c for c in _children(data.body) if str(c.hierarchicalPath) == key + path[len(above) :]), None)
            if twin is None:
                return False
            out: set[str] = set()
            for conn in twin.portConnections:
                inner = _port_names(conn.port)
                # no test of the direction: logic that drives an `input` wire makes it an inout
                if inner is not None and not inner & names:
                    continue
                if inner is None:
                    return False
                if conn.port.kind == sk.InterfacePort:
                    head = self._head_of(conn, key)
                    if head is None:
                        return False
                    out.add(head)
                elif conn.expression is not None:
                    out |= data.reads(conn.expression)
            if out:
                add(above, out & data.names)
            return True

        if not up(start, driven):
            return None
        while todo:
            path = todo.pop()
            inst = instances[path]
            data = self._bodies_of(inst.body.definition.name, self._body(inst))
            key = str(data.body.hierarchicalPath)
            if not data.blind:
                data.blind.append(_cannot_follow(data.body))
            if data.blind[0] or data.fanout is None:  # None: an `alias`, a `force` and the like
                return None
            drives = data.closure(seeds[path])
            here = seeds[path] | drives
            for child in _children(data.body):
                wanted = str(child.body.definition.name) == module
                actual = path + str(child.hierarchicalPath)[len(key) :]
                if not wanted and not _below(start, {actual}):
                    continue
                for conn in child.portConnections:
                    # a child reads the net on an output pin only when another may drive it (PL12)
                    if not _is_input(conn.port) and not data.fed(child, conn):
                        continue
                    inner = _port_names(conn.port)
                    if conn.port.kind == sk.InterfacePort:
                        head = self._head_of(conn, key)
                        hit = head is None or head in here
                    else:
                        hit = conn.expression is not None and bool(data.reads(conn.expression) & here)
                    if not hit:
                        continue
                    if inner is None:
                        return None
                    if wanted:
                        reached |= inner
                    if _below(start, {actual}) and actual != start:
                        add(actual, inner)
            seen = {n for p in inst.body.portList if _is_output(p) for n in _port_names(p) or here}
            if not up(path, drives | (seeds[path] & seen)):
                return None
        return reached

    def _head_of(self, conn: Any, key: str) -> str | None:
        """The name in the body `key` of the interface on the pin `conn`; None when it is not declared there."""
        found = None if conn.ifaceConn is None else conn.ifaceConn[0]
        path = "" if found is None else str(found.hierarchicalPath)
        return path[len(key) + 1 :].split(".")[0].split("[")[0] if path.startswith(f"{key}.") else None
