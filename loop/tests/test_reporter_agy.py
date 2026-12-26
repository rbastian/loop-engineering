"""AgyReporter: raw Antigravity `agy` JSON events in, shared watcher events out
(lpe-4fx.5).

These tests feed the reporter raw events directly and check the shared events
it returns, then feed the golden agy log through watch.py to check that the
printing path and the summary path fold it the same way.
"""

import ast
import importlib.util
import json
import random
import re
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from watcher.classify import classify_agy_tool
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

LOOP = Path(__file__).resolve().parents[1]
FIXTURES = LOOP / "tests" / "fixtures" / "watch"
EVENT_TYPES = Event.__args__
STARTED = "2026-12-04T08:00:00Z"
MODEL = "gemini-4-hydrogen"


def fed(reporter: AgyReporter, *events: dict) -> list:
    """Everything the reporter returns for `events`, in order."""
    return [shared for event in events for shared in reporter.feed(event)]


def step(**fields) -> dict:
    return {"event": "step_update", "step_update": fields}


def tool(name, params, state="ACTIVE", output=None) -> dict:
    info = {"name": name, "parameters": params}
    if output is not None:
        info["output"] = output
    return step(state=state, step_type="tool", tool_name=name, tool_info=info)


def response(text="Done.", **usage) -> dict:
    return step(state="DONE", step_type="agent_response", response=text, usage=usage)


def result(duration=None, num_turns=None, **usage) -> dict:
    res = {"status": "SUCCESS", "usage": usage}
    if duration is not None:
        res["duration_seconds"] = duration
    if num_turns is not None:
        res["num_turns"] = num_turns
    return {"event": "result", "result": res}


def usage(**values) -> Usage:
    fields = {"turns": 0, "output": 0, "thinking": 0, "context": 0, "cached": 0}
    return Usage(tools=None, inputs=None, stamp=None, **(fields | values))


UNKNOWN = Closed(None, "unknown", None, None)


class Prices:
    """A stand-in for watch.estimate that records its calls."""

    def __init__(self, answer=(1.25, "2026-11-29")) -> None:
        self.answer = answer
        self.calls = []

    def __call__(self, provider, model, **counts):
        self.calls.append((provider, model, counts))
        return self.answer


# --- the registry -----------------------------------------------------------


def test_the_registry_serves_agy_with_the_agy_reporter():
    assert REPORTERS["agy"] is AgyReporter


def test_reporter_for_agy_builds_an_agy_reporter_with_its_model():
    prices = Prices()
    reporter = reporter_for("agy", estimate=prices, cwd="/work", model=MODEL)
    assert isinstance(reporter, AgyReporter)
    assert isinstance(reporter, Reporter)
    assert reporter.engine == "agy"
    assert reporter.model == MODEL
    assert reporter.cwd == "/work"
    assert reporter.estimate is prices


@pytest.mark.parametrize("engine", ["claude", "fw", "codex"])
def test_reporter_for_passes_a_model_the_other_reporters_ignore(engine):
    assert reporter_for(engine, model=MODEL) is not None


# --- one raw event at a time ------------------------------------------------


@pytest.mark.parametrize("kind", ["loop.session", "ralph.session"])
def test_a_session_line_records_its_model_and_gives_nothing(kind):
    reporter = AgyReporter()
    event = {"type": kind, "engine": "agy", "model": MODEL, "started": STARTED}
    assert reporter.feed(event) == []
    assert reporter.model == MODEL


@pytest.mark.parametrize("model", [None, "", 12, ["x"]])
def test_a_session_line_with_no_model_keeps_the_model(model):
    reporter = AgyReporter(model="kept")
    assert reporter.feed({"type": "loop.session", "model": model}) == []
    assert reporter.model == "kept"


