"""CodexReporter: raw `codex exec --json` events in, shared watcher events out
(lpe-4fx.4).

These tests feed the reporter raw events directly and check the shared events
it returns, then feed the golden codex log through watch.py to check that the
printing path and the summary path fold it the same way.
"""

import ast
import importlib.util
import json
import random
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from watcher.classify import SKILL_STYLE, classify_command
from watcher.core import fold
from watcher.events import Closed, Event, Marker, Notice, Text, ToolCall, Usage
from watcher.reporters import REPORTERS, Reporter, reporter_for
from watcher.reporters.codex import CodexReporter

LOOP = Path(__file__).resolve().parents[1]
FIXTURES = LOOP / "tests" / "fixtures" / "watch"
EVENT_TYPES = Event.__args__
STARTED = "2026-12-03T09:00:00Z"


def fed(reporter: CodexReporter, *events: dict) -> list:
    """Everything the reporter returns for `events`, in order."""
    return [shared for event in events for shared in reporter.feed(event)]


def command(raw, kind: str = "item.started", exit_code=None) -> dict:
    item = {"type": "command_execution", "command": raw, "exit_code": exit_code}
    return {"type": kind, "item": item}


def message(text) -> dict:
    return {"type": "item.completed", "item": {"type": "agent_message", "text": text}}


def completed(**usage) -> dict:
    return {"type": "turn.completed", "usage": usage}


def usage(**values) -> Usage:
    fields = {"turns": 0, "output": 0, "thinking": 0, "context": 0, "cached": 0}
    return Usage(tools=None, inputs=None, stamp=None, **(fields | values))


CLOSED = Closed(None, "none", None, None)


# --- the registry -----------------------------------------------------------


def test_the_registry_serves_codex_with_the_codex_reporter():
    assert REPORTERS["codex"] is CodexReporter


def test_reporter_for_codex_builds_a_codex_reporter():
    reporter = reporter_for("codex", estimate=lambda *a, **k: None, cwd="/work")
    assert isinstance(reporter, CodexReporter)
    assert isinstance(reporter, Reporter)
    assert reporter.engine == "codex"


# --- one raw event at a time ------------------------------------------------


@pytest.mark.parametrize("kind", ["loop.session", "ralph.session"])
def test_a_session_line_is_the_marker_at_its_start(kind):
    event = {"type": kind, "engine": "codex", "started": STARTED}
    assert CodexReporter().feed(event) == [Marker(STARTED)]


@pytest.mark.parametrize("started", [None, "", 12, ["x"]])
def test_a_session_line_with_no_start_is_a_marker_with_no_stamp(started):
    event = {"type": "loop.session", "started": started}
    assert CodexReporter().feed(event) == [Marker(None)]


def test_turn_started_counts_a_turn():
    reporter = CodexReporter()
    assert reporter.feed({"type": "turn.started"}) == [usage(turns=1)]
    assert reporter.feed({"type": "turn.started"}) == [usage(turns=2)]


def test_a_command_is_a_classified_tool_call_with_its_raw_command():
    raw = "sed -n '1,80p'   src/report.py"
    [call] = CodexReporter().feed(command(raw))
    phase, label, detail = classify_command("sed -n '1,80p' src/report.py")
    assert call == ToolCall(phase, label, detail, None, raw, None)


def test_a_codex_exec_review_command_takes_the_skill_style():
    [call] = CodexReporter().feed(command("bash -lc 'codex exec review --base x'"))
    assert call.style == SKILL_STYLE


def test_a_command_that_is_not_a_string_has_no_command():
    [call] = CodexReporter().feed(command(None))
    assert call.command is None
    assert (call.phase, call.label, call.detail) == classify_command("")


def test_a_completed_command_that_passed_gives_nothing():
    assert CodexReporter().feed(command("ls", "item.completed", 0)) == []


def test_a_completed_command_that_failed_is_a_notice():
    event = command("uv run   pytest -q", "item.completed", 1)
    assert CodexReporter().feed(event) == [
        Notice("FAILED", "exit 1  uv run pytest -q", None)
    ]


def test_a_failed_command_shows_at_most_80_characters():
    raw = "echo " + "x" * 200
    [notice] = CodexReporter().feed(command(raw, "item.completed", 2))
    assert notice.text == f"exit 2  {raw[:80]}"


