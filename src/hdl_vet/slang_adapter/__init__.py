"""The only package that talks to pyslang (every module of it may import pyslang).

Loads a `.f` file list into a slang compilation and exposes the few capabilities
hdl-vet needs: byte-exact round trip, diagnostics (parse, elaboration and
analysis), elaborated instance counts, instance statements as source byte ranges,
drivers of a hierarchical name, and syntax equivalence.
"""

from __future__ import annotations

from hdl_vet.slang_adapter.api import (
    check_expression,
    checker_instance_refusal,
    has_unrooted_path,
    instance_parameters,
    interface_shapes,
    is_atom,
    is_wiring,
    load,
    parameter_names,
    unfit,
    value_head_identifiers,
    value_identifiers,
    value_member_paths,
)
from hdl_vet.slang_adapter.design import Design
from hdl_vet.slang_adapter.diagnostics import driven_bases
from hdl_vet.slang_adapter.facts import InstanceFacts
from hdl_vet.slang_adapter.loading import LoadCache, equivalent_bytes
from hdl_vet.slang_adapter.loading import _Loader as _Loader
from hdl_vet.slang_adapter.records import (
    AdapterError,
    AssignInfo,
    BindRef,
    ConnInfo,
    DeclInfo,
    Diag,
    Driver,
    DriverDetail,
    InstanceInfo,
    InstanceSite,
    InstanceSnap,
    ModuleInfo,
    NotAnalysed,
    ParamInfo,
    ParamOverride,
    ParseLimitError,
    PinConn,
    PortInfo,
)
from hdl_vet.slang_adapter.text import (
    confined,
    is_simple_identifier,
    meets_directive,
    splice_stays,
    syntax_equivalent,
    tokens,
    tool_directive,
    touches_define,
    unconfined_reason,
)

__all__ = [
    "AdapterError",
    "AssignInfo",
    "BindRef",
    "ConnInfo",
    "DeclInfo",
    "Design",
    "Diag",
    "Driver",
    "DriverDetail",
    "InstanceFacts",
    "InstanceInfo",
    "InstanceSite",
    "InstanceSnap",
    "LoadCache",
    "ModuleInfo",
    "NotAnalysed",
    "ParamInfo",
    "ParamOverride",
    "ParseLimitError",
    "PinConn",
    "PortInfo",
    "check_expression",
    "checker_instance_refusal",
    "confined",
    "driven_bases",
    "equivalent_bytes",
    "has_unrooted_path",
    "instance_parameters",
    "interface_shapes",
    "is_atom",
    "is_simple_identifier",
    "is_wiring",
    "load",
    "meets_directive",
    "parameter_names",
    "splice_stays",
    "syntax_equivalent",
    "tokens",
    "tool_directive",
    "touches_define",
    "unconfined_reason",
    "unfit",
    "value_head_identifiers",
    "value_identifiers",
    "value_member_paths",
]