def test_init_starts_the_session_with_its_cwd_and_a_marker():
    reporter = AgyReporter()
    event = {"event": "init", "init": {"cwd": "/work/proj", "conversation_id": "c"}}
    assert reporter.feed(event) == [
        SessionStarted("agy", "", None, "/work/proj", None),
        Marker(None),
    ]
    assert reporter.cwd == "/work/proj"


@pytest.mark.parametrize("init", [None, "x", {}, {"cwd": 5}, {"cwd": None}])
def test_init_with_no_cwd_starts_with_an_empty_cwd(init):
    reporter = AgyReporter(cwd="/old")
    assert reporter.feed({"event": "init", "init": init}) == [
        SessionStarted("agy", "", None, "", None),
        Marker(None),
    ]
    assert reporter.cwd == ""


def test_an_active_command_is_a_classified_tool_call_with_its_command():
    params = {"CommandLine": "bd update lpe-abc --claim", "Cwd": "/work"}
    [call] = AgyReporter().feed(tool("run_command", params))
    expected = classify_agy_tool("run_command", params, "")
    assert call == ToolCall(*expected, None, "bd update lpe-abc --claim", None)


def test_an_active_file_tool_is_classified_relative_to_the_init_cwd():
    reporter = AgyReporter()
    reporter.feed({"event": "init", "init": {"cwd": "/work/proj"}})
    params = {"AbsolutePath": "/work/proj/src/parser.py"}
    [call] = reporter.feed(tool("view_file", params))
    expected = classify_agy_tool("view_file", params, "/work/proj")
    assert call == ToolCall(*expected, None, None, None)
    assert call.detail == "src/parser.py"


def test_the_tool_name_falls_back_to_the_tool_info_name():
    event = step(
        state="ACTIVE",
        step_type="tool",
        tool_info={"name": "grep_search", "parameters": {"Query": "parse"}},
    )
    [call] = AgyReporter().feed(event)
    assert (call.phase, call.label, call.detail) == ("-", "grep_search", "parse")


@pytest.mark.parametrize("name", [None, 7, ["run_command"]])
def test_a_tool_with_no_name_string_is_named_by_a_question_mark(name):
    event = step(
        state="ACTIVE", step_type="tool", tool_name=name, tool_info={"name": name}
    )
    [call] = AgyReporter().feed(event)
    assert call == ToolCall("-", "?", "", None, None, None)


@pytest.mark.parametrize("line", [None, "", 5, ["ls"]])
def test_a_command_with_no_command_line_has_no_command(line):
    [call] = AgyReporter().feed(tool("run_command", {"CommandLine": line}))
    assert call == ToolCall("-", "shell", "", None, None, None)


def test_a_finished_command_that_exited_0_gives_nothing():
    event = tool(
        "run_command",
        {"CommandLine": "ls"},
        "DONE",
        "a\nb\nCommand exited with code 0.\n",
    )
    assert AgyReporter().feed(event) == []


def test_a_finished_command_that_failed_is_a_notice():
    event = tool(
        "run_command",
        {"CommandLine": "uv run   pytest -q"},
        "DONE",
        "1 failed\nCommand exited with code 1.\n",
    )
    assert AgyReporter().feed(event) == [
        Notice("FAILED", "exit 1  uv run pytest -q", None)
    ]


def test_a_failed_command_shows_at_most_80_characters():
    raw = "echo " + "x" * 200
    event = tool(
        "run_command", {"CommandLine": raw}, "DONE", "Command exited with code 2."
    )
    [notice] = AgyReporter().feed(event)
    assert notice.text == f"exit 2  {raw[:80]}"


def test_a_failed_command_with_no_command_line_shows_only_the_code():
    event = tool("run_command", {}, "DONE", "Command exited with code 3.")
    assert AgyReporter().feed(event) == [Notice("FAILED", "exit 3  ", None)]


@pytest.mark.parametrize("output", [None, "", "no code here", 1, ["x"]])
def test_a_finished_command_with_no_exit_code_gives_nothing(output):
    event = tool("run_command", {"CommandLine": "ls"}, "DONE")
    event["step_update"]["tool_info"]["output"] = output
    assert AgyReporter().feed(event) == []