@pytest.mark.parametrize("code", [None, True, False, "1", 1.0, [1]])
def test_an_exit_code_that_is_not_an_int_gives_nothing(code):
    assert CodexReporter().feed(command("ls", "item.completed", code)) == []


def test_an_agent_message_is_text():
    assert CodexReporter().feed(message("Done.")) == [Text("Done.", None)]


def test_an_agent_message_with_no_text_is_empty_text():
    assert CodexReporter().feed(message(None)) == [Text("", None)]


def test_turn_completed_gives_the_totals_then_closed():
    reporter = CodexReporter()
    reporter.feed({"type": "turn.started"})
    events = reporter.feed(
        completed(
            input_tokens=900,
            cached_input_tokens=600,
            output_tokens=40,
            reasoning_output_tokens=7,
        )
    )
    assert events == [
        usage(turns=1, output=40, thinking=7, context=900, cached=600),
        CLOSED,
    ]


def test_output_and_thinking_add_up_and_context_keeps_its_high_mark():
    reporter = CodexReporter()
    reporter.feed(completed(input_tokens=900, output_tokens=40))
    [totals, _] = reporter.feed(
        completed(
            input_tokens=300,
            cached_input_tokens=5,
            output_tokens=2,
            reasoning_output_tokens=3,
        )
    )
    assert totals == usage(output=42, thinking=3, context=900, cached=5)


@pytest.mark.parametrize(
    "event",
    [
        {"type": "turn.completed"},
        {"type": "turn.completed", "usage": None},
        {"type": "turn.completed", "usage": [1, 2]},
        completed(
            input_tokens=-1,
            cached_input_tokens=True,
            output_tokens="40",
            reasoning_output_tokens=2.5,
        ),
    ],
    ids=["no usage", "usage none", "usage list", "bad values"],
)
def test_missing_or_bad_usage_counts_as_zero_and_still_closes(event):
    assert CodexReporter().feed(event) == [usage(), CLOSED]


def test_an_estimate_does_not_price_a_codex_session():
    def estimate(*args, **kwargs):
        raise AssertionError("Codex sessions are never priced")

    reporter = CodexReporter(estimate=estimate)
    events = reporter.feed(completed(input_tokens=9, output_tokens=9))
    assert events[-1] == CLOSED


@pytest.mark.parametrize(
    "event",
    [
        {"type": "thread.started", "thread_id": "th"},
        {"type": "item.completed", "item": {"type": "reasoning", "text": "hm"}},
        {"type": "item.completed", "item": {"type": "file_change", "changes": []}},
        {"type": "item.started", "item": {"type": "agent_message", "text": "x"}},
        {"type": "item.started", "item": "not a dict"},
        {"type": "something.new"},
        {},
    ],
)
def test_other_events_give_nothing(event):
    assert CodexReporter().feed(event) == []


@pytest.mark.parametrize("event", [None, 3, "x", [1], ["turn.started"]])
def test_an_event_that_is_not_a_dict_gives_nothing(event):
    assert CodexReporter().feed(event) == []


def test_flush_holds_nothing():
    assert CodexReporter().flush() == []


# --- the golden log ---------------------------------------------------------


def golden_events(name: str = "codex") -> list[dict]:
    lines = (FIXTURES / f"{name}.jsonl").read_text().splitlines()
    return [json.loads(line) for line in lines]


def test_the_golden_log_gives_the_summarys_totals():
    summary = json.loads((FIXTURES / "codex.summary.json").read_text())
    events = fed(CodexReporter(), *golden_events())

    assert events[0] == Marker(STARTED)
    *_, totals, closed = events
    assert closed == CLOSED
    for field in ("turns", "output", "thinking", "context", "cached"):
        assert getattr(totals, field) == summary[field], field
    assert len([e for e in events if isinstance(e, ToolCall)]) == summary["tools"]


# --- bad input --------------------------------------------------------------

VALUES = (None, -3, 7, 0, True, 1.5, "x", [1, "a"], {"k": 1})
KINDS = [
    "loop.session",
    "ralph.session",
    "thread.started",
    "turn.started",
    "turn.completed",
    "item.started",
    "item.completed",
]
SHAPES = ["command_execution", "agent_message", "reasoning", "file_change"]


