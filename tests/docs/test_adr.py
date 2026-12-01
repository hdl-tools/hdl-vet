"""The decision records in `docs/adr`. Rules and the tests that hold them.

The owner asked for an audit of the `#` comments in `src` and `tests`
(2026-12-01). A comment that recorded an important decision moved into a
decision record, an ADR. The code keeps a pointer at the place, so that a
reader of a check still finds its reason. These rules keep the pointers and
the records together. Without them, a record that is renamed or a decision
that is renumbered leaves a pointer that names nothing, and nobody sees it.

THE RECORDS

A1  A record is a file `docs/adr/NNNN-slug.md`. `NNNN` is four digits. The
    numbers start at 0001 and have no gap. The slug is lower-case words with
    hyphens. The first line is `# ADR-NNNN: ` and a title, with the number of
    the file name. `README.md` is the only other file in the folder.
A2  A record has the sections `## Status`, `## Context` and `## Decisions`,
    in this order. Under `## Decisions`, each decision is a heading
    `### D<n>: ` and a title. The numbers start at 1 and have no gap.
A3  Each decision has one line that starts with `Where: `. The line names, in
    backticks, each file that points to the decision. A path is relative to
    the repository and uses `/`.
A4  `docs/adr/README.md` names every record by its file name.

THE POINTERS

A5  A pointer is a `#` comment in a Python file of `src` or `tests`. It is
    the whole comment: `# ADR-NNNN D<n>`. A comment that holds `ADR-` in any
    other form is an error, so that a pointer cannot hide in prose where
    these tests do not see it. The tests read the comments from the tokens of
    the file. They do not search the text, because a string can hold `ADR-`.
A6  A pointer names a record that exists and a decision that the record has.
A7  The files that point to a decision are the files that its `Where:` line
    names: none more, none fewer. A decision that no file points to is an
    error. This file is not a file of A5 to A7: it shows the form in its text.

WHAT THE TESTS DO NOT CHECK

The tests do not check that the text of a decision is true, or that a
pointer sits at the right line of its file. A reviewer reads that.
"""

from __future__ import annotations

import re
import tokenize
from collections import defaultdict
from pathlib import Path

import pytest

from repo import REPO

ADR = REPO / "docs" / "adr"
RECORD_NAME = re.compile(r"(\d{4})-[a-z0-9]+(?:-[a-z0-9]+)*\.md")
POINTER = re.compile(r"# ADR-(\d{4}) D([1-9]\d*)")
DECISION = re.compile(r"### D(\d+): \S")
THIS_FILE = Path(__file__).resolve()


def records() -> list[Path]:
    return sorted(p for p in ADR.glob("*.md") if p.name != "README.md") if ADR.is_dir() else []


def decisions(record: Path) -> dict[int, set[str]]:
    """The number of each decision of a record, with the files that its `Where:` line names."""
    found: dict[int, set[str]] = {}
    current: int | None = None
    for line in record.read_text(encoding="utf-8").splitlines():
        heading = DECISION.match(line)
        if heading:
            current = int(heading.group(1))
            found[current] = set()
        elif line.startswith("## "):
            current = None
        elif current is not None and line.startswith("Where: "):
            found[current] |= set(re.findall(r"`([^`]+)`", line))
    return found


def comments(path: Path) -> list[tuple[int, str]]:
    with tokenize.open(path) as handle:
        return [(t.start[0], t.string) for t in tokenize.generate_tokens(handle.readline) if t.type == tokenize.COMMENT]


def python_files() -> list[Path]:
    files = [*(REPO / "src").rglob("*.py"), *(REPO / "tests").rglob("*.py")]
    return sorted(p for p in files if p.resolve() != THIS_FILE)


def pointers() -> dict[tuple[int, int], set[str]]:
    """(record, decision) of every pointer, with the files that hold it."""
    found: dict[tuple[int, int], set[str]] = defaultdict(set)
    for path in python_files():
        for _, text in comments(path):
            match = POINTER.fullmatch(text)
            if match:
                found[int(match.group(1)), int(match.group(2))].add(path.relative_to(REPO).as_posix())
    return found


# --- A1 to A4: the records ------------------------------------------------------------


def test_a1_the_folder_holds_records_and_nothing_else():
    assert records(), "docs/adr holds no record"
    assert (ADR / "README.md").is_file()
    assert sorted(p.name for p in ADR.iterdir()) == sorted([*(p.name for p in records()), "README.md"])


def test_a1_the_numbers_start_at_one_and_have_no_gap():
    names = [p.name for p in records()]
    assert all(RECORD_NAME.fullmatch(name) for name in names), names
    assert [int(name[:4]) for name in names] == list(range(1, len(names) + 1))


@pytest.mark.parametrize("record", records(), ids=lambda p: p.name)
def test_a1_the_first_line_has_the_number_of_the_file(record: Path):
    first = record.read_text(encoding="utf-8").splitlines()[0]
    assert re.fullmatch(rf"# ADR-{record.name[:4]}: \S.*", first), first


@pytest.mark.parametrize("record", records(), ids=lambda p: p.name)
def test_a2_a_record_has_its_sections_and_numbered_decisions(record: Path):
    lines = record.read_text(encoding="utf-8").splitlines()
    sections = [line for line in lines if line.startswith("## ")]
    assert sections[:3] == ["## Status", "## Context", "## Decisions"], sections
    start = lines.index("## Decisions")
    later = [i for i, line in enumerate(lines) if line.startswith("## ") and i > start]
    body = lines[start : later[0] if later else len(lines)]
    headings = [line for line in body if line.startswith("### ")]
    assert headings and all(DECISION.match(line) for line in headings), headings
    assert [int(DECISION.match(line).group(1)) for line in headings] == list(range(1, len(headings) + 1))  # type: ignore[union-attr]
    outside = [line for line in lines if line.startswith("### D") and line not in body]
    assert not outside, f"a decision outside the section Decisions: {outside}"


@pytest.mark.parametrize("record", records(), ids=lambda p: p.name)
def test_a3_each_decision_names_files_that_exist(record: Path):
    for number, files in decisions(record).items():
        assert files, f"D{number} has no `Where:` line with a file"
        for name in files:
            assert "\\" not in name and (REPO / name).is_file(), f"D{number} names {name}"


def test_a4_the_index_names_every_record():
    index = (ADR / "README.md").read_text(encoding="utf-8")
    assert [p.name for p in records() if p.name not in index] == []


# --- A5 to A7: the pointers -----------------------------------------------------------


def test_a5_a_comment_with_adr_in_it_is_a_pointer_and_nothing_else():
    wrong = [
        f"{path.relative_to(REPO).as_posix()}:{line}: {text}"
        for path in python_files()
        for line, text in comments(path)
        if "ADR-" in text and not POINTER.fullmatch(text)
    ]
    assert wrong == []


def test_a6_a_pointer_names_a_decision_that_exists():
    known = {(int(record.name[:4]), number) for record in records() for number in decisions(record)}
    assert pointers(), "no file points to a record"
    assert sorted(set(pointers()) - known) == []


def test_a7_the_where_lines_and_the_pointers_agree():
    stated = {
        (int(record.name[:4]), number): files for record in records() for number, files in decisions(record).items()
    }
    found = pointers()
    differ = {
        key: (sorted(stated[key]), sorted(found.get(key, set())))
        for key in stated
        if stated[key] != found.get(key, set())
    }
    assert differ == {}, "decision: (files that Where names, files that point to it)"