def test_a_finished_file_tool_gives_nothing():
    event = tool(
        "view_file", {"AbsolutePath": "/x"}, "DONE", "Command exited with code 1."
    )
    assert AgyReporter().feed(event) == []


def test_an_agent_response_is_usage_and_no_text():
    reporter = AgyReporter()
    events = reporter.feed(
        response(
            "Claimed it.",
            input_tokens=9000,
            output_tokens=120,
            thinking_tokens=340,
            cache_read_tokens=6000,
        )
    )
    assert events == [
        usage(turns=1, output=120, thinking=340, context=15000, cached=6000)
    ]
    assert not any(isinstance(event, Text) for event in events)


def test_responses_add_output_and_thinking_and_keep_the_context_high_mark():
    reporter = AgyReporter()
    reporter.feed(
        response(
            input_tokens=9000,
            output_tokens=120,
            thinking_tokens=340,
            cache_read_tokens=6000,
        )
    )
    [totals] = reporter.feed(
        response(
            input_tokens=10, output_tokens=5, thinking_tokens=1, cache_read_tokens=2
        )
    )
    assert totals == usage(turns=2, output=125, thinking=341, context=15000, cached=2)


@pytest.mark.parametrize(
    "bad",
    [
        None,
        "x",
        [1],
        {
            "input_tokens": -1,
            "output_tokens": True,
            "thinking_tokens": 1.5,
            "cache_read_tokens": "9",
        },
    ],
    ids=["none", "str", "list", "bad values"],
)
def test_a_response_with_bad_usage_counts_a_turn_and_zero_tokens(bad):
    event = step(state="DONE", step_type="agent_response", usage=bad)
    assert AgyReporter().feed(event) == [usage(turns=1)]


def test_the_result_replaces_the_totals_and_closes_with_its_duration():
    reporter = AgyReporter()
    reporter.feed(
        response(
            input_tokens=1, output_tokens=2, thinking_tokens=3, cache_read_tokens=4
        )
    )
    events = reporter.feed(
        result(
            431.5,
            3,
            input_tokens=34000,
            output_tokens=420,
            thinking_tokens=1010,
            cache_read_tokens=26000,
        )
    )
    assert events == [
        usage(turns=1, output=420, thinking=1010, context=5, cached=26000),
        Closed(None, "unknown", None, None, duration=431.5),
    ]


def test_the_result_keeps_the_running_totals_where_it_has_none():
    reporter = AgyReporter()
    reporter.feed(
        response(
            input_tokens=1, output_tokens=2, thinking_tokens=3, cache_read_tokens=4
        )
    )
    [totals, _] = reporter.feed(result(output_tokens=0, thinking_tokens=-1))
    assert totals == usage(turns=1, output=2, thinking=3, context=5, cached=4)


def test_the_result_turns_fill_in_only_when_no_response_was_read():
    assert AgyReporter().feed(result(num_turns=4))[0].turns == 4
    reporter = AgyReporter()
    reporter.feed(response())
    assert reporter.feed(result(num_turns=4))[0].turns == 1


@pytest.mark.parametrize("turns", [0, -2, True, 2.0, "3", None])
def test_result_turns_that_are_not_a_positive_count_are_ignored(turns):
    assert AgyReporter().feed(result(num_turns=turns))[0].turns == 0


@pytest.mark.parametrize("duration", [0, 0.0, 42, 431.5])
def test_a_finite_non_negative_duration_is_kept(duration):
    [_, closed] = AgyReporter().feed(result(duration))
    assert closed.duration == duration


@pytest.mark.parametrize(
    "duration", [-1, -0.5, True, False, "60", float("inf"), float("nan"), 10**400, [1]]
)
def test_a_bad_duration_is_none(duration):
    event = {"event": "result", "result": {"duration_seconds": duration}}
    [_, closed] = AgyReporter().feed(event)
    assert closed.duration is None


