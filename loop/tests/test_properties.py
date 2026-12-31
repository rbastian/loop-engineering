"""Property tests: each test states a rule for all inputs (lpe-3or.8).

Hypothesis generates the inputs and searches for one that breaks the rule.
The gate runs these tests with the "gate" profile in conftest.py. To search
further by hand:

    uv run pytest --hypothesis-profile=explore loop/tests/test_properties.py

Hypothesis fails a @given test that uses a function-scoped fixture, so these
tests use tempfile, unittest.mock.patch and redirect_stdout instead of
tmp_path, monkeypatch and capsys.
"""

import io
import json
import os
import shlex
import tempfile
import threading
from collections.abc import Iterator
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from datetime import UTC, date, datetime
from itertools import pairwise
from pathlib import Path
from unittest.mock import patch

import config
import metrics
import run
import watch
from _loop_toml import write_loop_toml
from hypothesis import given
from hypothesis import strategies as st

# --- loop.toml -------------------------------------------------------------

# The tests restate the four names and the three pairs of paths from the
# design, rather than read them from config.py, so that they check its tables.
NAMES = ("project.bead_prefix", "project.human", "coder.name", "reviewer.name")
ENGINES = config.ALLOWED["coder.engine"]


# Any text, also quotes, spaces, $, backticks and newlines. write_loop_toml quotes
# a value as a JSON string, which writes a character above U+FFFF as two
# surrogate escapes that TOML rejects, so the text stays in the BMP. NUL is
# out of scope.
def text(min_size: int = 0, exclude: str = "") -> st.SearchStrategy[str]:
    """Text that passes the checks of one value: no NUL and no "{{"."""
    alphabet = st.characters(
        max_codepoint=0xFFFF,
        exclude_categories=("Cs",),
        exclude_characters="\x00" + exclude,
    )
    return st.text(alphabet, min_size=min_size).filter(lambda s: "{{" not in s)


VALUE = text()
FILLED = text(min_size=1)
NAME = FILLED.filter(str.strip)
# A path segment that normpath keeps as it is.
SEGMENT = text(min_size=1, exclude="/").filter(lambda s: s not in (".", ".."))
# An absolute path that is not "/" and has no trailing slash.
PATH = st.lists(SEGMENT, min_size=1, max_size=3).map(
    lambda parts: "/" + "/".join(parts)
)
# Empty, or only characters that str.strip removes.
WHITESPACE = st.text(
    st.sampled_from(" \t\n\r\x0b\x0c\x1c\x1d\x1e\x1f\x85\xa0\u2003\u3000")
)


@st.composite
def valid_configs(draw) -> dict[str, str]:
    """Every key path of a loop.toml that check accepts, in both ship modes
    and with every engine."""
    coder = draw(NAME)
    reviewer = draw(NAME.filter(lambda s: s != coder))
    primary = draw(PATH)
    coder_worktree = draw(PATH.filter(lambda p: p != primary))
    reviewer_worktree = draw(PATH.filter(lambda p: p not in (primary, coder_worktree)))
    mode = draw(st.sampled_from(config.ALLOWED["ship.mode"]))
    values = {
        "project.primary": primary,
        "project.bead_prefix": draw(NAME),
        "project.human": draw(NAME),
        "ship.mode": mode,
        "ship.github_account": draw(FILLED) if mode == "pr" else "",
        "coder.name": coder,
        "coder.worktree": coder_worktree,
        "reviewer.name": reviewer,
        "reviewer.worktree": reviewer_worktree,
    }
    for role in ("coder", "reviewer"):
        engine = draw(st.sampled_from(ENGINES))
        needs_model = engine in ("fw", "freehand")
        values[f"{role}.engine"] = engine
        values[f"{role}.model"] = draw(FILLED if needs_model else VALUE)
    return values


@contextmanager
def loop_toml(values: dict[str, str]) -> Iterator[Path]:
    """A temporary loop.toml with VALUES."""
    with tempfile.TemporaryDirectory() as folder:
        yield write_loop_toml(Path(folder) / "loop.toml", values)


def config_errors(values: dict[str, str]) -> list[str]:
    """The error lines of check for a loop.toml with VALUES."""
    with loop_toml(values) as path:
        try:
            config.load(path)
        except config.ConfigError as error:
            return error.errors
    return []


