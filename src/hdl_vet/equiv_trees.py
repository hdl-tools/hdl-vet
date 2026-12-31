"""The input design and the edited design as files for the engine, in the layout of the real tree.

`hdl_vet.prove` compares them. A comparison can add files of its own to the copies: the package of a type
parameter, or the wrapper of a module with interface ports (`hdl_vet.equiv_wrap`).
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hdl_vet import equiv
from hdl_vet.slang_adapter import AdapterError, Design
from hdl_vet.slang_adapter.assertions import blank_assertions
from hdl_vet.slang_adapter.typeparams import (
    cannot_compare,
    define_types,
    read_as_yosys,
    retype,
    type_defaults,
    unequal_types,
)

if TYPE_CHECKING:
    from hdl_vet.session import Session

__all__ = ["Trees"]


def _one_line_header(text: bytes) -> bool:
    """True when `text` is the header line of the sign-off: its mark, and no line break but the last one."""
    from hdl_vet.session import HEADER_MARK

    body = text[2:] if text.startswith(b"\r\n") else text[1:] if text.startswith(b"\n") else text
    body = body.removesuffix(b"\n").removesuffix(b"\r")
    return body.startswith(HEADER_MARK) and all(0x20 <= byte <= 0x7E for byte in body)


class Trees:
    """The input design and the edited design as files, in the layout of the real tree."""

    def __init__(self, session: Session, folder: Path) -> None:
        self._session = session
        self._folder = folder
        self._pair: tuple[equiv.Source, equiv.Source] | None = None
        self._digest: str | None = None
        self._typed: dict[str, tuple[equiv.Source, equiv.Source]] = {}
        self._copies = 0
        self._named: str | None = None
        self._synth: tuple[Design, ...] | None = None
        self.unblanked: list[str] = []  # the files whose sequence declarations `blank` could not take out
        self._defaults: dict[str, dict[str, tuple[str, str]]] = {}

    def digest(self) -> str:
        """A hash of both sides from the text the session holds (R6, R7), not from the written files."""
        if self._digest is None:
            session = self._session
            root, listing = session.layout_root, session.filelist

            def rel(path: Path) -> str:
                return path.relative_to(root).as_posix()

            def side(text: Any, extra: dict[str, bytes]) -> list[Any]:
                files = [[rel(p), *text(p)] for p in session.files]
                files += [[name, hashlib.sha256(data).hexdigest(), 0] for name, data in sorted(extra.items())]
                return [
                    files,
                    [rel(p) for p in listing.files],
                    [rel(p) for p in listing.incdirs],
                    sorted((k, v) for k, v in listing.defines.items()),
                ]

            def gold(p: Path) -> tuple[str, int]:
                return hashlib.sha256(session.original(p)).hexdigest(), 0

            def gate(p: Path) -> tuple[str, int]:
                data, at = session.text(p), 0
                head = session.header_splice(p)
                if head is not None and _one_line_header(head.text):
                    n = len(head.text)
                    if data[head.start : head.start + n] == head.text:  # leave the header out, keep its place
                        data, at = data[: head.start] + data[head.start + n :], head.start
                return hashlib.sha256(data).hexdigest(), at

            parts = [side(gold, {}), side(gate, dict(session.added))]
            self._digest = hashlib.sha256(json.dumps(parts).encode()).hexdigest()
        return self._digest

    def clean(self, text: str) -> str:
        """`text` with the path of the temporary folder taken out: a file is named by its path in the design."""
        found = text
        for name in ("gold", "gate", *(f"t{n}/{side}" for n in range(self._copies) for side in ("gold", "gate"))):
            for form in self._forms(self._folder / name):
                found = re.sub(re.escape(form) + r"[/\\]?", "", found, flags=re.IGNORECASE)
        for form in self._forms(self._folder):
            found = re.sub(re.escape(form) + r"[/\\]?", "", found, flags=re.IGNORECASE)
        # Any other spelling of the folder, such as the mount point of the Yosys runtime on POSIX.
        other = r"[^\s'\"()]*" + re.escape(self._folder.name) + r"(?:[/\\]t\d+)?(?:[/\\](?:gold|gate))?[/\\]?"
        return re.sub(other, "", found, flags=re.IGNORECASE)

    @staticmethod
    def _forms(path: Path) -> list[str]:
        forms = {path.as_posix(), str(path), path.resolve().as_posix(), str(path.resolve())}
        return sorted(forms, key=len, reverse=True)

    def sources(self) -> tuple[equiv.Source, equiv.Source]:
        if self._pair is None:
            self._pair = (self._write("gold", False), self._write("gate", True))
        return self._pair

    def blank(self, gold: Sequence[dict[Path, set[int]]], gate: Sequence[dict[Path, set[int]]]) -> None:
        """Take the assertions out of the written copies of both sides (#50); never of the user's files.

        `gold` and `gate` say for each reading of a side where each file declares sequences.
        """
        self.sources()
        root, unblanked = self._session.layout_root.resolve(), set()
        for side, readings in (("gold", gold), ("gate", gate)):
            folder = (self._folder / side).resolve()
            declared: dict[str, set[int]] = {}
            for reading in readings:
                for path, places in reading.items():
                    real = path.resolve()  # a reading of Yosys is of a copy
                    base = folder if real.is_relative_to(folder) else root
                    name = real.relative_to(base).as_posix() if real.is_relative_to(base) else path.name
                    declared.setdefault(name, set()).update(places)
            for path in folder.rglob("*"):
                if path.is_file():
                    data, blanked = blank_assertions(path.read_bytes())
                    path.write_bytes(data)
                    name = path.relative_to(folder).as_posix()
                    if blanked >= len(declared.get(name, ())):
                        declared.pop(name, None)
            unblanked |= set(declared)
        self.unblanked = sorted(unblanked)

    def wrapped(self, gold: str, gate: str) -> tuple[equiv.Source, equiv.Source]:
        """Both sides with one more file at the end of the list: the text `gold` and the text `gate`."""
        self._copies += 1
        out = []
        for name, side, text in zip(("gold", "gate"), self.sources(), (gold, gate), strict=True):
            dest = self._folder / f"hdl_vet_wrap{self._copies}_{name}.sv"
            dest.write_text(text, encoding="utf-8")
            out.append(equiv.Source([*side.files, dest], side.incdirs, side.defines))
        return out[0], out[1]

    def synthesis(self, design: Design) -> tuple[Design, ...]:
        """Both sides read a second time as Yosys reads them, as (input design, edited design); () when neither of
        the two designs depends on it (S2). Raises when a reading fails."""
        if self._synth is None:
            session = self._session
            dependent = design.synthesis_dependent() or session.baseline.synthesis_dependent()
            self._synth = read_as_yosys(self.sources(), session.top) if dependent else ()
        return self._synth

    def cannot(self, design: Design, modules: Sequence[str]) -> dict[str, str]:
        """The modules of `modules` that are not compared, with why (S2, S3, S10)."""
        try:
            extra, failed = self.synthesis(design), ""
        except Exception as exc:
            extra, failed = (), f"the designs could not be read as Yosys reads them (SYNTHESIS defined): {exc}"
        return cannot_compare(self._session.baseline, design, extra, failed, modules)

    def defaults(self, module: str, values: dict[str, str]) -> dict[str, tuple[str, str]]:
        """The resolved type of each type parameter of `module` at its default and at `values`, as the compiler
        elaborates the module alone: (the key, the printed type), where both sides and, if the designs are read as
        Yosys reads them (S2), both readings agree on both (S7, S10); {} when it cannot be told."""
        key = json.dumps([module, sorted(values.items())])
        if key not in self._defaults:
            try:
                reads = (False, True)[: 2 if self._synth else 1]
                got = [
                    type_defaults(x.files, x.incdirs, x.defines, module, values, r)
                    for r in reads
                    for x in self.sources()
                ]
                self._defaults[key] = {n: k for n, k in got[0].items() if all(g.get(n) == k for g in got)}
            except Exception:
                self._defaults[key] = {}
        return self._defaults[key]

    def typed(
        self, design: Design, module: str, types: dict[str, str], values: dict[str, str], wanted: dict[str, str]
    ) -> tuple[equiv.Source, equiv.Source]:
        """Both sides with the default of each type parameter in `types` replaced in `module` (P2).

        The name of the type is tried first. Where the module does not read it as the type of the instance, the
        definition of the type is written in a package of a file of its own, the same on both sides (Q2). Each copy
        is then read as the top module at `values`: the type parameter must have the type of `wanted`, else the copy
        is not the instance and AdapterError says which one (P4, P7).
        """
        key = json.dumps([module, sorted(types.items()), sorted(values.items()), sorted(wanted.items())])
        if key not in self._typed:
            sides = self._retyped(design, module, types)
            bad = self._unread(sides, module, values, wanted)
            if bad is not None:
                try:
                    texts, text = define_types(
                        [design, self._session.baseline, *self.synthesis(design)],
                        module,
                        wanted,
                        self._prefix(),
                        [*types],
                    )
                    sides = self._retyped(design, module, texts, text)
                except AdapterError as exc:
                    raise AdapterError(
                        f"the type parameter {', '.join(types)} of {module} cannot be defined in a copy: {exc}"
                    ) from exc
                bad = self._unread(sides, module, values, wanted)
            if bad is not None:
                raise AdapterError(
                    f"the type parameter {bad} of {module} is set to the type {types[bad]}, which the module "
                    "does not read as that type: the check does not cover it"
                )
            self._typed[key] = sides
        return self._typed[key]

    def _retyped(
        self, design: Design, module: str, texts: dict[str, str], definition: str = ""
    ) -> tuple[equiv.Source, equiv.Source]:
        session = self._session
        sub = f"t{self._copies}"
        self._copies += 1
        sides = []
        for name, edited, known in (("gold", False, session.baseline), ("gate", True, design)):
            info = known.module(module)
            data = session.text(info.path) if edited else session.original(info.path)
            side = self._write(name, edited, sub, {info.path: retype(info, data, texts)})
            if definition:  # first in the list, with the text of the one package file on both sides
                dest = self._folder / sub / name / f"{self._prefix()}.sv"
                dest.write_text(definition, encoding="utf-8")
                side = equiv.Source([dest, *side.files], side.incdirs, side.defines)
            sides.append(side)
        return sides[0], sides[1]

    def _unread(
        self, sides: tuple[equiv.Source, equiv.Source], module: str, values: dict[str, str], wanted: dict[str, str]
    ) -> str | None:
        """The first type parameter that a copy does not read as its wanted type."""
        reads = (False, True)[: 2 if self._synth else 1]  # and in the reading of Yosys (S7)
        found = (unequal_types(x.files, x.incdirs, x.defines, module, values, wanted, r) for r in reads for x in sides)
        return next((bad for bad in found if bad is not None), None)

    def _prefix(self) -> str:
        """The name of the file and the start of the names of the packages that the copies add: one that the design
        does not use, in any text, path or define (Q10)."""
        if self._named is None:
            session, root = self._session, self._session.layout_root
            listing = session.filelist
            paths = [p.relative_to(root).as_posix() for p in (*session.files, *listing.files, *listing.incdirs)]
            words = [*paths, *map(str, session.added), *listing.defines, *(v or "" for v in listing.defines.values())]
            texts = [session.original(p) + b"\0" + session.text(p) for p in session.files]
            words += [t.decode("utf-8", "replace") for t in (*texts, *session.added.values())]  # S6
            blob = "\0".join(words).lower()
            name, n = "hdl_vet_types", 0
            while name in blob:
                n += 1
                name = f"hdl_vet_types{n}"
            self._named = name
        return self._named

    def _write(self, name: str, edited: bool, sub: str = "", patch: dict[Path, bytes] | None = None) -> equiv.Source:
        session = self._session
        base = self._folder / sub / name
        root = session.layout_root
        listing = session.filelist
        for path in session.files:
            dest = base / path.relative_to(root)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes((patch or {}).get(path) or (session.text(path) if edited else session.original(path)))
        files = [base / path.relative_to(root) for path in listing.files]
        if edited:
            for out, data in session.added.items():
                dest = base / out
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(data)
                files.append(dest)
        incdirs = [base / path.relative_to(root) for path in listing.incdirs]
        for folder in incdirs:
            folder.mkdir(parents=True, exist_ok=True)
        return equiv.Source(files, incdirs, dict(listing.defines))