@pytest.mark.parametrize("res", [None, "x", [1], {}, {"usage": "x"}])
def test_a_result_with_no_usage_still_closes(res):
    assert AgyReporter().feed({"event": "result", "result": res}) == [usage(), UNKNOWN]


# --- the cost -----------------------------------------------------------------


def test_the_result_is_estimated_at_google_prices_with_thinking_as_output():
    prices = Prices((0.063675, "2026-11-29"))
    reporter = AgyReporter(estimate=prices, model=MODEL)
    [_, closed] = reporter.feed(
        result(
            431.5,
            input_tokens=34000,
            output_tokens=420,
            thinking_tokens=1010,
            cache_read_tokens=26000,
        )
    )
    assert prices.calls == [
        (
            "google",
            MODEL,
            {"inputs": 34000, "cached": 26000, "written": 0, "output": 1430},
        )
    ]
    assert closed == Closed(0.063675, "estimated", "2026-11-29", None, duration=431.5)


def test_the_model_of_the_session_line_prices_the_result():
    prices = Prices()
    reporter = AgyReporter(estimate=prices)
    reporter.feed({"type": "loop.session", "model": MODEL})
    reporter.feed(result(output_tokens=1))
    assert prices.calls[0][1] == MODEL


def test_the_golden_log_is_priced_like_the_summary():
    summary = json.loads((FIXTURES / "agy.summary.json").read_text())
    reporter = AgyReporter(estimate=watch.estimate, model=MODEL)
    *_, closed = fed(reporter, *golden_events())
    assert closed.cost == pytest.approx(summary["cost"])
    assert closed.prices_of == summary["prices_of"]
    assert closed.cost_kind == "estimated"


def test_an_unpriced_model_is_unknown():
    reporter = AgyReporter(estimate=Prices(None), model="gemini-unpriced")
    assert reporter.feed(result(output_tokens=5))[-1] == UNKNOWN


def test_no_estimate_is_unknown():
    reporter = AgyReporter(model=MODEL)
    assert reporter.feed(result(output_tokens=5))[-1] == UNKNOWN


def test_no_model_is_unknown_and_never_asks_the_prices():
    def refuse(*args, **kwargs):
        raise AssertionError("a session with no model has no price")

    reporter = AgyReporter(estimate=refuse)
    assert reporter.feed(result(output_tokens=5))[-1] == UNKNOWN


def test_bad_usage_is_priced_as_absent():
    prices = Prices()
    reporter = AgyReporter(estimate=prices, model=MODEL)
    reporter.feed(
        result(
            input_tokens=-1,
            output_tokens=True,
            thinking_tokens=2.5,
            cache_read_tokens="9",
        )
    )
    assert prices.calls[0][2] == {"inputs": 0, "cached": 0, "written": 0, "output": 0}


@pytest.mark.parametrize(
    "answer",
    [(-0.5, "d"), (float("inf"), "d"), (float("nan"), "d"), (10**400, "d")],
    ids=["negative", "inf", "nan", "too big"],
)
def test_an_unsound_estimate_is_unknown(answer):
    reporter = AgyReporter(estimate=Prices(answer), model=MODEL)
    assert reporter.feed(result(output_tokens=5))[-1] == UNKNOWN


def test_an_estimate_that_overflows_is_unknown():
    def overflow(*args, **kwargs):
        raise OverflowError

    reporter = AgyReporter(estimate=overflow, model=MODEL)
    assert reporter.feed(result(output_tokens=5))[-1] == UNKNOWN


def test_huge_token_counts_are_unknown_at_real_prices():
    reporter = AgyReporter(estimate=watch.estimate, model=MODEL)
    event = result(output_tokens=10**400, input_tokens=10**400)
    assert reporter.feed(event)[-1] == UNKNOWN


