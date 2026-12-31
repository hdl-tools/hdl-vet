"""Write the output tree of a signed-off session.

The tree mirrors the input layout (everything under `Session.layout_root`), with
changed files replaced and the file list flattened, plus a `hdl-vet.json`
manifest. A top-level file list outside `layout_root` is written at the top of the
tree under its own name. It is built next to its destination and renamed into place, so a
failure never leaves a partial output directory.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path

from hdl_vet import __version__
from hdl_vet.paths import within
from hdl_vet.session import Result, Session

__all__ = ["OutputError", "write_tree"]


class OutputError(Exception):
    """Raised when the output tree cannot or must not be written."""


def _rel(path: Path, start: Path) -> str:
    return Path(os.path.relpath(path, start)).as_posix()


def filelist_text(session: Session, here: Path, added: Sequence[str] = (), prefix: str = "") -> str:
    """The flattened file list; `here` is the directory it will sit in (input coordinates).

    `added` are the output names of the files a script added: one line each, last.
    """
    fl = session.filelist
    lines = [f"+incdir+{prefix}{_rel(d, here)}" for d in fl.incdirs]
    for name, value in fl.defines.items():
        lines.append(f"+define+{name}" if value is None else f"+define+{name}={value}")
    lines.extend(prefix + _rel(f, here) for f in fl.files)
    lines.extend(prefix + _rel(session.layout_root / name, here) for name in added)
    return "\n".join(lines) + "\n"


def _filelist_place(session: Session) -> Path:
    """The path of the file list in the output tree."""
    path = session.filelist_path
    return path.relative_to(session.layout_root) if within(path, session.layout_root) else Path(path.name)


def _refuse_unfaithful(session: Session, added: Sequence[str]) -> None:
    """Refuse what a tool would read other than written: a list line has no quoting (#254)."""
    fl = session.filelist
    here = (session.layout_root / _filelist_place(session)).parent
    paths = [*fl.files, *(session.layout_root / name for name in added)]
    written = [("path", _rel(p, here), r"""[\s"'$]""") for p in paths]
    written += [("include directory", _rel(d, here), r"""[\s"'$+]""") for d in fl.incdirs]
    written += [("define", n if v is None else f"{n}={v}", r"""[\s"'$]""") for n, v in fl.defines.items()]
    for kind, text, unsafe in written:
        if re.search(unsafe, text):
            raise OutputError(
                f"refusing to write: the {kind} {text!r} holds a blank, a quote, `$` or (in an include "
                "directory) `+`, and tools read such a file list differently"
            )


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write_sources(session: Session, files: Mapping[Path, bytes], added: Mapping[str, bytes], dest: Path) -> Path:
    """The design with the changed `files` and the `added` files, laid out in `dest` as the input tree is.

    Gives the file list, relative to `dest`.
    """
    root = session.layout_root
    for path in session.files:
        to = dest / path.relative_to(root)
        to.parent.mkdir(parents=True, exist_ok=True)
        to.write_bytes(files.get(path, session.original(path)))
    for name, data in added.items():
        to = dest / name
        to.parent.mkdir(parents=True, exist_ok=True)
        to.write_bytes(data)
    for inc in session.filelist.incdirs:
        (dest / inc.relative_to(root)).mkdir(parents=True, exist_ok=True)
    fl_rel = _filelist_place(session)
    (dest / fl_rel).parent.mkdir(parents=True, exist_ok=True)
    (dest / fl_rel).write_bytes(filelist_text(session, (root / fl_rel).parent, list(added)).encode())
    return fl_rel


def write_tree(
    session: Session,
    result: Result,
    outdir: Path,
    scripts: Sequence[tuple[str, str]] = (),
    force: bool = False,
) -> Path:
    if not result.ok:
        raise OutputError("refusing to write: the sign-off did not pass")
    out = Path(outdir)
    tmp: Path | None = None
    backup: Path | None = None
    try:
        target = out.resolve()
        root = session.layout_root
        if within(target, root) or within(root, target):
            raise OutputError(f"{out}: output directory must be separate from the input tree {root}")
        if target.exists():
            if not target.is_dir():
                raise OutputError(f"{out}: exists and is not a directory")
            if any(target.iterdir()) and not force:
                raise OutputError(f"{out}: exists and is not empty (use --force to replace it)")

        _refuse_unfaithful(session, list(result.added))
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = Path(tempfile.mkdtemp(prefix=".hdl-vet-", dir=target.parent))
        fl_rel = write_sources(session, result.files, result.added, tmp)
        changed = {
            path.relative_to(root).as_posix(): {
                "before": _sha(session.original(path)),
                "after": _sha(result.files[path]),
            }
            for path in session.files
            if path in result.files
        }
        added = {name: {"sha256": _sha(data)} for name, data in result.added.items()}
        # Every file of the tree but the manifest: what a later --force may replace without asking.
        listed = sorted(p.relative_to(tmp).as_posix() for p in tmp.rglob("*") if p.is_file())
        manifest = {
            "tool": "hdl-vet",
            "version": __version__,
            "top": session.top,
            "filelist": fl_rel.as_posix(),
            "scripts": [{"name": n, "sha256": h} for n, h in scripts],
            "changed": changed,
            "added": added,
            "enables": [enable.manifest() for enable in result.enables],
            "equivalence": [record.manifest() for record in result.equivalence],
            "waivers": [
                {"operation": op, "waiver": text, "check": record.check}
                for record in result.equivalence
                for op, text in record.waivers
            ]
            + [{"operation": outside.label, "waiver": outside.waiver, "check": None} for outside in result.outside],
            "files": listed,
        }
        (tmp / "hdl-vet.json").write_bytes((json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode())

        if target.exists():
            backup = Path(tempfile.mkdtemp(prefix=".hdl-vet-old-", dir=target.parent))
            backup.rmdir()
            os.rename(target, backup)
        try:
            os.rename(tmp, target)
        except OSError:
            if backup is not None:
                os.rename(backup, target)
                backup = None
            raise
    except (OSError, ValueError) as e:  # ValueError: a path that cannot be expressed relative to another
        if tmp is not None:
            shutil.rmtree(tmp, ignore_errors=True)
        raise OutputError(f"{out}: cannot write the output tree ({e})") from e
    except BaseException:
        if tmp is not None:
            shutil.rmtree(tmp, ignore_errors=True)
        raise
    if backup is not None:
        shutil.rmtree(backup, ignore_errors=True)
    return out
