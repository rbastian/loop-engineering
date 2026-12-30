"""FreehandReporter: raw `freehand -p --json` events in, shared watcher events
out (lpe-4fx.6).

These tests feed the reporter raw events directly and check the shared events
it returns, then feed the golden freehand log through watch.py to check that
the printing path and the summary path fold it the same way. The last tests
check that the old dispatch and cost tables are gone from watch.py, and what
the watcher does with an engine that has no reporter.
"""

import ast
import importlib.util
import json
import random
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from watcher.classify import classify_command
from watcher.events import (
    Closed,
    Event,
    Marker,
    Notice,
    SessionStarted,
    Text,
    ToolCall,
    Usage,
)
from watcher.reporters import REPORTERS, Reporter, reporter_for
from watcher.reporters.agy import AgyReporter
from watcher.reporters.claude import ClaudeReporter
from watcher.reporters.codex import CodexReporter
from watcher.reporters.freehand import FreehandReporter

LOOP = Path(__file__).resolve().parents[1]
FIXTURES = LOOP / "tests" / "fixtures" / "watch"
EVENT_TYPES = Event.__args__
MODEL = "claude-opus-5-5"


def fed(reporter: FreehandReporter, *events: dict) -> list:
    """Everything the reporter returns for `events`, in order."""
    return [shared for event in events for shared in reporter.feed(event)]


def ev(kind: str, **fields) -> dict:
    return {"type": kind, **fields}


def result(**usage) -> dict:
    return ev("result", status="ok", summary="done", session="s1", usage=usage)


def usage_event(**fields) -> Usage:
    values = {"turns": 0, "tools": None, "output": 0, "thinking": 0}
    values |= {"context": 0, "cached": 0, "inputs": None, **fields}
    return Usage(**values, stamp=None)


def golden_events(name: str = "freehand") -> list[dict]:
    lines = (FIXTURES / f"{name}.jsonl").read_text().splitlines()
    return [json.loads(line) for line in lines if line.strip()]


# --- the registry ------------------------------------------------------------


def test_the_registry_gives_freehand_its_reporter():
    assert REPORTERS["freehand"] is FreehandReporter
    reporter = reporter_for("freehand", model=MODEL)
    assert isinstance(reporter, FreehandReporter)
    assert isinstance(reporter, Reporter)


def test_each_reporter_says_whether_its_events_carry_a_clock():
    assert ClaudeReporter.has_clock is True
    assert CodexReporter.has_clock is False
    assert AgyReporter.has_clock is False
    assert FreehandReporter.has_clock is False


# --- one event kind at a time --------------------------------------------------


@pytest.mark.parametrize("kind", ["loop.session", "ralph.session"])
def test_the_session_line_gives_nothing(kind):
    assert FreehandReporter().feed(ev(kind, engine="freehand", model=MODEL)) == []


def test_the_session_event_is_the_marker():
    events = FreehandReporter().feed(ev("session", schema=1, id="s1"))
    assert events == [Marker(None)]


def test_a_model_call_counts_a_turn():
    reporter = FreehandReporter()
    assert reporter.feed(ev("model_call", turn=1)) == [usage_event(turns=1)]
    assert reporter.feed(ev("model_call", turn=2)) == [usage_event(turns=2)]


def test_a_tool_start_is_a_classified_tool_call():
    raw = "bd update lpe-abc --claim  &&\n git checkout -b feat/x origin/main"
    events = FreehandReporter().feed(
        ev("tool_start", name="bash", args={"command": raw})
    )
    assert events == [
        ToolCall(
            *classify_command(" ".join(raw.split())),
            style=None,
            command=raw,
            stamp=None,
        )
    ]


@pytest.mark.parametrize("args", [{}, {"command": ""}, {"command": 3}, None, "x"])
def test_a_tool_start_without_a_command_is_a_bare_bash_line(args):
    events = FreehandReporter().feed(ev("tool_start", name="bash", args=args))
    assert events == [ToolCall("-", "bash", "", None, None, None)]


def test_text_is_held_until_the_next_model_call():
    reporter = FreehandReporter()
    assert (
        fed(reporter, ev("text", delta="The gate "), ev("text", delta="passes.")) == []
    )
    assert reporter.feed(ev("model_call", turn=1)) == [
        Text("The gate passes.", None),
        usage_event(turns=1),
    ]


def test_text_is_flushed_before_a_tool_start():
    reporter = FreehandReporter()
    reporter.feed(ev("text", delta="Claiming."))
    events = reporter.feed(ev("tool_start", args={"command": "ls"}))
    assert events[0] == Text("Claiming.", None)
    assert isinstance(events[1], ToolCall)


