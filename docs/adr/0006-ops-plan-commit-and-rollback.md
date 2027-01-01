# ADR-0006: The plan, the commit and the rollback of an operation

## Status

Recorded on 2026-12-01 from comments in the code.

## Context

A checked operation runs its body inside `Vet._begin` and `Vet._rollback`. The body can be tried again after a re-load, so it must only read what the checkpoint does not hold. Changes that the checkpoint does not hold go on the plan as data and are applied at the commit. Several operations also cancel the work of an earlier operation of the same run (issue #57).

## Decisions

### D1: What a checked body may change

A checked operation body may change anything that `Vet._begin` and `Vet._rollback` restore. These take back the text, the queue, the stages, the expectations, the added files, the loaded design, `log`, `notes`, `_checks`, `_swapped` and the tail of `_drove`. A refusal or a rolled-back group restores a mutation of any of these. The operation `remove_instance` relies on that for `drop_expects`, `_drop_registered` and `_drove` (issue #95: checked, not reachable). The rule is narrower than "only read", which an earlier comment said. Anything the checkpoint does not hold must go on the plan instead. So must a decision that the body would otherwise make twice. The inverses for an operation that undoes one of this run are data on the plan (see `_commit`). They are not something the operation does while it looks at the design.

Where: `src/hdl_vet/ops/common.py`

### D2: Putting back the first module is no change

The first module of each instance is the one of the design that the session started from. Putting it back is no change. So the expectation is not made, and the earlier ones go.

Where: `src/hdl_vet/ops/replace_module.py`

### D3: remove_port cancels a port that this run added

An expectation of port-added means that this run added the port. The add and the removal cancel, and neither change can be seen. The cancel goes on the plan as data that is applied at the commit. The reason is that `run` can be tried again after a re-load, so it must only read (#57). A real removal still expects port-removed when the design that the session started from had the port.

Where: `src/hdl_vet/ops/module.py`

### D4: remove_port retires the check of a connect to the port

When `remove_port` removes the connections of the port, the check of a `connect` to that port can say nothing any more. The check is retired. The retirement is data on the plan, applied at the commit, so that a refusal later in the loop does not lose the check. The expectation of that `connect` is forgotten only when the first design had no such connection (#57).

Where: `src/hdl_vet/ops/module.py`

### D5: The baseline decides whether an add and a remove of a parameter cancel

If this run added the parameter, the add and the remove cancel (#57). The baseline decides this and not an expectation. The reason is that `_expect_param` also registers param-changed for a change that stays.

Where: `src/hdl_vet/ops/module.py`

### D6: A nested group

A nested group is part of the outer group and is compared at the end of the outer group. It is taken back on its own when it fails.

Where: `src/hdl_vet/ops/vet.py`

### D7: A refused re-load puts everything back

When the re-load of the edited text is refused (`AdapterError`), `_refresh` puts the text, the queue, the offset maps and the waiting splices back. Otherwise the text would be ahead of the loaded design. A script that caught the error would then plan its next edit on a model that no longer matches the text.

Where: `src/hdl_vet/session.py`
