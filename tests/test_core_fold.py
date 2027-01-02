"""The fold, the Session, the Watcher, and reading a log a line at a time
(lpe-4fx.11, lpe-4fx.9).

`fold` lives in watcher/core.py and takes the session as a parameter, so the
unit tests fold events into a watcher.core Session directly. The rest feed
whole logs through a Watcher and check that the printing path and the summary
path read them the same way, and that catch_up, drain and follow hand the
Watcher each line once.
"""

import io
import json
from datetime import datetime, timedelta
from itertools import pairwise
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from loop.watcher import core
from loop.watcher.core import Session, Watcher, fold
from loop.watcher.events import (
    Closed,
    Marker,
    Notice,
    SessionStarted,
    Text,
    Thinking,
    Tick,
    ToolCall,
    Usage,
)
from loop.watcher.render import Renderer, phase_line

from ._watch_helpers import (
    BEGAN,
    CLAIM,
    CODEX_MODEL,
    CODEX_STARTED,
    COMMAND_LIFECYCLE,
    EARLY,
    MODEL,
    NEXT_MODEL,
    RESTARTED,
    RESUMED,
    STARTED,
    Stop,
    bash_line,
    ended,
    feed_log,
    init_line,
    local,
    paths,
    replayed,
    result_line,
    session_line,
    session_log,
    summarized,
)

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "watch"

pytestmark = pytest.mark.usefixtures("watch_env")

STAMP = "2026-12-01T10:00:05Z"
LATER = "2026-12-01T10:07:00Z"
MOMENT = datetime.fromisoformat(STAMP)


def session() -> Session:
    return Session("fold.jsonl")


def tool(command: str | None = None, stamp: str | None = None) -> ToolCall:
    return ToolCall("-", "bash", command or "", None, command, stamp)


def usage(tools: int | None = None) -> Usage:
    return Usage(
        turns=3, tools=tools, output=40, thinking=7, context=900, cached=5, inputs=11
    )


# --- fold, one event type at a time ------------------------------------------


def test_a_stamp_sets_first_once_and_last_every_time():
    folded = session()
    fold(folded, Text("hi", STAMP))
    fold(folded, Text("again", LATER))
    assert folded.first == MOMENT
    assert folded.last == datetime.fromisoformat(LATER)


def test_a_tick_moves_last():
    folded = session()
    fold(folded, Tick(STAMP))
    fold(folded, Tick(LATER))
    assert folded.last == datetime.fromisoformat(LATER)


def test_an_unparseable_stamp_is_ignored():
    folded = session()
    fold(folded, Tick("not a time"))
    assert folded.first is None and folded.last is None


def test_session_started_sets_model_and_cwd_and_keeps_the_engine():
    folded = session()
    folded.engine = "fw"
    fold(folded, SessionStarted("claude", "glm", None, "/work", STAMP))
    assert (folded.engine, folded.model, folded.cwd) == ("fw", "glm", "/work")


def test_session_started_with_an_empty_model_keeps_the_earlier_model():
    folded = session()
    folded.model, folded.cwd = "claude-opus-5-5", "/work"
    fold(folded, SessionStarted("claude", "", None, ""))
    assert (folded.model, folded.cwd) == ("claude-opus-5-5", "/work")


def test_a_tool_call_counts_one_tool():
    folded = session()
    fold(folded, tool("ls"))
    fold(folded, tool())
    assert folded.tools == 2


def test_a_tool_call_does_not_take_the_bead():
    folded = session()
    fold(folded, tool("bd update lpe-abc --claim"))
    assert folded.bead is None


def test_usage_copies_its_absolute_values():
    folded = session()
    folded.tools = 4
    fold(folded, usage(tools=9))
    assert (
        folded.turns,
        folded.tools,
        folded.output,
        folded.thinking,
        folded.context,
        folded.cached,
        folded.inputs,
    ) == (3, 9, 40, 7, 900, 5, 11)


