"""The bodies that the driver analysis looked at (#269).

slang analyses one body for each set of parameter values. Below a shared parent (`m1` beside `m0`) the
instances have bodies of their own that it never looked at, and `getDrivers` gives nothing there. Every
question to the driver analysis goes to the body that `_body` gives.
"""

from __future__ import annotations

from typing import Any

import pyslang

from hdl_vet.slang_adapter.facts import _children
from hdl_vet.slang_adapter.host import _DesignHost
from hdl_vet.slang_adapter.records import AdapterError, Driver, NotAnalysed


def _values(body: Any) -> list[str]:
    """The values of the value parameters.

    A type parameter is left to slang, which shares the parent: its type prints under the typedef name of one
    parent, and a type declared in a shared parent is another object in each copy.
    """
    return [str(p.value) for p in body.parameters if p.kind == pyslang.ast.SymbolKind.Parameter]


class _AnalysedOps(_DesignHost):
    def _looked_at(self, body: Any) -> bool:
        return self._analyze().getAnalyzedScope(body) is not None

    def _copy_of(self, inst: Any) -> Any:
        """The instance that `inst` is a copy of below a shared parent, in the parent's analysed body; else None."""
        if self._looked_at(inst.body):
            return None
        scope = inst.parentScope.containingInstance
        if scope is None:  # a top
            return None
        if self._by_path is None:
            self._by_path = {str(s.hierarchicalPath): s for s in self._instances()}
        path = str(scope.hierarchicalPath)
        body = self._body(self._by_path[path])
        if str(body.hierarchicalPath) == path and self._looked_at(scope):
            return None  # the parent is not a copy
        rel = str(inst.hierarchicalPath)[len(path) :]
        base = str(body.hierarchicalPath)
        return next((c for c in _children(body) if str(c.hierarchicalPath) == base + rel), None)

    def _body(self, inst: Any) -> Any:
        """The analysed body that answers for the instance `inst`; `NotAnalysed` when there is none."""
        key = str(inst.hierarchicalPath)
        found = self._body_cache.get(key)
        if found is None:
            found = inst.canonicalBody or inst.body
            if not self._looked_at(found):
                twin = self._copy_of(inst)
                found = None if twin is None else twin.canonicalBody or twin.body
                if (
                    found is None
                    or not self._looked_at(found)
                    or found.definition.name != inst.body.definition.name
                    or _values(found) != _values(inst.body)
                ):
                    raise NotAnalysed(f"{key}: the driver analysis did not look at it, so its drivers cannot be told")
            self._body_cache[key] = found
        return found

    def _module_bodies(self, module: str) -> dict[str, Any]:
        """The analysed bodies of `module`, by hierarchical path; empty when it has no instance."""
        bodies: dict[str, Any] = {}

        def one(sym: Any) -> None:
            if sym.body.definition.name == module:
                body = self._body(sym)
                bodies.setdefault(str(body.hierarchicalPath), body)

        self._visit_instances(one)
        return bodies

    def _analysed_bodies(self, module: str) -> dict[str, Any]:
        """`_module_bodies`; `AdapterError` when `module` has no instance. For a question on drivers."""
        bodies = self._module_bodies(module)
        if not bodies:
            raise AdapterError(f"module {module!r} is not elaborated under the top")
        return bodies

    def _canonical_bodies(self, module: str) -> dict[str, Any]:
        """The canonical body of every distinct parameterisation of `module`, by hierarchical path.

        For a question on names and types. A body below a shared parent is here too, and has no drivers.
        """
        bodies: dict[str, Any] = {}

        def one(sym: Any) -> None:
            if sym.body.definition.name == module:
                body = sym.canonicalBody or sym.body
                bodies.setdefault(str(body.hierarchicalPath), body)

        self._visit_instances(one)
        if not bodies:
            raise AdapterError(f"module {module!r} is not elaborated under the top")
        return bodies

    def drivers_of(self, hier_path: str) -> list[Driver]:
        symbol = self._comp.getRoot().lookupName(hier_path)
        if symbol is None:
            raise AdapterError(f"no such hierarchical name: {hier_path}")
        try:
            drivers = [*self._analyze().getDrivers(symbol)]
            scope = symbol.parentScope.containingInstance
            # a signal of a copy has no driver of its own: ask the one it is a copy of
            if not drivers and scope is not None and not self._looked_at(scope):
                base = str(scope.hierarchicalPath)
                inst = next(i for i in self._instances() if str(i.hierarchicalPath) == base)
                if scope.definition.definitionKind == pyslang.ast.DefinitionKind.Interface:
                    # only the copy below a shared parent: a sibling instance is written by other code
                    original = self._copy_of(inst)
                    body = None if original is None else original.body
                else:
                    body = self._body(inst)
                if body is not None:
                    twin = body.lookupName(str(symbol.hierarchicalPath)[len(base) + 1 :])
                    if twin is None:
                        raise NotAnalysed(f"{hier_path}: the driver analysis did not look at it")
                    drivers = [*self._analyze().getDrivers(twin)]
        except TypeError as e:
            raise AdapterError(f"{hier_path}: not a net or variable, so it has no drivers") from e
        return [Driver(bool(d.isInputPort)) for d in drivers]

    def _view(self, inst: Any) -> Any:
        """The instance to read the drivers of an interface pin of `inst` from.

        The copied one, when `inst` and every interface on its pins are copies: the writes to an interface
        that the shared subtree holds are seen only there. Else `inst`: what writes an interface from
        outside is recorded on the interface itself.
        """
        twin = self._copy_of(inst)
        if twin is None:
            return inst
        conns = [c for c in inst.portConnections if c.port.kind == pyslang.ast.SymbolKind.InterfacePort]
        copied = all(
            getattr(c.ifaceConn[0], "kind", None) == pyslang.ast.SymbolKind.Instance
            and self._copy_of(c.ifaceConn[0]) is not None
            for c in conns
        )
        return twin if conns and copied else inst