# --- everything else ------------------------------------------------------------


@pytest.mark.parametrize(
    "event",
    [
        step(state="ACTIVE", step_type="agent_response"),
        step(state="RUNNING", step_type="tool", tool_name="run_command"),
        step(state="DONE", step_type="user_input"),
        {"event": "step_update", "step_update": "x"},
        {"event": "step_update"},
        {"event": "something_new"},
        {"type": "assistant"},
        {},
    ],
)
def test_other_events_give_nothing(event):
    assert AgyReporter().feed(event) == []


@pytest.mark.parametrize("event", [None, 3, "x", [1], ["result"]])
def test_an_event_that_is_not_a_dict_gives_nothing(event):
    assert AgyReporter().feed(event) == []


def test_flush_holds_nothing():
    assert AgyReporter().flush() == []


# --- the golden log ---------------------------------------------------------


def golden_events(name: str = "agy") -> list[dict]:
    lines = (FIXTURES / f"{name}.jsonl").read_text().splitlines()
    return [json.loads(line) for line in lines]


def test_the_golden_log_gives_the_summarys_totals():
    summary = json.loads((FIXTURES / "agy.summary.json").read_text())
    events = fed(AgyReporter(), *golden_events())

    assert events[:2] == [
        SessionStarted("agy", "", None, "/work/proj-ralph", None),
        Marker(None),
    ]
    *_, totals, closed = events
    assert closed == Closed(None, "unknown", None, None, duration=431.5)
    for field in ("turns", "output", "thinking", "context", "cached"):
        assert getattr(totals, field) == summary[field], field
    assert len([e for e in events if isinstance(e, ToolCall)]) == summary["tools"]
    assert not any(isinstance(e, Text) for e in events)
    assert [e.text for e in events if isinstance(e, Notice)] == [
        "exit 1  uv run pytest -q"
    ]


# --- bad input --------------------------------------------------------------

VALUES = (
    None,
    -3,
    7,
    0,
    True,
    1.5,
    1e20,
    float("inf"),
    10**400,
    "x",
    "",
    [1, "a"],
    {"k": 1},
)
EVENTS = ["init", "step_update", "result", "something"]
TYPES = ["loop.session", "ralph.session"]
STEP_TYPES = ["tool", "agent_response", "user_input"]
STATES = ["ACTIVE", "DONE", "ERROR"]
TOOLS = ["run_command", "view_file", "write_to_file", "grep_search"]
NESTED = ("init", "step_update", "tool_info", "parameters", "result", "usage")


def walk(mapping: dict):
    """`mapping` and every dict nested in it under a NESTED key."""
    yield mapping
    for key in NESTED:
        inner = mapping.get(key)
        if isinstance(inner, dict):
            yield from walk(inner)


def golden_keys() -> list[str]:
    """Every key the golden logs use, at any depth."""
    keys = set()
    for name in ("agy", "agy-crash"):
        for event in golden_events(name):
            for mapping in walk(event):
                keys |= set(mapping)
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
            for field in ("phase", "label", "detail"):
                assert isinstance(getattr(event, field), str)
        if isinstance(event, (Text, Notice)):
            assert isinstance(event.text, str)
        if isinstance(event, SessionStarted):
            assert isinstance(event.cwd, str)
        if isinstance(event, Closed):
            assert event.cost is None or (
                isinstance(event.cost, float) and 0 <= event.cost < float("inf")
            )
            assert event.duration is None or (
                isinstance(event.duration, (int, float))
                and not isinstance(event.duration, bool)
                and 0 <= event.duration < float("inf")
            )