def golden_keys() -> list[str]:
    """Every key the golden logs use at the top level and inside item and usage."""
    keys = set()
    for name in ("codex", "codex-crash"):
        for event in golden_events(name):
            keys |= set(event)
            keys |= set(event.get("item") or {}) | set(event.get("usage") or {})
    return sorted(keys)


def assert_sound(events) -> None:
    assert isinstance(events, list)
    for event in events:
        assert isinstance(event, EVENT_TYPES)
        if isinstance(event, Usage):
            for field in ("turns", "output", "thinking", "context", "cached"):
                value = getattr(event, field)
                assert isinstance(value, int) and not isinstance(value, bool)
                assert value >= 0
        if isinstance(event, ToolCall):
            assert event.command is None or isinstance(event.command, str)
        if isinstance(event, (Text, Notice)):
            assert isinstance(event.text, str)
        if isinstance(event, Marker):
            assert event.stamp is None or isinstance(event.stamp, str)


def random_event(rng: random.Random, keys: list[str], depth: int = 0) -> dict:
    event = {}
    for key in rng.sample(keys, rng.randint(1, 8)):
        value = rng.choice(VALUES)
        if isinstance(value, dict) and depth < 2:
            value = random_event(rng, keys, depth + 1)
        event[key] = value
    if rng.random() < 0.6:
        event["type"] = rng.choice(KINDS)
    if rng.random() < 0.5:
        item = random_event(rng, keys, depth + 1) if depth < 2 else {}
        item["type"] = rng.choice(SHAPES)
        event["item"] = item
    return event


def test_random_events_never_raise_and_stay_sound():
    rng = random.Random(0)
    keys = golden_keys()
    reporter = CodexReporter()
    for _ in range(500):
        assert_sound(reporter.feed(random_event(rng, keys)))
    assert_sound(reporter.flush())


def without(mapping: dict, key: str) -> dict:
    return {k: v for k, v in mapping.items() if k != key}


def test_golden_lines_with_one_key_removed_never_raise():
    reporter = CodexReporter()
    for event in golden_events():
        for key in event:
            assert_sound(reporter.feed(without(event, key)))
        for nested in ("item", "usage"):
            inner = event.get(nested)
            for key in inner or {}:
                assert_sound(reporter.feed({**event, nested: without(inner, key)}))


def test_the_codex_reporter_imports_neither_watch_nor_rich():
    source = (LOOP / "watcher" / "reporters" / "codex.py").read_text()
    imported = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            imported |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert not imported & {"watch", "rich"}


def test_watch_py_holds_no_codex_event_names():
    source = (LOOP / "watch.py").read_text()
    for name in (
        "item.started",
        "item.completed",
        "turn.started",
        "turn.completed",
        "codex_item",
        "close_codex",
        "CODEX_REVIEW_RE",
    ):
        assert name not in source, name
    assert 'SESSION.engine == "codex"' not in source


def test_the_harness_files_list_the_codex_reporter():
    files = (LOOP / "harness-files").read_text().splitlines()
    assert "watcher/reporters/codex.py" in files


# --- the fold, and watch.py on top of it ---------------------------------------

_spec = importlib.util.spec_from_file_location("codex_watch", LOOP / "watch.py")
watch = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(watch)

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


@pytest.fixture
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


def values() -> dict:
    return {field: getattr(watch.SESSION, field) for field in FIELDS}


def test_a_marker_with_a_stamp_does_not_move_last():
    folded = watch.Session("fold.jsonl")
    fold(folded, Marker(STARTED))
    assert folded.last is None


def test_the_summary_and_the_replay_fold_the_same_codex_values(isolated, capsys):
    log = FIXTURES / "codex.jsonl"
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
    assert summarized["last"] is None
    assert summarized["result_at"] is None
    assert summarized["first"] == datetime.fromisoformat(STARTED)


def test_a_live_codex_session_moves_last_on_the_clock(isolated):
    for event in golden_events():
        watch.feed(json.dumps(event))
    assert watch.SESSION.last is not None
    assert watch.SESSION.finished == watch.SESSION.last
    assert watch.SESSION.elapsed() != "?"
