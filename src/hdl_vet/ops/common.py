"""Errors and the records the operations share."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path


def _exact(name: str) -> str:
    """`name` as a pattern that `fnmatchcase` matches only against itself."""
    return re.sub(r"([*?\[])", lambda m: f"[{m.group(1)}]", name)


def cut(text: str) -> str:
    """`text` cut at 200 characters: a refusal must not hold the whole of a long text."""
    return text if len(text) <= 200 else text[:200] + "..."


def short(v: object) -> str:
    """`repr` of a value, cut."""
    return cut(repr(v))


class VetError(Exception):
    """A request that cannot be carried out."""


class DriftError(VetError):
    """The design is in neither the "before" nor the "after" state the operation knows."""


@dataclass(frozen=True)
class OpRecord:
    op: str
    target: str
    status: str  # "applied" | "skipped" | "cancelled" (the sign-off decides the last one)
    # The thing of an add, a remove or a replace, for the pairing at the sign-off. Not stored in an archive.
    _key: tuple[str, ...] | None = field(default=None, compare=False, repr=False)


@dataclass(frozen=True)
class _Check:
    """A post-condition as plain data: `kind` names its evaluator, `args` are the strings it needs.

    `key` is the target: a later check with the same key replaces the earlier one. Nothing here
    is a closure, so a session can be saved with its checks and evaluate them after a restore.
    """

    key: tuple[str, ...]
    kind: str
    args: tuple[str | None, ...]


@dataclass
class _Plan:
    """What one underlying operation will do; `_commit` queues it and registers the rest."""

    op: str
    target: str
    skip: bool = False
    path: Path | None = None
    splices: list[tuple[int, int, bytes]] = field(default_factory=list)
    mark: tuple[str, ...] | None = None
    added: tuple[str, str, tuple[str, str]] | None = None  # (module, name, (kind, text))
    expects: list[tuple[str, str, str]] = field(default_factory=list)
    permits: list[tuple[str, str, str]] = field(default_factory=list)
    attr_permits: list[str] = field(
        default_factory=list
    )  # paths where an attribute change is allowed (not `instance:`)
    decl_permits: list[str] = field(default_factory=list)  # paths where a declaration change is allowed, and below
    check: _Check | None = None
    # ADR-0006 D1
    cancels: list[tuple[str, str, str]] = field(default_factory=list)  # expectations to forget
    retires: list[tuple[str, ...]] = field(default_factory=list)  # keys of checks to drop at the commit
    forgets: list[str] = field(default_factory=list)  # paths whose required expectations (and below) go
    drops: tuple[str, str] | None = None  # (module, instance) whose registered checks go
    drove: list[tuple[str, str]] = field(default_factory=list)  # (module, signal) pairs this edit stops driving
    quiet: bool = False  # part of an operation whose first plan is logged


@dataclass(frozen=True)
class _VetState:
    """What a rollback of the Vet restores besides the session (see `Vet._begin`)."""

    session: object
    log: int
    notes: int
    checks: list[_Check]
    swapped: dict[tuple[str, str], set[str]]
    drove: int