def test_usage_with_tools_none_keeps_tools():
    folded = session()
    folded.tools = 4
    fold(folded, usage(tools=None))
    assert folded.tools == 4


def test_closed_with_a_stamp_closes_at_that_stamp():
    folded = session()
    fold(folded, Closed(1.5, "reported", None, STAMP))
    assert folded.closed is True
    assert folded.result_at == MOMENT


def test_closed_with_no_stamp_closes_at_the_last_event():
    folded = session()
    fold(folded, Tick(STAMP))
    fold(folded, Closed(None, "reported", None))
    assert folded.result_at == MOMENT


def test_closed_with_no_stamp_and_no_last_closes_on_the_clock():
    folded = session()
    folded.clock = lambda: MOMENT
    fold(folded, Closed(None, "reported", None))
    assert folded.result_at == MOMENT


def test_closed_with_a_duration_ends_that_long_after_the_first_event():
    folded = session()
    folded.first = MOMENT
    folded.last = datetime.fromisoformat(LATER) + timedelta(hours=1)
    fold(folded, Closed(None, "unknown", None, duration=431.5))
    assert folded.last == MOMENT + timedelta(seconds=431.5)
    assert folded.result_at == folded.last
    assert folded.elapsed() == "7m11s"


def test_closed_with_a_duration_and_no_first_event_keeps_last():
    folded = session()
    folded.clock = lambda: MOMENT
    fold(folded, Closed(None, "unknown", None, duration=60))
    assert folded.last is None
    assert folded.result_at == MOMENT


@pytest.mark.parametrize("duration", [1e20, 10.0**300])
def test_closed_with_an_overflowing_duration_keeps_last(duration):
    folded = session()
    fold(folded, Tick(STAMP))
    fold(folded, Closed(None, "unknown", None, duration=duration))
    assert folded.last == MOMENT
    assert folded.result_at == MOMENT
    assert folded.closed is True


def test_closed_has_no_duration_by_default():
    assert Closed(None, "unknown", None).duration is None


def test_closed_sets_prices_of():
    folded = session()
    fold(folded, Closed(0.5, "estimated", "2026-11-05"))
    assert folded.prices_of == "2026-11-05"


def test_closed_with_prices_of_none_keeps_an_earlier_prices_of():
    folded = session()
    fold(folded, Closed(0.5, "estimated", "2026-11-05"))
    fold(folded, Closed(None, "unknown", None))
    assert folded.prices_of == "2026-11-05"


def test_closed_does_not_touch_costs():
    folded = session()
    fold(folded, Closed(1.5, "reported", None))
    assert folded.costs == {}


@pytest.mark.parametrize(
    "event",
    [Marker(), Text("words"), Thinking("hmm"), Notice("rate limit", "x"), Tick()],
)
def test_the_display_events_change_nothing_without_a_stamp(event):
    folded = session()
    before = dict(vars(folded))
    fold(folded, event)
    assert vars(folded) == before


# --- the Watcher reads Claude and fw logs through the reporter -----------------

FIELDS = (
    "bead",
    "engine",
    "model",
    "cwd",
    "turns",
    "tools",
    "output",
    "thinking",
    "context",
    "cached",
    "inputs",
    "cost",
    "prices_of",
    "first",
    "last",
    "result_at",
    "closed",
)


def values(session: Session) -> dict:
    return {field: getattr(session, field) for field in FIELDS}


def tool_uses(path: Path) -> int:
    """The tool_use blocks in a Claude log, counted straight off the JSON."""
    count = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        event = json.loads(line)
        if event.get("type") != "assistant":
            continue
        for block in event["message"].get("content") or []:
            count += block.get("type") == "tool_use"
    return count


@pytest.mark.parametrize("name", ["claude", "fw"])
def test_the_summary_and_the_replay_fold_the_same_values(name, capsys):
    log = FIXTURES / f"{name}.jsonl"

    from_summary = values(summarized(log))

    from_replay = values(replayed(log))
    capsys.readouterr()

    assert from_replay == from_summary
    assert from_summary["closed"] is True
    assert from_summary["cost"] is not None


