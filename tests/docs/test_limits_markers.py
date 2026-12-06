"""Every stated limit names the test that shows it (issue #106, stage 1).

The chapter on limits of the manual (`docs/manual/chapters/limits.tex`) says what hdl-vet does not
see, refuses, or answers wrongly. A limit that no test shows can stop being true without anybody
noticing: the text then promises a refusal that is gone, or hides a hole that has moved. So each
item of the chapter carries a marker that names its test.

OWNER DECISIONS (2026-11-21, 2026-11-27, 2026-11-29)

- No item lacks a marker. The rule comes in stages: first the marker and this test, then the
  sections of the chapter one by one, each with the tests that it lacks.
- One marker for each item, not for each claim in it.
- The marker is a comment under the item. It is not printed.
- An item whose claim a test shows only in part is `open` until a sharper test is written.

THE MARKER

An item is every `\\item` of the chapter, also one of a list inside another item. Its marker is a
comment line between the item and the next `\\item` (or the end of the chapter) that starts with
`% pinned: `, with the indentation of the text of the item:

    % pinned: tests/equiv/test_equiv_loop.py::test_a_loop_in_the_gate_is_an_error
    % pinned: tests/equiv/test_equiv_loop.py::test_a_loop_in_the_gate_is_an_error,
    %   tests/equiv/test_equiv_loop.py::test_a_loop_in_the_gold_alone_is_an_error
    % pinned: none (it is about a platform)
    % pinned: open

A marker with many tests can go on over the next comment lines, each starting with `%   `.
An item that only leads into a list of items below it is `none (it leads into the list below)`.

RULES

M1  Every item has exactly one marker.
M2  A marker is `open`, or `none (` a reason `)`, or one or more tests separated by commas. A test
    is written `tests/<folder>/<file>.py::<function>`.
M3  Every test that a marker names exists: the file is there, and it defines the function.
M4  The number of `open` markers is the number `OPEN` below. It can only go down: a pull request
    that pins an item lowers it, and no pull request raises it. A new item of the chapter comes
    with its test.
M5  `none` is for an item with nothing that a test of this suite can observe: prose, a platform
    that CI does not have, the version of a tool, a design too large to run. The reason says
    which. The number of `none` markers is `NONE` below, and it does not go up without a reason
    in the pull request.

STATED LIMITS

- A marker says that a test shows the item. This file checks that the test exists, not that it
  shows what the item says. That is read by a person, or by a review, when the marker is written.
- An item with several claims can name a test for one of them only. Nothing here counts claims.
"""

from __future__ import annotations

import re

from repo import REPO

CHAPTER = REPO / "docs" / "manual" / "chapters" / "limits.tex"
OPEN = 27  # stage 1 found 77 of 127 items; goes down, or up by a new item that a review found (#178)
NONE = 10
TEST = re.compile(r"tests/[a-z]+/test_[a-z0-9_]+\.py::test_[A-Za-z0-9_]+\Z")


def items() -> list[tuple[int, str, list[str]]]:
    """Each item as (line number, title, its marker texts)."""
    found: list[tuple[int, str, list[str]]] = []
    lines = CHAPTER.read_text(encoding="utf-8").splitlines()
    for number, line in enumerate(lines, 1):
        text = line.strip()
        if text.startswith("\\item"):
            found.append((number, text[len("\\item") :].strip()[:40], []))
        elif found and text.startswith("% pinned: "):
            found[-1][2].append(text[len("% pinned: ") :].strip())
        elif found and found[-1][2] and line.lstrip(" ").startswith("%   "):
            found[-1][2][-1] += " " + text[1:].strip()
    return found


def named(marker: str) -> list[str]:
    return [part.strip() for part in marker.split(",")]


def test_every_item_has_one_marker():
    """M1."""
    found = items()
    assert len(found) >= 120
    wrong = [f"line {number}: {title}: {len(markers)} markers" for number, title, markers in found if len(markers) != 1]
    assert wrong == []


def test_a_marker_has_one_of_three_forms():
    """M2, M5."""
    wrong = []
    for number, title, markers in items():
        for marker in markers:
            if marker == "open" or re.fullmatch(r"none \(\S[^()]*\)", marker):
                continue
            if not all(TEST.match(test) for test in named(marker)):
                wrong.append(f"line {number}: {title}: {marker}")
    assert wrong == []


def test_every_named_test_exists():
    """M3."""
    missing = []
    for number, title, markers in items():
        for marker in markers:
            if marker == "open" or marker.startswith("none ("):
                continue
            for test in named(marker):
                path, _, function = test.partition("::")
                file = REPO / path
                if not file.is_file() or not re.search(rf"^def {function}\(", file.read_text(encoding="utf-8"), re.M):
                    missing.append(f"line {number}: {title}: {test}")
    assert missing == []


def test_the_open_markers_only_go_down():
    """M4, M5."""
    markers = [marker for _, _, found in items() for marker in found]
    assert sum(1 for marker in markers if marker == "open") == OPEN
    assert sum(1 for marker in markers if marker.startswith("none (")) == NONE
