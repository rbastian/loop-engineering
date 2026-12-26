"""The fold: shared events into a session, and watch.py on top of it (lpe-4fx.11).

`fold` lives in watcher/core.py and takes the session as a parameter, so the
unit tests fold events into a watch.Session directly. The rest feed whole
Claude and fw logs through watch.py and check that the printing path and the
summary path read them the same way.
"""

import importlib.util
import json
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from watcher.core import fold
from watcher.events import (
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

LOOP = Path(__file__).resolve().parents[1]
FIXTURES = LOOP / "tests" / "fixtures" / "watch"

_spec = importlib.util.spec_from_file_location("fold_watch", LOOP / "watch.py")
watch = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(watch)

STAMP = "2026-12-01T10:00:05Z"
LATER = "2026-12-01T10:07:00Z"
MOMENT = datetime.fromisoformat(STAMP)


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    monkeypatch.setattr(watch, "SESSION", watch.Session())
    monkeypatch.setattr(watch, "AGENT", "Ralph")
    monkeypatch.setattr(watch, "_last", [None, 0, ""])
    monkeypatch.setattr(watch, "COSTS", {})
    monkeypatch.setattr(watch, "UNPRICED_SESSIONS", {})
    monkeypatch.setattr(watch, "REPLAYING", False)
    monkeypatch.setattr(
        watch.subprocess, "run", lambda *a, **k: SimpleNamespace(stdout="")
    )
    yield
    watch.use_prefix(None)


def session() -> "watch.Session":
    return watch.Session("fold.jsonl")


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
    assert watch.COSTS == {}


@pytest.mark.parametrize(
    "event",
    [Marker(), Text("words"), Thinking("hmm"), Notice("rate limit", "x"), Tick()],
)
def test_the_display_events_change_nothing_without_a_stamp(event):
    folded = session()
    before = dict(vars(folded))
    fold(folded, event)
    assert vars(folded) == before


# --- watch.py reads Claude and fw logs through the reporter --------------------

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


def values() -> dict:
    return {field: getattr(watch.SESSION, field) for field in FIELDS}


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
    watch.use_prefix("lpe")

    watch.COSTS.clear()
    watch.summarize(log)
    summarized = values()

    watch.COSTS.clear()
    watch.replay(log)
    capsys.readouterr()
    replayed = values()

    assert replayed == summarized
    assert summarized["closed"] is True
    assert summarized["cost"] is not None


@pytest.mark.parametrize("name", ["claude", "fw"])
def test_the_tool_count_is_the_number_of_tool_use_blocks(name, capsys):
    log = FIXTURES / f"{name}.jsonl"
    expected = tool_uses(log)
    assert expected > 0

    watch.summarize(log)
    assert watch.SESSION.tools == expected

    watch.replay(log)
    capsys.readouterr()
    assert watch.SESSION.tools == expected


def test_a_new_log_starts_with_no_reporter():
    assert watch.Session().reporter is None


def test_a_session_line_drops_the_reporter():
    watch.feed(json.dumps({"type": "system", "subtype": "init", "model": "m"}))
    assert watch.SESSION.reporter is not None
    watch.feed(json.dumps({"type": "loop.session", "engine": "fw", "model": "glm"}))
    assert watch.SESSION.reporter is None


def bash(command: str) -> dict:
    return {"type": "tool_use", "name": "Bash", "input": {"command": command}}


def assistant(*blocks: dict, stamp: str = STAMP) -> str:
    return json.dumps(
        {"type": "assistant", "timestamp": stamp, "message": {"content": list(blocks)}}
    )


def test_the_header_names_a_bead_from_a_later_block_of_the_same_line(capsys):
    """The sixth tool call prints the header. The bead is in the seventh,
    in the same message, and the whole message is read before anything prints."""
    watch.use_prefix("lpe")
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
        watch.feed(line)
    watch.flush_pending()

    out = capsys.readouterr().out
    assert " Ralph · lpe-abc" in out
    assert "no bead yet" not in out
