"""The linters a script can add to the sign-off with `Vet.check_with` (rules VL1-VL14 of the tests)."""

from __future__ import annotations

import contextlib
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path
from typing import NamedTuple

from hdl_vet.output import filelist_text, write_sources
from hdl_vet.session import Result, Session

__all__ = ["ADAPTERS", "lint"]

ADAPTERS = ("verilator",)
_TIMEOUT = 600
# `%Warning-CODE: file:line:col: message`; the context lines that follow it do not match.
_LINE = re.compile(
    r"^%(?:Warning-(?P<code>\w+)|Error(?:-(?P<ecode>\w+))?): (?P<file>.+?):(?P<line>\d+):(?:\d+:)? (?P<msg>.*)$"
)


class _Found(NamedTuple):
    file: str  # relative to the folder of the design's file list
    line: int
    warning: bool
    code: str  # "" for an error without one
    msg: str

    def key(self) -> tuple[str, str, str]:
        """What a warning counts by; the two trees name their own folder differently."""
        return self.code, self.file, self.msg.replace("<input>", "<>").replace("<judged>", "<>")


class _NotRun(Exception):
    pass


# What Verilator's reader of a file list does not take as part of a name: `/*` drops lines up to `*/`.
_SPECIAL = re.compile(r"""\s|/\*|//|['"\\$]""")


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    class _Limits(ctypes.Structure):
        """JOBOBJECT_EXTENDED_LIMIT_INFORMATION."""

        _fields_ = [
            ("process_time", ctypes.c_int64),
            ("job_time", ctypes.c_int64),
            ("flags", wintypes.DWORD),
            ("min_set", ctypes.c_size_t),
            ("max_set", ctypes.c_size_t),
            ("processes", wintypes.DWORD),
            ("affinity", ctypes.c_size_t),
            ("priority", wintypes.DWORD),
            ("scheduling", wintypes.DWORD),
            ("io", ctypes.c_uint64 * 6),
            ("memory", ctypes.c_size_t * 4),
        ]

    class _Started:
        """The processes of a lint, and all they start, in a job object: `taskkill /T` loses orphans."""

        def __init__(self) -> None:
            self._api = api = ctypes.WinDLL("kernel32", use_last_error=True)
            api.CreateJobObjectW.restype = wintypes.HANDLE
            api.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
            api.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
            api.CloseHandle.argtypes = [wintypes.HANDLE]
            self._job = api.CreateJobObjectW(None, None)
            limits = _Limits(flags=0x2000)  # KILL_ON_JOB_CLOSE, so they also end when this process is killed
            if not self._job or not api.SetInformationJobObject(
                self._job, 9, ctypes.byref(limits), ctypes.sizeof(limits)
            ):
                raise ctypes.WinError(ctypes.get_last_error())

        def add(self, proc: subprocess.Popen[bytes]) -> None:
            # shortcut: a child started before this line is outside the job; start suspended if one is ever seen
            self._api.AssignProcessToJobObject(self._job, int(proc._handle))  # type: ignore[attr-defined]

        def end(self) -> None:
            if self._job:
                self._api.CloseHandle(self._job)
                self._job = None

else:

    class _Started:
        """The processes of a lint: each program leads a process group of its own."""

        def __init__(self) -> None:
            self._groups: list[int] = []

        def add(self, proc: subprocess.Popen[bytes]) -> None:
            self._groups.append(proc.pid)

        def end(self) -> None:
            for group in self._groups:
                with contextlib.suppress(OSError):  # no process of the group is left
                    os.killpg(group, signal.SIGKILL)
            self._groups.clear()


def _program() -> str:
    """`HDL_VET_VERILATOR`, else `verilator` of the PATH; absolute, so the folder of the run does not matter."""
    named = os.environ.get("HDL_VET_VERILATOR")
    if named:
        found = shutil.which(named) or named
        return os.path.abspath(found) if os.path.dirname(found) else found
    on_path = shutil.which("verilator")
    # On Windows `which` looks into the current folder first; a program there is not one on the PATH.
    if not on_path or not os.path.isabs(on_path):
        raise _NotRun("no verilator on the PATH, and HDL_VET_VERILATOR is not set")
    return on_path


def _timeout() -> float:
    text = os.environ.get("HDL_VET_VERILATOR_TIMEOUT") or "600"
    try:
        return float(text)
    except ValueError:
        raise _NotRun(f"HDL_VET_VERILATOR_TIMEOUT is not a number: {text!r}") from None


def _execute(args: list[str], cwd: Path, started: _Started) -> tuple[int, str]:
    """The exit status and the output of `args`. Past the timeout, the program and all it started are killed."""
    seconds = _timeout()
    # Files, not pipes: a process that outlives the program cannot keep the read waiting.
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        try:
            if sys.platform == "win32":
                group = subprocess.CREATE_NEW_PROCESS_GROUP
                proc = subprocess.Popen(args, cwd=cwd, stdout=out, stderr=err, creationflags=group)  # noqa: S603
            else:
                proc = subprocess.Popen(args, cwd=cwd, stdout=out, stderr=err, start_new_session=True)  # noqa: S603
        except (OSError, subprocess.SubprocessError) as e:
            raise _NotRun(f"cannot run {args[0]} ({e})") from e
        started.add(proc)
        try:
            status = proc.wait(seconds)
        except subprocess.TimeoutExpired:
            started.end()
            proc.wait()
            raise _NotRun(f"{args[0]} timed out after {seconds:g} seconds") from None
        except BaseException:  # Ctrl-C does not reach another process group
            started.end()
            raise
        out.seek(0)
        err.seek(0)
        return status, (out.read() + b"\n" + err.read()).decode("utf-8", "replace")


