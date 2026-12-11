"""Path helpers shared by the command line, the output writer and the project file."""

from __future__ import annotations

import os
from pathlib import Path

__all__ = ["Spelling", "same_file", "within"]


def same_file(a: Path, b: Path) -> bool:
    """True when `a` and `b` are one file or one directory on disk.

    `Path.resolve()` expands symlinks and `..`, but it does not canonicalise case, so on
    a case-insensitive filesystem two spellings of one name compare as different. It also
    cannot tell that two names are one file through a hard link. The filesystem's own
    identity for the two answers both, so it is asked whenever the spellings differ.
    """
    a, b = Path(a), Path(b)
    if a.resolve() == b.resolve():
        return True
    try:
        return os.path.samefile(a, b)
    except OSError:  # one of them is missing, or its directory cannot be read
        return False


def within(path: Path, parent: Path) -> bool:
    """True when `path` is `parent` or lies under it (both resolved first).

    Spellings that differ are put to the filesystem with `same_file`, so a path that
    names the tree in another case, or through a hard link, is still placed inside it.
    """
    path, parent = Path(path).resolve(), Path(parent).resolve()
    if path == parent or parent in path.parents:
        return True
    # ADR-0010 D2
    return any(same_file(step, parent) for step in (path, *path.parents))


class Spelling:
    """Spells whole paths as the file system holds them, remembering what it has listed.

    It walks every part, so a directory named in another case is spelled as on disk too
    (#125: the include lookup spelled only the last part). The cost is the question: asking for each
    part of each path lists one directory again for every file in it, which measured five
    times the cost of reading a file list of 500 sources. One instance shared over a whole
    read lists each directory once instead, and measured under a tenth of that.
    """

    def __init__(self) -> None:
        self._held: dict[Path, frozenset[str]] = {}
        self._known: dict[Path, Path] = {}

    def _names(self, directory: Path) -> frozenset[str]:
        names = self._held.get(directory)
        if names is None:
            try:
                names = frozenset(entry.name for entry in os.scandir(directory))
            except OSError:  # gone, or not readable: the spelling given is all there is
                names = frozenset()
            self._held[directory] = names
        return names

    def __call__(self, path: Path) -> Path:
        path = Path(path)
        known = self._known.get(path)
        if known is not None:
            return known
        parent = path.parent
        if parent == path:  # a root; nothing above it to ask
            out = path
        else:
            real_parent = self(parent)
            held = self._names(real_parent)
            name = path.name
            if name not in held:
                folded = name.casefold()
                # ADR-0010 D1
                name = next((n for n in sorted(held) if n.casefold() == folded), name)
            out = real_parent / name
        self._known[path] = out
        return out
