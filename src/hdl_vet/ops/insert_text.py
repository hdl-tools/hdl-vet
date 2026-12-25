"""`Module.insert_text`: raw text on lines of its own, at a named place of a module.

The rules are the docstring of `tests/ops/test_insert_text.py`. The place is found in the syntax tree through the
adapter; the text is then a raw splice of zero length at that offset, judged as `Vet.splice` judges it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from hdl_vet.ops import args
from hdl_vet.ops.common import VetError, _Plan, short
from hdl_vet.ops.raw import _check_waiver
from hdl_vet.ops.text import _did_you_mean, _eol, _line_start
from hdl_vet.session import SessionError
from hdl_vet.slang_adapter import ModuleInfo, checker_instance_refusal
from hdl_vet.splice import SpliceError

if TYPE_CHECKING:
    from hdl_vet.ops.module import Module

_OP = "insert_text"
_KINDS = ("instance", "declaration", "assign")


def insert_text(module: Module, text: object, before: object, after: object, kind: object, waiver: str | None) -> None:
    """The body of `Module.insert_text`."""
    v, mod = module.vet, module.name
    label = f"{_OP} {mod}"
    v._refuse_scope(_OP, mod)
    _check_waiver(label, waiver)
    args.text(label, "text", text)
    if (before is None) == (after is None):
        raise VetError(f"{label}: give exactly one of before= and after=")
    anchor = before if after is None else after
    args.name(label, "before" if after is None else "after", anchor)
    if not anchor:
        raise VetError(f"{label}: the anchor must be a name or 'endmodule', not an empty text")
    args.name(label, "kind", kind, none=True)
    if kind is not None and kind not in _KINDS:
        raise VetError(f"{label}: kind must be one of {', '.join(map(repr, _KINDS))}, not {short(kind)}")
    if anchor == "endmodule" and (after is not None or kind is not None):
        raise VetError(f"{label}: 'endmodule' is a place for before= alone, without kind=")
    module._confirm_instances(_OP)
    v._refresh()  # the places depend on everything queued
    v._sync()
    info = v._info(mod)
    data = v.session.text(info.path)
    if anchor == "endmodule":
        place = _line_start(data, info.body_end)
        if data[place : info.body_end].strip() != b"":
            raise VetError(f"{label}: endmodule does not start its line")
    else:
        start, end = _statement(label, info, str(anchor), kind)
        if after is None:
            place = _line_start(data, start)
            if data[place:start].strip(b" \t") != b"":
                raise VetError(f"{label}: other text stands in front of {short(anchor)} on its first line")
        else:
            nl = data.find(b"\n", end)
            rest = data[end : len(data) if nl < 0 else nl].strip(b" \t\r")
            # shortcut: a block comment counts only when its first `*/` after the opening is the end of the line
            block = rest.startswith(b"/*") and rest.find(b"*/", 2) == len(rest) - 2
            if nl < 0 or not (rest == b"" or rest.startswith(b"//") or block):
                raise VetError(f"{label}: other text stands behind {short(anchor)} on its last line")
            place = nl + 1
    eol = _eol(data)
    new = str(text).replace("\r\n", "\n").replace("\n", eol.decode()).encode()
    if not new.endswith(eol):
        new += eol
    if before is None:
        same = data[place : place + len(new)] == new
    else:  # the match must start a line: `new` ends with a line end, and `place` starts one
        low = place - len(new)
        same = low >= 0 and data[low:place] == new and (low == 0 or data[low - 1 : low] == b"\n")
    if same:
        v._commit(_Plan(_OP, mod, skip=True))
        return
    if v._scope is not None:
        v._refuse_splice(v._scope, info.path, place, place, new)
    # refused here: once queued, every later reload would fail without naming the operation (#61)
    if why := checker_instance_refusal(v.session.loaded, data[:place] + new + data[place:]):
        raise VetError(f"{label}: {why}")
    try:
        undo = v._judge_splice(info.path, place, place, new, None, waiver)
    except VetError as e:
        prefix = f"splice {info.path.name}: "
        message = str(e)
        raise VetError(label + ": " + message.removeprefix(prefix)) from e
    try:
        v.session._queue_edit(info.path, place, place, new, old=None)
    except (SpliceError, SessionError) as e:
        undo()
        raise VetError(f"{label}: {e}") from e
    v._sync()
    v._all = True
    v._record(_OP, mod, "applied")


def _statement(label: str, info: ModuleInfo, name: str, kind: object) -> tuple[int, int]:
    """The statement range of the one anchor `name`; VetError when it is not one that can be a place."""
    found: dict[str, list[tuple[int, int, str | None, int]]] = {
        "instance": [
            (
                i.stmt_start,
                i.stmt_end,
                i.conn_directive or i.override_directive,
                sum(1 for j in info.instances if (j.stmt_start, j.stmt_end) == (i.stmt_start, i.stmt_end)),
            )
            for i in info.instances
            if i.name == name
        ],
        "declaration": [(d.stmt_start, d.stmt_end, d.directive, d.stmt_count) for d in info.decls if d.name == name],
        "assign": [(a.stmt_start, a.stmt_end, a.directive, a.stmt_count) for a in info.assigns if a.left == name],
    }
    in_header = any(p.name == name for p in info.ports)
    kinds = [k for k in _KINDS if (kind is None or k == kind) and (found[k] or (k == "declaration" and in_header))]
    in_array = any(i.name == name and i.is_array and not i.in_generate for i in info.instances)
    generated = {
        "instance": any(i.name == name and i.in_generate for i in info.instances),
        "declaration": name in info.generate_decls,
        "assign": name in info.generate_assigned,
    }
    array = f"{label}: {short(name)} is an instance array; use a raw splice"
    if in_array and kinds == ["instance"]:
        raise VetError(array)
    if not kinds:
        if kind is not None:
            if generated[str(kind)]:
                raise VetError(f"{label}: {short(name)} is inside a generate block; use a raw splice")
            raise VetError(f"{label}: the module has no {kind} {short(name)}")
        if any(generated.values()):
            raise VetError(f"{label}: {short(name)} is inside a generate block; use a raw splice")
        names = [*(i.name for i in info.instances), *(p.name for p in info.ports), *(d.name for d in info.decls)]
        names += [a.left for a in info.assigns]
        raise VetError(f"{label}: no instance, declaration or assign {short(name)}{_did_you_mean(name, names)}")
    if len(kinds) > 1:
        raise VetError(f"{label}: {short(name)} is {' and '.join(kinds)}; say which with kind=")
    which = kinds[0]
    if which == "declaration" and in_header:
        raise VetError(
            f"{label}: {short(name)} is a port, and a port is no place for text; "
            f'add a port with add_port, or put the text before="endmodule"'
        )
    if len(found[which]) > 1:
        raise VetError(f"{label}: {len(found[which])} {which}s are named {short(name)}; edit them by hand")
    start, end, directive, count = found[which][0]
    if generated[which]:
        raise VetError(f"{label}: {short(name)} is inside a generate block; use a raw splice")
    if start < 0:
        raise VetError(f"{label}: the statement of {short(name)} comes from a macro or an include")
    if directive is not None:
        raise VetError(f"{label}: the statement of {short(name)} holds a {directive} conditional directive")
    if count > 1:
        raise VetError(f"{label}: the statement of {short(name)} holds {count} names; use a raw splice")
    return start, end