def config_export(values: dict[str, str]) -> str:
    with loop_toml(values) as path:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = config.main(["--file", str(path), "export"])
    assert code == 0, err.getvalue()
    return out.getvalue()


@given(valid_configs())
def test_the_strategy_gives_only_valid_configs(values):
    assert config_errors(values) == []


# Criterion 2.
@given(
    valid_configs(),
    st.sets(st.sampled_from(NAMES), min_size=1),
    st.data(),
)
def test_check_reports_exactly_the_empty_names(values, emptied, data):
    for key in emptied:
        values[key] = data.draw(WHITESPACE, label=key)
    assert config_errors(values) == [
        f"loop.toml: {key}: must not be empty" for key in NAMES if key in emptied
    ]


# Criterion 3. Each pair: the key that starts the error line, then the key it
# must differ from.
PAIRS = (
    ("coder.worktree", "project.primary"),
    ("reviewer.worktree", "project.primary"),
    ("reviewer.worktree", "coder.worktree"),
)
SAME = (
    ("project.primary", "coder.worktree"),
    ("project.primary", "reviewer.worktree"),
    ("coder.worktree", "reviewer.worktree"),
    ("project.primary", "coder.worktree", "reviewer.worktree"),
)


@given(valid_configs(), st.sampled_from(SAME), st.data())
def test_check_reports_each_pair_of_equal_paths(values, same, data):
    shared = values[same[0]]
    for key in same:
        slash = data.draw(st.booleans(), label=f"{key} ends with a slash")
        values[key] = shared + "/" if slash else shared
    assert config_errors(values) == [
        f"loop.toml: {key}: must differ from {other} (got: {values[key]})"
        for key, other in PAIRS
        if key in same and other in same
    ]


# Criterion 4.
@given(valid_configs())
def test_a_shell_reads_back_exactly_the_exported_values(values):
    words = shlex.split(config_export(values))
    pairs = dict(word.split("=", 1) for word in words)
    assert pairs == {name: values[path] for name, path in config.SHELL_NAMES.items()}


# --- metrics.py --since ----------------------------------------------------

CODING_AT = "2026-01-01T10:00:00Z"


def bead_rows(bead_id: str, pr: int) -> list[dict]:
    """A bead with a PR, and its first loop -> coding event."""
    return [
        {
            "id": bead_id,
            "title": f"Title of {bead_id}",
            "issue_type": "task",
            "status": "in_progress",
            "notes": f"PR opened: #{pr} https://example.invalid/{pr}",
        },
        {
            "id": f"{bead_id}.1",
            "title": metrics.CODING_EVENT,
            "issue_type": "event",
            "created_at": CODING_AT,
            "parent": bead_id,
        },
    ]


def metrics_ids(rows: list[dict], lookups: dict, *args: str) -> list[str]:
    """The bead IDs that metrics.py --json lists, in pr mode, with the merge
    lookup of each PR number from LOOKUPS."""

    class FakeGithub:
        def __init__(self, account: str) -> None:
            pass

        def merged_at(self, number: int):
            return lookups[number]

    out = io.StringIO()
    with (
        patch.object(metrics, "read_settings", return_value=("acct", "pr", [])),
        patch.object(metrics, "read_beads", return_value=rows),
        patch.object(metrics, "Github", FakeGithub),
        redirect_stdout(out),
        redirect_stderr(io.StringIO()),
    ):
        assert metrics.main(["--json", *args]) == 0
    return [bead["id"] for bead in json.loads(out.getvalue())["beads"]]


# Criterion 5.
@given(st.dates())
def test_all_lists_unmerged_and_unknown_beads_for_any_since_date(since):
    rows = bead_rows("lpe-open", 1) + bead_rows("lpe-unknown", 2)
    lookups = {1: (True, None), 2: (False, None)}
    ids = metrics_ids(rows, lookups, "--all", "--since", since.isoformat())
    assert ids == ["lpe-open", "lpe-unknown"]


# Criterion 6.
@given(st.dates(), st.datetimes(timezones=st.just(UTC)), st.booleans())
def test_a_merged_bead_is_listed_when_it_merged_on_or_after_since(
    since: date, merged: datetime, all_beads: bool
):
    args = ["--since", since.isoformat()] + (["--all"] if all_beads else [])
    ids = metrics_ids(bead_rows("lpe-merged", 1), {1: (True, merged)}, *args)
    assert ids == (["lpe-merged"] if merged.date() >= since else [])