def random_event(rng: random.Random, keys: list[str], depth: int = 0) -> dict:
    event = {}
    for key in rng.sample(keys, rng.randint(1, 8)):
        value = rng.choice(VALUES)
        if isinstance(value, dict) and depth < 3:
            value = random_event(rng, keys, depth + 1)
        event[key] = value
    if depth == 0:
        if rng.random() < 0.7:
            event["event"] = rng.choice(EVENTS)
        elif rng.random() < 0.5:
            event["type"] = rng.choice(TYPES)
    if rng.random() < 0.5:
        event["step_type"] = rng.choice(STEP_TYPES)
        event["state"] = rng.choice(STATES)
    if rng.random() < 0.3:
        event["tool_name"] = rng.choice(TOOLS)
    if depth < 3:
        for key in NESTED:
            if rng.random() < 0.25:
                event[key] = random_event(rng, keys, depth + 1)
    return event


def test_random_events_never_raise_and_stay_sound():
    rng = random.Random(0)
    keys = golden_keys()
    reporter = AgyReporter(estimate=watch.estimate, model=MODEL)
    for _ in range(500):
        assert_sound(reporter.feed(random_event(rng, keys)))
    assert_sound(reporter.flush())


def without(mapping: dict, key: str) -> dict:
    return {k: v for k, v in mapping.items() if k != key}


def removals(event: dict):
    """`event` with one key removed, for every key at every NESTED depth."""
    for key in event:
        yield without(event, key)
    for nested in NESTED:
        inner = event.get(nested)
        if isinstance(inner, dict):
            for smaller in removals(inner):
                yield {**event, nested: smaller}


def test_golden_lines_with_one_key_removed_never_raise():
    reporter = AgyReporter(estimate=watch.estimate, model=MODEL)
    count = 0
    for event in golden_events():
        for smaller in removals(event):
            assert_sound(reporter.feed(smaller))
            count += 1
    # Removals inside init, step_update, tool_info, parameters, result and usage.
    assert count > 100


def test_the_agy_reporter_imports_neither_watch_nor_rich():
    source = (LOOP / "watcher" / "reporters" / "agy.py").read_text()
    imported = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            imported |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert not imported & {"watch", "rich"}


def test_watch_py_holds_no_agy_event_names_outside_close_agy():
    source = (LOOP / "watch.py").read_text()
    wrapper = re.search(r"\ndef close_agy\(.*?(?=\n\S)", source, re.DOTALL)
    assert wrapper, "watch.close_agy is kept until lpe-4fx.9"
    rest = source.replace(wrapper.group(0), "")
    for name in ("step_update", "agy_step", "estimate_agy"):
        assert name not in rest, name


def test_the_harness_files_list_the_agy_reporter():
    files = (LOOP / "harness-files").read_text().splitlines()
    assert "watcher/reporters/agy.py" in files
    assert files.index("watcher/reporters/agy.py") == (
        files.index("watcher/reporters/codex.py") + 1
    )


# --- the fold, and watch.py on top of it ---------------------------------------

_spec = importlib.util.spec_from_file_location("agy_watch", LOOP / "watch.py")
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


def test_the_summary_and_the_replay_fold_the_same_agy_values(isolated, capsys):
    log = FIXTURES / "agy.jsonl"
    watch.use_prefix("lpe")

    watch.COSTS.clear()
    watch.summarize(log)
    summarized = values()

    watch.COSTS.clear()
    watch.replay(log)
    capsys.readouterr()
    replayed = values()

    assert replayed == summarized
    first = datetime.fromisoformat(STARTED)
    assert summarized["closed"] is True
    assert summarized["first"] == first
    assert summarized["last"] == first + timedelta(seconds=431.5)
    assert summarized["result_at"] == summarized["last"]
    assert summarized["bead"] == "lpe-abc"
    assert summarized["cwd"] == "/work/proj-ralph"


def test_a_live_agy_session_ends_at_its_duration(isolated):
    for event in golden_events():
        watch.feed(json.dumps(event))
    first = datetime.fromisoformat(STARTED)
    assert watch.SESSION.finished == first + timedelta(seconds=431.5)
    assert watch.SESSION.elapsed() == "7m11s"