def _tree(session: Session, result: Result | None, folder: Path) -> tuple[Path, Path]:
    """Write the input tree (`result` None) or the judged tree below `folder`.

    Gives the file list for Verilator, `folder/design.f`, and the folder of the design's own file list.
    The paths of the design are only inside the first, never on the command line.
    """
    added = {} if result is None else result.added
    fl_rel = write_sources(session, {} if result is None else result.files, added, folder / "t")
    text = filelist_text(session, session.layout_root, list(added), "t/")
    if any(_SPECIAL.search(line) for line in text.splitlines()):  # it could read as an option, or drop files
        raise _NotRun("a file name or a define of the file list holds a space, a quote, `\\`, `$`, `//` or `/*`")
    (folder / "design.f").write_bytes(text.encode())
    return folder / "design.f", folder / "t" / fl_rel.parent


def _run(program: str, top: str | None, filelist: Path, base: Path, started: _Started) -> tuple[list[_Found], str]:
    """What Verilator says of the tree of `filelist`, and why the run failed ("" when it did not)."""
    folder = filelist.parent
    if top is not None and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_$]*", top):
        raise _NotRun(f"the top {top!r} is not a plain name")  # it goes to the command line
    tops = [] if top is None else ["--top-module", top]
    status, output = _execute(
        [program, "--lint-only", "-Wall", "-Wno-fatal", *tops, "-F", str(filelist)], folder, started
    )

    def clean(text: str) -> str:
        for path in (folder / "t", folder):
            text = text.replace(str(path), f"<{folder.name}>").replace(path.as_posix(), f"<{folder.name}>")
        return text

    lines = output.splitlines()
    found = []
    for text in lines:
        if not (m := _LINE.match(text)):
            continue
        file = m["file"]
        with contextlib.suppress(ValueError):  # another drive on Windows
            full = Path(os.path.realpath(folder / file))
            if full.is_relative_to(os.path.realpath(folder / "t")):
                file = Path(os.path.relpath(full, os.path.realpath(base))).as_posix()
        code = m["code"] or m["ecode"] or ""
        found.append(
            _Found(clean(file).replace("\\", "/"), int(m["line"]), m["code"] is not None, code, clean(m["msg"]))
        )
    failed = ""
    if status != 0:
        first = next((t for t in lines if t.startswith("%Error")), "")
        failed = f"{program} ended with exit status {status}" + (f": {clean(first)}" if first else "")
    return found, failed


def _diff(session: Session, result: Result, work: Path, started: _Started) -> list[str]:
    try:
        program = _program()
        before_list, before_base = _tree(session, None, work / "input")
        after_list, after_base = _tree(session, result, work / "judged")
        before, failed = _run(program, session.top, before_list, before_base, started)
        error = next((f for f in before if not f.warning), None)
        if error:
            code = f" {error.code}" if error.code else ""
            raise _NotRun(f"error{code} in the input design at {error.file}:{error.line}: {error.msg}")
        if failed:
            raise _NotRun(failed)
        after, failed = _run(program, session.top, after_list, after_base, started)
        new = [f for f in after if not f.warning]
        if failed and not new:
            raise _NotRun(failed)
    except (_NotRun, OSError, ValueError) as e:  # OSError, ValueError: a tree cannot be written
        return [f"verilator: not run: {e}"]
    # A warning counts by code, file and message; the ones past the count of the input are the later lines.
    old = Counter(f.key() for f in before)
    for f in sorted(f for f in after if f.warning):
        if old[f.key()] > 0:
            old[f.key()] -= 1
        else:
            new.append(f)
    notes = []
    for f in sorted(new):
        what = "warning" if f.warning else "error"
        code = f" {f.code}" if f.code else ""
        notes.append(f"verilator: new {what}{code} at {f.file}:{f.line}: {f.msg}")
    return notes


def lint(session: Session, result: Result) -> list[str]:
    """The notes of the Verilator lint diff between the input design and the design of `result`.

    Both trees are written to a temporary folder; the input tree from the bytes the session started with,
    so a restored session needs no files on disk. Never raises for a problem of the tool.
    """
    try:
        started = _Started()
        work = Path(tempfile.mkdtemp(prefix="hdl-vet-lint-")).resolve()
    except OSError as e:
        return [f"verilator: not run: {e}"]
    notes: list[str] = []
    try:
        notes = _diff(session, result, work, started)
    finally:
        notes.extend(_remove(work))
        started.end()  # what a program left behind
    return notes


def _remove(folder: Path) -> list[str]:
    """Remove `folder`; a note when it stays. A process that was just killed can hold it for a moment."""
    for _ in range(10):
        try:
            shutil.rmtree(folder)
            return []
        except OSError:
            time.sleep(0.1)
    return [f"verilator: could not remove {folder}"]