@pytest.mark.parametrize("name", ["claude", "fw"])
def test_the_tool_count_is_the_number_of_tool_use_blocks(name, capsys):
    log = FIXTURES / f"{name}.jsonl"
    expected = tool_uses(log)
    assert expected > 0

    assert summarized(log).tools == expected

    assert replayed(log).tools == expected
    capsys.readouterr()


def test_a_new_log_starts_with_no_reporter():
    assert Session().reporter is None


def test_a_session_line_drops_the_reporter(w):
    w.feed(json.dumps({"type": "system", "subtype": "init", "model": "m"}))
    assert w.session.reporter is not None
    w.feed(json.dumps({"type": "loop.session", "engine": "fw", "model": "glm"}))
    assert w.session.reporter is None


def bash(command: str) -> dict:
    return {"type": "tool_use", "name": "Bash", "input": {"command": command}}


def assistant(*blocks: dict, stamp: str = STAMP) -> str:
    return json.dumps(
        {"type": "assistant", "timestamp": stamp, "message": {"content": list(blocks)}}
    )


def test_the_header_names_a_bead_from_a_later_block_of_the_same_line(capsys):
    """The sixth tool call prints the header. The bead is in the seventh,
    in the same message, and the whole message is read before anything prints."""
    watcher = Watcher("Ralph", "lpe")
    renderer = Renderer()
    lines = [
        json.dumps(
            {
                "type": "loop.session",
                "engine": "claude",
                "model": "claude-opus-5-5",
                "started": "2026-12-01T10:00:00Z",
            }
        ),
        *(assistant(bash(f"ls {n}")) for n in range(5)),
        assistant(bash("ls more"), bash("bd update lpe-abc --claim")),
    ]
    for line in lines:
        watcher.feed(line, renderer=renderer)
    renderer.flush_pending()

    out = capsys.readouterr().out
    assert " Ralph · lpe-abc" in out
    assert "no bead yet" not in out


# --- attaching partway through a session ------------------------------------


def test_attaching_mid_session_catches_up_without_printing(w, tmp_path, capsys):
    log = session_log(tmp_path / "20261002-114315.jsonl")

    with open(log, encoding="utf-8") as fp:
        assert core.catch_up(fp, lambda line: w.feed(line, show=False)) == ""

    session = w.session
    assert session.model == MODEL
    assert session.bead == "agents-ype"
    assert session.first == datetime.fromisoformat(STARTED)
    assert (session.turns, session.tools) == (3, 3)
    assert capsys.readouterr().out == ""


def test_follow_catches_up_before_it_tails(w, renderer, tmp_path, capsys):
    """The header is painted from the catch-up, not from the next tool call:
    a quiet session would otherwise keep reporting the attach."""
    log = session_log(tmp_path / "20261002-114315.jsonl")

    with pytest.raises(Stop):
        core.follow(paths(log), w, renderer)

    out = capsys.readouterr().out
    assert f"── watching {log.name} ──" in out
    assert f"session {log.name} · started {BEGAN} · cc/{MODEL}" in out
    assert "find work" not in out, "the catch-up printed the lines it only counted"


def test_from_start_still_prints_the_whole_log(w, renderer, tmp_path, capsys):
    """Catching up must not swallow the body for the reader who asked for it."""
    log = session_log(tmp_path / "20261002-114315.jsonl")

    with pytest.raises(Stop):
        core.follow(paths(log), w, renderer, from_start=True)

    assert "find work" in capsys.readouterr().out


