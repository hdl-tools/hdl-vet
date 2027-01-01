"""Typing only: what the mixins of `Design` use from the class they are mixed into."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Any

    from hdl_vet.slang_adapter.closure import _Body
    from hdl_vet.slang_adapter.records import Diag, HierRef, InstanceSite, InstanceSnap, ModuleInfo


class _DesignHost:
    """Typing only: what the mixins of `Design` use from the class they are mixed into."""

    if TYPE_CHECKING:
        _analysis: Any
        _bag: Any
        _body_cache: dict[str, Any]
        _by_path: dict[str, Any] | None
        _comp: Any
        _diags: list[Diag] | None
        _engine: Any
        _gate_snap: dict[str, InstanceSnap] | None
        _ifc_ports: dict[str, frozenset[str]]
        _facts: dict[str, Any] | None
        _instance_cache: tuple[Any, ...] | None
        _modules: dict[str, ModuleInfo]
        _sm: Any
        _snap: dict[str, InstanceSnap] | None
        _spans: list[tuple[Path, int, int, str]] | None
        _trees: dict[Path, Any]
        _udps: frozenset[str] | None
        _walks: dict[str, dict[str, Any]]
        _read_cache: dict[tuple[str, int, int], dict[str, set[tuple[str, bool]]]]
        _scope_cache: dict[str, tuple[set[str], dict[str, set[tuple[str, bool]]]]]
        _below_cache: dict[str, list[Any]]
        _paths_cache: list[tuple[str, Any]] | None
        _inner: dict[str, frozenset[str]]
        _reads: dict[str, tuple[set[str], bool]]
        _entered: set[str] | None
        _unused: list[Diag] | None

        def _analyze(self) -> Any: ...

        def _body(self, inst: Any) -> Any: ...

        def _analysed_bodies(self, module: str) -> dict[str, Any]: ...

        def _bodies_below(self, module: str) -> list[Any]: ...

        def _label_at(self, loc: Any, mod: Any, leave_out_module: bool) -> str | None: ...

        def _canonical_bodies(self, module: str) -> dict[str, Any]: ...

        def _view(self, inst: Any) -> Any: ...

        def _buffer_path(self, buffer: Any) -> Path | None: ...

        def unfollowed_path(self, module: str, text: str) -> bool: ...

        def _conditional(self, body: Any, sym: Any, scoped: bool, unit: bool = False) -> str | None: ...

        def _instances(self, exhaustive: bool = False) -> tuple[Any, ...]: ...

        def _original(self, loc: Any) -> Any: ...

        def _plain(self, node: Any) -> bool: ...

        def _sites_of(self, inst: Any, plain: bool | None = None) -> list[InstanceSite]: ...

        def _udp_names(self) -> frozenset[str]: ...

        def _visit_instances(self, fn: Any) -> None: ...

        def _walk_bodies(self, module: str) -> dict[str, _Body]: ...

        def combinational_closure(self, module: str, net: str) -> frozenset[str]: ...

        def hierarchical_refs(self) -> list[HierRef]: ...