def test_text_is_flushed_before_the_result():
    reporter = FreehandReporter()
    reporter.feed(ev("text", delta="Done."))
    events = reporter.feed(result(cost_usd=1.0, output_tokens=10))
    assert events[0] == Text("Done.", None)
    assert [type(e) for e in events[1:]] == [Usage, Closed]


def test_flush_gives_the_held_text_once():
    reporter = FreehandReporter()
    fed(reporter, ev("text", delta="Stopped "), ev("text", delta="mid-thought."))
    assert reporter.flush() == [Text("Stopped mid-thought.", None)]
    assert reporter.flush() == []


def test_a_text_delta_that_is_not_a_string_is_skipped():
    reporter = FreehandReporter()
    fed(reporter, ev("text", delta=3), ev("text"), ev("text", delta="ok"))
    assert reporter.flush() == [Text("ok", None)]


def test_nothing_held_flushes_nothing():
    reporter = FreehandReporter()
    assert reporter.feed(ev("model_call")) == [usage_event(turns=1)]
    assert reporter.flush() == []


def test_a_retry_is_a_notice():
    events = FreehandReporter().feed(
        ev("retry", reason="rate limited", status=429, wait_s=4.6, attempt=2)
    )
    assert events == [Notice("retry", "rate limited, waiting 5s (attempt 2)", None)]


@pytest.mark.parametrize("wait", [None, "4", True, float("nan"), float("inf")])
def test_a_retry_with_no_usable_wait_says_so(wait):
    events = FreehandReporter().feed(
        ev("retry", reason="overloaded", wait_s=wait, attempt=1)
    )
    assert events == [Notice("retry", "overloaded, waiting ?s (attempt 1)", None)]


def test_the_result_gives_the_whole_sessions_usage_and_its_cost():
    reporter = FreehandReporter()
    fed(reporter, ev("model_call"), ev("model_call"))
    events = reporter.feed(
        result(
            model_calls=7,
            tool_calls=12,
            input_tokens=120_000,
            cached_tokens=80_000,
            output_tokens=3_400,
            cost_usd=1.234,
        )
    )
    assert events == [
        usage_event(turns=7, tools=12, output=3_400, cached=80_000, inputs=120_000),
        Closed(1.234, "reported", None, None),
    ]


def test_a_result_without_counts_keeps_the_turns_and_leaves_the_tools_to_the_fold():
    reporter = FreehandReporter()
    fed(reporter, ev("model_call"), ev("model_call"), ev("model_call"))
    events = reporter.feed(result(tool_calls=0, cost_usd=0, output_tokens=0))
    assert events[0] == usage_event(turns=3, tools=None, inputs=0)


@pytest.mark.parametrize(
    ("cost", "output", "closed"),
    [
        (1.5, 100, Closed(1.5, "reported", None, None)),
        (2, 0, Closed(2.0, "reported", None, None)),
        (0, 0, Closed(0.0, "reported", None, None)),
        (0.0, 0, Closed(0.0, "reported", None, None)),
        (0, 100, Closed(None, "unknown", None, None)),
        (None, 100, Closed(None, "unknown", None, None)),
        ("1.5", 100, Closed(None, "unknown", None, None)),
        (-1.0, 100, Closed(None, "unknown", None, None)),
        (True, 100, Closed(None, "unknown", None, None)),
        (float("nan"), 100, Closed(None, "unknown", None, None)),
        (float("inf"), 100, Closed(None, "unknown", None, None)),
        (10**400, 100, Closed(None, "unknown", None, None)),
    ],
)
def test_freehands_three_cost_cases(cost, output, closed):
    events = FreehandReporter().feed(result(output_tokens=output, cost_usd=cost))
    assert events[-1] == closed
    if closed.cost is not None:
        assert isinstance(closed.cost, float)


def test_a_result_with_no_cost_at_all_is_unknown():
    events = FreehandReporter().feed(result(output_tokens=5))
    assert events[-1] == Closed(None, "unknown", None, None)


def test_a_result_whose_usage_is_not_a_dict_is_unknown():
    reporter = FreehandReporter()
    reporter.feed(ev("model_call"))
    events = reporter.feed(ev("result", usage=[1, 2]))
    assert events == [
        usage_event(turns=1, inputs=0),
        Closed(None, "unknown", None, None),
    ]


@pytest.mark.parametrize(
    "event",
    [
        ev("reasoning", delta="secret"),
        ev("tool_end", name="bash", result="ok"),
        ev("telemetry", payload={"x": 1}),
        ev("something_new"),
        {"no": "type"},
    ],
)
def test_other_events_give_nothing(event):
    assert FreehandReporter().feed(event) == []