def test_a_new_log_replaces_the_header(w, renderer, tmp_path, capsys):
    """run.sh repoints `current.jsonl` every iteration, and the watcher that
    Robert leaves running must move with it. First-bead-wins is scoped to one
    log; carrying it across the hand-over pinned the header to the first bead
    the watcher ever saw, for every bead after it."""
    first = session_log(tmp_path / "20261002-114315.jsonl")
    second = tmp_path / "20261002-131500.jsonl"
    second.write_text(
        init_line(NEXT_MODEL)
        + "\n"
        + bash_line("bd update agents-zzz --claim", at=RESTARTED)
        + "\n"
    )

    with pytest.raises(Stop):
        core.follow(paths(first, second), w, renderer)

    out = capsys.readouterr().out
    assert " Ralph · agents-zzz" in out, "the header kept the first log's bead"
    assert (
        f"session {second.name} · started {local(RESTARTED)} · cc/{NEXT_MODEL}" in out
    ), "the header still describes the session before this one"
    # The one thing the header does not print, so it needs its own assertion.
    session = w.session
    assert (session.turns, session.tools) == (1, 1), "totals outlived their log"


def test_catch_up_hands_back_an_unfinished_trailing_line(w, tmp_path):
    """The file is appended to while this reads it, so the partial last line is
    buffered for `drain`. Seeking to the end instead would skip whatever
    arrived during the catch-up."""
    log = tmp_path / "20261002-114315.jsonl"
    log.write_text(init_line() + "\n" + '{"type":"assis')

    with open(log, encoding="utf-8") as fp:
        tail = core.catch_up(fp, lambda line: w.feed(line, show=False))

    assert tail == '{"type":"assis'
    assert w.session.model == MODEL


def test_a_malformed_line_in_the_catch_up_does_not_raise(w, tmp_path):
    """The catch-up needs feed's guard: the watcher runs as a pipeline stage in
    run.sh, where an exception breaks the pipe and kills the session it is only
    supposed to be watching. Not every bad line is a JSON error — a bare `[]`
    parses and then has no `.get`."""
    log = tmp_path / "20261002-114315.jsonl"
    log.write_text(
        "\n".join(["{not json at all}", "[]", "null", init_line(), bash_line(CLAIM)])
        + "\n"
    )

    with open(log, encoding="utf-8") as fp:
        core.catch_up(fp, lambda line: w.feed(line, show=False))

    assert w.session.model == MODEL
    assert w.session.bead == "agents-ype"


def test_the_title_is_looked_up_once_per_bead():
    """Once whether or not it worked. A failed lookup that retried would shell
    out on every repaint, and the pinned header repaints on every line."""
    calls = []

    def empty_title(bead):
        calls.append(bead)

    session = Session(title_of=empty_title)
    session.bead = "agents-ype"

    session.lookup_title()
    session.lookup_title()

    assert len(calls) == 1


def test_the_output_counter_comes_from_the_result_event(w, tmp_path):
    """The assistant events report output tokens that are hundreds against the
    result's tens of thousands, so the footer's `k out` was wrong all along.
    Until the result arrives the assistant-event sum is all there is."""
    log = session_log(tmp_path / "20261002-114315.jsonl", result_line(output=58914))

    feed_log(w, session_log(tmp_path / "20261002-110000.jsonl"))
    assert w.session.output == 30, "three assistant events at 10 output each"

    w.session = w.new_session(log.name)
    feed_log(w, log)
    assert w.session.output == 58914


def test_the_elapsed_time_stops_at_the_last_event(w, tmp_path):
    """Elapsed means the session's own length. It must not keep growing into
    the wait for the next session."""
    feed_log(w, session_log(tmp_path / "20261002-114315.jsonl", result_line()))
    assert w.session.elapsed() == "7m00s", "the log's own span"

    w.read(json.loads(result_line()))

    assert w.session.elapsed() == "7m00s"


def test_a_session_is_finished_from_its_first_result_whatever_follows(w, tmp_path):
    """Any result closes the session, at the time of the last one read. A rule
    that needed the result to be the last event missed every session whose CLI
    wrote bookkeeping after it (lpe-cpr), and the TUI and --summary must agree."""
    feed_log(w, session_log(tmp_path / "20261002-113222.jsonl", *RESUMED))

    assert phase_line(w.session).startswith(f"finished {ended()}")