# --- watch.drain -----------------------------------------------------------

JSON_LINE = st.dictionaries(st.text(), st.one_of(st.text(), st.integers())).map(
    lambda d: json.dumps(d, ensure_ascii=False)
)
LINE = st.one_of(
    st.just(""),
    st.text(st.sampled_from(" \t\r")),
    st.text(),
    JSON_LINE,
    st.just('{"type": "assistant", "message": "héllo — 世界"}'),
)
# Lines joined by newlines; the last line has no newline unless it is empty.
SESSION_TEXT = st.lists(LINE).map("\n".join)


def drained(chunks: list[str]) -> tuple[list[str], str]:
    """The lines that drain gives feed, and the tail it returns, when the
    text arrives in CHUNKS."""
    fed: list[str] = []
    buffer = ""
    with patch.object(watch, "feed", fed.append):
        for chunk in chunks:
            buffer = watch.drain(io.StringIO(chunk), buffer)
    return fed, buffer


# Criterion 7.
@given(SESSION_TEXT, st.data())
def test_drain_gives_the_same_lines_for_any_chunks(text, data):
    cuts = sorted(
        data.draw(st.lists(st.integers(0, len(text)), max_size=10), label="cuts")
    )
    bounds = [0, *cuts, len(text)]
    chunks = [text[a:b] for a, b in pairwise(bounds)]
    assert drained(chunks) == drained([text])


# --- run.py ------------------------------------------------------------------

# The seconds in one unit of each suffix of LOOP_SESSION_TIMEOUT.
UNIT = {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}
SUFFIX = st.sampled_from(sorted(UNIT))


@given(st.integers(0, 10**9), st.integers(0, 5), SUFFIX)
def test_a_whole_number_with_a_suffix_is_its_seconds(number, zeros, suffix):
    text = "0" * zeros + str(number) + suffix
    assert run.duration_seconds(text) == number * UNIT[suffix]


@given(st.integers(10**9 + 1, 10**40), SUFFIX)
def test_a_larger_number_is_accepted_as_today(number, suffix):
    assert run.duration_seconds(str(number) + suffix) == number * UNIT[suffix]


def is_duration(text: str) -> bool:
    """ASCII digits with at most one suffix s, m, h or d."""
    digits = text[:-1] if text[-1:] in ("s", "m", "h", "d") else text
    return digits != "" and all(c in "0123456789" for c in digits)


# Any text, and text close to a duration: digits from other scripts, an
# underscore, a sign, spaces, a newline, a fraction or a second suffix.
NEAR_DURATION = st.lists(
    st.sampled_from(["1", "0", "9", "s", "m", "h", "d", "１", "٣", "_", "-", "+"])
    | st.sampled_from([" ", "\n", "\t", ".", "x", "ms", "hd", "\x00"]),
    max_size=6,
).map("".join)


@given(st.text() | NEAR_DURATION)
def test_any_other_text_is_rejected(text):
    if not is_duration(text):
        assert run.duration_seconds(text) is None


@given(st.lists(st.binary(), max_size=8))
def test_the_log_and_stdout_get_exactly_the_bytes_of_the_agent(chunks):
    """copy_output copies the agent's stdout to the loop's stdout and to the
    session log after its loop.session line, whatever the bytes are."""
    data = b"".join(chunks)
    head = run.session_line("claude", "claude-opus-5-5", "2026-12-31T10:00:00+0100")
    read_end, write_end = os.pipe()

    def agent() -> None:
        with os.fdopen(write_end, "wb", buffering=0) as pipe:
            for chunk in chunks:
                pipe.write(chunk)

    writer = threading.Thread(target=agent)
    writer.start()
    with tempfile.TemporaryDirectory() as tmp:
        log_path = Path(tmp) / "session.jsonl"
        log_path.write_bytes(head)
        stdout = io.BytesIO()
        with os.fdopen(read_end, "rb") as source, log_path.open("ab") as log:
            run.copy_output(source, [stdout, log])
        writer.join()
        assert stdout.getvalue() == data
        assert log_path.read_bytes() == head + data