@pytest.mark.parametrize("event", [None, 3, "text", [1], 1.5])
def test_an_event_that_is_not_a_dict_gives_nothing(event):
    assert FreehandReporter().feed(event) == []


def test_the_golden_log_gives_the_expected_shared_events():
    reporter = FreehandReporter(model=MODEL)
    events = fed(reporter, *golden_events()) + reporter.flush()
    kinds = [type(e).__name__ for e in events]
    assert kinds.count("Marker") == 1
    assert kinds.count("ToolCall") == 7
    assert kinds.count("Notice") == 1
    assert kinds[-2:] == ["Usage", "Closed"]
    assert [e.text for e in events if isinstance(e, Text)] == [
        "Checkpoint committed; the retry helper comes next."
    ]
    assert events[-1] == Closed(1.875, "reported", None, None)


# --- bad input never raises ----------------------------------------------------

VALUES = (
    None,
    True,
    False,
    0,
    -1,
    7,
    10**400,
    1.5,
    -2.5,
    float("nan"),
    float("inf"),
    "",
    "x",
    "bd update lpe-abc --claim",
    [1, "a"],
    {"k": 1},
)
TYPES = [
    "loop.session",
    "ralph.session",
    "session",
    "model_call",
    "tool_start",
    "tool_end",
    "text",
    "reasoning",
    "retry",
    "result",
    "telemetry",
]
NESTED = ("args", "usage")


def golden_keys() -> list[str]:
    """Every key the golden logs use, at any depth."""
    keys = set()
    for name in ("freehand", "freehand-crash"):
        for event in golden_events(name):
            keys |= set(event)
            for nested in NESTED:
                if isinstance(event.get(nested), dict):
                    keys |= set(event[nested])
    return sorted(keys)


def assert_sound(events) -> None:
    assert isinstance(events, list)
    for event in events:
        assert isinstance(event, EVENT_TYPES)
        assert event.stamp is None
        if isinstance(event, Usage):
            for field in ("turns", "output", "thinking", "context", "cached"):
                value = getattr(event, field)
                assert isinstance(value, int) and not isinstance(value, bool)
                assert value >= 0
            for field in ("tools", "inputs"):
                value = getattr(event, field)
                assert value is None or (
                    isinstance(value, int)
                    and not isinstance(value, bool)
                    and value >= 0
                )
        if isinstance(event, ToolCall):
            assert event.command is None or isinstance(event.command, str)
            for field in ("phase", "label", "detail"):
                assert isinstance(getattr(event, field), str)
        if isinstance(event, (Text, Notice)):
            assert isinstance(event.text, str)
        if isinstance(event, SessionStarted):
            assert isinstance(event.cwd, str)
        if isinstance(event, Closed):
            assert event.cost_kind in ("reported", "unknown")
            assert event.cost is None or (
                isinstance(event.cost, float) and 0 <= event.cost < float("inf")
            )
            assert (event.cost is None) == (event.cost_kind == "unknown")
            assert event.duration is None


def random_event(rng: random.Random, keys: list[str], depth: int = 0) -> dict:
    event = {}
    for key in rng.sample(keys, rng.randint(1, 8)):
        value = rng.choice(VALUES)
        if isinstance(value, dict) and depth < 2:
            value = random_event(rng, keys, depth + 1)
        event[key] = value
    if depth == 0 and rng.random() < 0.8:
        event["type"] = rng.choice(TYPES)
    if depth == 0:
        for key in NESTED:
            if rng.random() < 0.4:
                event[key] = random_event(rng, keys, depth + 1)
    return event


def test_random_events_never_raise_and_stay_sound():
    rng = random.Random(0)
    keys = golden_keys()
    reporter = FreehandReporter(model=MODEL)
    for _ in range(500):
        assert_sound(reporter.feed(random_event(rng, keys)))
    assert_sound(reporter.flush())


def without(mapping: dict, key: str) -> dict:
    return {k: v for k, v in mapping.items() if k != key}


def removals(event: dict):
    """`event` with one key removed, also inside args and usage."""
    for key in event:
        yield without(event, key)
    for nested in NESTED:
        inner = event.get(nested)
        if isinstance(inner, dict):
            for key in inner:
                yield {**event, nested: without(inner, key)}


def test_golden_lines_with_one_key_removed_never_raise():
    reporter = FreehandReporter(model=MODEL)
    count = 0
    inner = 0
    for event in golden_events():
        for smaller in removals(event):
            assert_sound(reporter.feed(smaller))
            count += 1
            inner += any(
                isinstance(event.get(n), dict) and smaller.get(n) != event[n]
                for n in NESTED
            )
    assert_sound(reporter.flush())
    assert count > 80
    # Removals inside args and usage, not only at the top.
    assert inner > 20