def test_a_command_lifecycle_event_after_the_result_keeps_it_finished(w, tmp_path):
    feed_log(
        w,
        session_log(
            tmp_path / "20261002-114315.jsonl", result_line(), COMMAND_LIFECYCLE
        ),
    )

    assert phase_line(w.session).startswith(f"finished {ended()}")
    assert w.session.elapsed() == "7m00s", "the time runs to the result"


def test_the_finish_time_comes_from_the_last_event_not_the_first_result(w, tmp_path):
    """The finish is the last result's, which reads the time off the work
    that came before it, and the cost is still the last result's rather than
    the sum."""
    feed_log(
        w, session_log(tmp_path / "20261002-113222.jsonl", *RESUMED, result_line())
    )

    assert phase_line(w.session).startswith(f"finished {ended(after=12)}")
    assert "session $5.38 est." in w.session.totals()


def test_several_result_events_use_the_last_ones_timestamp(w, tmp_path):
    feed_log(
        w,
        session_log(
            tmp_path / "20261002-114315.jsonl",
            result_line(at=STARTED),
            result_line(at=RESTARTED),
        ),
    )

    assert phase_line(w.session).startswith(f"finished {local(RESTARTED, '%H:%M')}")


@pytest.mark.parametrize("kind", ["loop.session", "ralph.session"])
def test_both_session_line_types_are_read(w, tmp_path, kind):
    """run.sh writes `loop.session` (lpe-wh5). A log written before the rename
    starts with `ralph.session`, and still shows its engine, model and start."""
    log = tmp_path / "20261005-143012.jsonl"
    log.write_text(session_line(model=CODEX_MODEL, kind=kind) + "\n")

    feed_log(w, log)

    assert w.session.engine == "codex"
    assert w.session.model == CODEX_MODEL
    assert w.session.first == datetime.fromisoformat(CODEX_STARTED)


def test_a_claude_log_takes_its_start_from_the_session_line_too(w, tmp_path):
    """run.sh writes the line for both engines. The init event still names the
    model on a Claude log, and the start now predates the first tool call."""
    log = tmp_path / "20261005-143012.jsonl"
    log.write_text(
        "\n".join(
            [session_line(engine="claude", model=MODEL, started=EARLY), init_line()]
        )
        + "\n"
        + bash_line(CLAIM)
        + "\n"
    )

    feed_log(w, log)

    assert w.session.engine == "claude"
    assert w.session.model == MODEL
    assert w.session.first == datetime.fromisoformat(EARLY)


def test_a_log_without_a_session_line_is_read_as_claude(w, tmp_path):
    """Every log written before this change, and any log from an older run.sh."""
    feed_log(w, session_log(tmp_path / "20261002-114315.jsonl", result_line()))

    assert w.session.engine == "claude"
    assert "session $5.38 est." in w.session.totals()


def test_a_claude_session_with_no_model_yet_is_labelled_with_a_question_mark():
    assert Session().label == "cc/?"


def test_an_engine_missing_from_the_map_is_labelled_by_its_own_name():
    """A later engine still shows where it runs before it gets its entry."""
    session = Session()
    session.engine, session.model = "pi", "deepseek-v4"

    assert session.label == "pi/deepseek-v4"


# --- core.drain ---------------------------------------------------------------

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
    """The lines that drain hands on, and the tail it returns, when the
    text arrives in CHUNKS."""
    fed: list[str] = []
    buffer = ""
    for chunk in chunks:
        buffer = core.drain(io.StringIO(chunk), buffer, fed.append)
    return fed, buffer


@given(SESSION_TEXT, st.data())
def test_drain_gives_the_same_lines_for_any_chunks(text, data):
    cuts = sorted(
        data.draw(st.lists(st.integers(0, len(text)), max_size=10), label="cuts")
    )
    bounds = [0, *cuts, len(text)]
    chunks = [text[a:b] for a, b in pairwise(bounds)]
    assert drained(chunks) == drained([text])
