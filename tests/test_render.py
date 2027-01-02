"""watcher/render.py: the header, the footer, the phase line and the body lines.

Alice's watcher still said "working" two days after her October 2 review
ended, and its header described the attach rather than the session. One
label, <harness>[@<provider>]/<model>, names where a session runs (lpe-6v6.6):
it shows in the header, on the ── session ── body line and in the cost note.
"""

from datetime import datetime, timedelta

import pytest

from loop.watch import main
from loop.watcher import core
from loop.watcher.core import Session
from loop.watcher.render import SESSION_MARK, age_since, phase_line

from ._watch_helpers import (
    BEGAN,
    FW_MODEL,
    LABELLED_LOGS,
    MODEL,
    STARTED,
    ended,
    feed_log,
    result_line,
    session_log,
    summary_of,
)

pytestmark = pytest.mark.usefixtures("watch_env")


# --- the header after an attach -----------------------------------------------


def test_the_header_after_a_mid_session_attach(w, renderer, tmp_path, capsys):
    """The three values Alice's watcher got wrong, read back off the header."""
    log = session_log(tmp_path / "20261002-114315.jsonl")
    with open(log, encoding="utf-8") as fp:
        core.catch_up(fp, lambda line: w.feed(line, show=False))
    w.session.name = log.name

    renderer.header(w.session)

    out = capsys.readouterr().out
    assert " Ralph · agents-ype" in out
    assert f"started {BEGAN}" in out, "the header still times the attach"
    assert f" · cc/{MODEL}" in out


# --- a finished session says so ---------------------------------------------


def test_the_phase_line_says_working_until_the_result_arrives(w, tmp_path):
    """The phase where the session has reached one, `working` where it has
    not — a watcher that attached mid-session has counted the log without
    classifying any of it."""
    feed_log(w, session_log(tmp_path / "20261002-114315.jsonl"))
    assert phase_line(w.session) == "working"

    w.session.phase = "PHASE 2 run tests"
    assert phase_line(w.session) == "PHASE 2 run tests"


def test_the_phase_line_says_finished_after_the_result(w, tmp_path):
    """Alice's watcher read `working` for two days after her session ended,
    because nothing in the stream was marking a session as over."""
    feed_log(w, session_log(tmp_path / "20261002-114315.jsonl", result_line()))

    line = phase_line(w.session)
    assert line.startswith(f"finished {ended()}")
    assert line.endswith("ago · waiting for the next session")


@pytest.mark.parametrize(
    "seconds,expected",
    [
        (0, "0m"),
        (59, "0m"),
        (90, "1m"),
        (59 * 60, "59m"),
        (60 * 60, "1h 0m"),
        (64 * 60, "1h 4m"),
        (23 * 3600 + 59 * 60, "23h 59m"),
        (24 * 3600, "1d 0h"),
        (2 * 86400 + 3 * 3600, "2d 3h"),
        (-30, "0m"),
    ],
)
def test_the_age_renders_in_each_unit_range(seconds, expected):
    """Whole minutes under an hour, then hours and minutes, then days and
    hours. A clock that has gone backwards reads 0m rather than negative."""
    since = datetime.fromisoformat(STARTED)
    assert age_since(since, since + timedelta(seconds=seconds)) == expected


def test_the_age_keeps_counting_while_the_watcher_waits(w, tmp_path):
    """The age is read from the clock each time the line is built, not frozen
    when the result arrived, so a repaint alone keeps it current. Back-date
    the finish rather than patch the clock: the real clock is the point."""
    feed_log(w, session_log(tmp_path / "20261002-114315.jsonl", result_line()))

    w.session.result_at = datetime.now().astimezone() - timedelta(hours=2, minutes=5)

    assert "2h 5m ago" in phase_line(w.session)


def test_replay_prints_the_finish_time_without_an_age(tmp_path, capsys):
    """--replay reads a log that ended long ago; `3d 4h ago · waiting for the
    next session` would describe the watcher, which has already exited."""
    log = session_log(tmp_path / "20261002-114315.jsonl", result_line())

    assert main(["--file", str(log), "--replay"]) == 0

    out = capsys.readouterr().out
    assert f" finished {ended()}" in out
    assert "ago" not in out
    assert "session $5.38 est." in out, "the plain footer must print the cost too"


# --- the harness label (lpe-6v6.6) -------------------------------------------


@pytest.mark.parametrize("engine", LABELLED_LOGS)
def test_the_header_shows_the_harness_label(w, renderer, tmp_path, capsys, engine):
    make, label = LABELLED_LOGS[engine]
    feed_log(w, make(tmp_path / "20261105-101500.jsonl"))

    renderer.header(w.session)

    out = capsys.readouterr().out
    assert "session 20261105-101500.jsonl · started " in out
    assert out.count(f" · {label}\n") == 1, out
    assert " · model " not in out


@pytest.mark.parametrize("engine", LABELLED_LOGS)
def test_the_session_body_line_shows_the_harness_label(tmp_path, capsys, engine):
    make, label = LABELLED_LOGS[engine]
    log = make(tmp_path / "20261105-101500.jsonl")

    assert main(["--file", str(log), "--replay"]) == 0

    lines = capsys.readouterr().out.splitlines()
    marks = [line for line in lines if SESSION_MARK in line]
    assert marks, "no ── session ── line"
    assert [line.split(SESSION_MARK, 1)[1].strip() for line in marks] == [label] * len(
        marks
    )


def test_a_log_without_a_session_line_is_labelled_claude_code(
    w, renderer, tmp_path, capsys
):
    log = session_log(tmp_path / "20261002-114315.jsonl", result_line())

    feed_log(w, log)
    assert w.session.label == f"cc/{MODEL}"
    renderer.header(w.session)
    assert f" · cc/{MODEL}\n" in capsys.readouterr().out
    assert summary_of(log, capsys=capsys)["note"].startswith(
        f"Session cost: Ralph, cc/{MODEL}, "
    )


def test_a_narrow_header_shortens_the_session_name_and_keeps_the_label():
    session = Session("20261105-101500.jsonl")
    session.engine, session.model = "fw", FW_MODEL
    wide = session.header_lines()[1]
    width = len(wide) - 8

    narrow = session.header_lines(width)[1]

    assert len(narrow) <= width
    assert narrow.endswith(f" · cc@fw/{FW_MODEL}")
    assert "20261105-101500.jsonl" not in narrow
    assert " session 2026" in narrow and "…" in narrow


def test_a_wide_header_keeps_the_whole_session_name():
    session = Session("20261105-101500.jsonl")
    row = session.header_lines(200)[1]

    assert row == session.header_lines()[1]
    assert "20261105-101500.jsonl" in row
