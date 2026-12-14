"""The default of a type parameter, rewritten in a copy of a module, and the check that the copy means the same type.

The engine gives parameters to Yosys as values only, so a module that an instance sets to another type is read from
a copy whose default of that type parameter is the type (`tests/ops/test_type_params.py`, rules P2, P4, P6).
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from pathlib import Path

from hdl_vet.filelist import Filelist
from hdl_vet.slang_adapter.api import load
from hdl_vet.slang_adapter.records import AdapterError, ModuleInfo


def retype(info: ModuleInfo, data: bytes, types: Mapping[str, str]) -> bytes:
    """`data`, the text of the file of `info`, with the default of each type parameter of `types` replaced.

    Raises AdapterError, with the name of the parameter, where the default is not a plain text of the parameter
    port list: a name that is not there, no default, a macro or a directive.
    """
    if info.params_directive is not None:
        raise AdapterError(f"the default of the type parameter {', '.join(types)} of {info.name} is in a directive")
    where = {p.name: p for p in info.params}
    for name in types:
        found = where.get(name)
        if found is None:
            raise AdapterError(f"the type parameter {name} of {info.name} is not in its parameter port list")
        if found.default is None:
            raise AdapterError(f"the type parameter {name} of {info.name} has no default to replace")
        span = data[found.start : found.end]
        if b"`" in span or "`" in found.default or not re.match(rb"%s\s*=" % re.escape(name.encode()), span):
            raise AdapterError(f"the default of the type parameter {name} of {info.name} is in a macro")
    for name in sorted(types, key=lambda n: -where[n].start):  # from the end, so that the offsets hold
        data = data[: where[name].start] + f"{name} = {types[name]}".encode() + data[where[name].end :]
    return data


def type_keys(
    files: Sequence[Path | str],
    incdirs: Sequence[Path | str],
    defines: Mapping[str, str | None],
    module: str,
    values: Mapping[str, str],
) -> dict[str, str]:
    """The type behind the aliases of each type parameter of `module` when it is the top, at `values`, as the
    compiler elaborates it (the defaults, resolved from where the header is). `values` are as for the option `-G`."""
    paths = [Path(f).resolve() for f in files]
    listing = Filelist(
        paths, [Path(d).resolve() for d in incdirs], dict(defines), paths[0].parent if paths else Path.cwd()
    )
    got = load(listing, module, param_overrides=dict(values)).type_parameters(module).get(module, {})
    return {name: key for name, (_, key, _) in got.items() if "<unknown" not in key}


def unequal_types(
    files: Sequence[Path | str],
    incdirs: Sequence[Path | str],
    defines: Mapping[str, str | None],
    module: str,
    values: Mapping[str, str],
    wanted: Mapping[str, str],
) -> str | None:
    """The first type parameter of `module` that does not have the type of `wanted` when it is the top, as text.

    `wanted` is name -> the type behind the aliases. None means that every one has it. A type that slang cannot
    read is not equal to anything.
    """
    got = type_keys(files, incdirs, defines, module, values)
    return next((name for name, key in wanted.items() if got.get(name) != key), None)