# --- the module boundaries ------------------------------------------------------


def imports_of(path: Path) -> set[str]:
    imported = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            imported |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    return imported


def test_the_freehand_reporter_imports_neither_watch_nor_rich():
    assert not imports_of(LOOP / "watcher" / "reporters" / "freehand.py") & {
        "watch",
        "rich",
    }


def test_watch_py_holds_no_freehand_event_names():
    source = (LOOP / "watch.py").read_text()
    for name in (
        "freehand_event",
        "close_freehand",
        "flush_text",
        "model_call",
        "tool_start",
        "self.text",
        "SESSION.text",
    ):
        assert name not in source, name


def test_the_old_cost_and_engine_tables_are_gone_from_the_code():
    pattern = re.compile(
        r"\b(?:UNPRICED(?!_SESSIONS)|SELF_PRICED|ESTIMATED|COST_WORDING|CLOCKLESS)\b"
    )
    sources = [LOOP / "watch.py", *sorted((LOOP / "watcher").rglob("*.py"))]
    for path in sources:
        for number, line in enumerate(path.read_text().splitlines(), 1):
            assert not pattern.search(line), f"{path.name}:{number}: {line}"


def test_the_harness_files_list_the_freehand_reporter():
    files = (LOOP / "harness-files").read_text().splitlines()
    assert "watcher/reporters/freehand.py" in files
    assert files.index("watcher/reporters/freehand.py") == (
        files.index("watcher/reporters/agy.py") + 1
    )


# --- the fold, and watch.py on top of it ---------------------------------------

_spec = importlib.util.spec_from_file_location("freehand_watch", LOOP / "watch.py")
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
    "cost_kind",
    "reports_tools",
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
    monkeypatch.setattr(watch, "POLL_SECONDS", 0)
    monkeypatch.setattr(
        watch.subprocess, "run", lambda *a, **k: SimpleNamespace(stdout="")
    )
    yield
    watch.use_prefix(None)


def values() -> dict:
    return {field: getattr(watch.SESSION, field) for field in FIELDS}


def test_the_summary_and_the_replay_fold_the_same_freehand_values(isolated, capsys):
    log = FIXTURES / "freehand.jsonl"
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
    assert summarized["bead"] == "lpe-abc"
    assert summarized["tools"] == 7
    assert summarized["cost"] == pytest.approx(1.875)
    assert summarized["cost_kind"] == "reported"
    assert summarized["reports_tools"] is True


# --- an engine with no reporter -------------------------------------------------

NO_REPORTER = "no reporter for engine martian"


def martian_log(path: Path) -> Path:
    lines = [
        {"type": "loop.session", "engine": "martian", "model": "m1"},
        {"type": "assistant", "message": {"content": []}},
        {"type": "result", "total_cost_usd": 1.0},
        {"event": "result", "result": {"usage": {}}},
    ]
    path.write_text("".join(json.dumps(line) + "\n" for line in lines))
    return path


def test_replay_says_once_that_an_engine_has_no_reporter(isolated, tmp_path, capsys):
    log = martian_log(tmp_path / "20261226-100000.jsonl")

    watch.replay(log)

    out = capsys.readouterr().out
    assert out.count(NO_REPORTER) == 1
    assert watch.SESSION.closed is False
    assert watch.SESSION.turns == 0


class Stop(Exception):
    pass


def paths(*targets: Path):
    remaining = [target for target in targets for _ in range(2)]

    def path_of():
        if not remaining:
            raise Stop
        return remaining.pop(0)

    return path_of


def test_follow_says_once_per_log_that_an_engine_has_no_reporter(
    isolated, tmp_path, capsys
):
    first = martian_log(tmp_path / "20261226-100000.jsonl")
    second = martian_log(tmp_path / "20261226-110000.jsonl")

    with pytest.raises(Stop):
        watch.follow(paths(first, second))

    assert capsys.readouterr().out.count(NO_REPORTER) == 2


def test_follow_from_the_start_says_it_once_too(isolated, tmp_path, capsys):
    log = martian_log(tmp_path / "20261226-100000.jsonl")

    with pytest.raises(Stop):
        watch.follow(paths(log), from_start=True)

    assert capsys.readouterr().out.count(NO_REPORTER) == 1


def test_summary_prints_nothing_for_an_engine_with_no_reporter(
    isolated, tmp_path, capsys
):
    log = martian_log(tmp_path / "20261226-100000.jsonl")

    assert watch.main(["--summary", str(log), "--prefix", "lpe"]) == 0

    out = capsys.readouterr().out
    summary = json.loads(out)
    assert NO_REPORTER not in out
    assert summary["closed"] is False
    assert summary["note"] is None
