"""ClaudeReporter: raw Claude Code events in, shared watcher events out (lpe-4fx.3).

The reporter serves claude and fw. These tests feed it raw events directly
and check the shared events it returns, then read fw logs through a Watcher
and watch.main.
"""

import ast
import json
import random
from pathlib import Path

import pytest
from _watch_helpers import (
    FW_MODEL,
    Stop,
    feed_log,
    fw_log,
    fw_result,
    paths,
    result_line,
    session_log,
    summary_of,
    usage,
)
from watcher import core, pricing
from watcher.classify import SKILL_STYLE
from watcher.events import (
    Closed,
    Event,
    Marker,
    Notice,
    SessionStarted,
    Text,
    Thinking,
    Tick,
    ToolCall,
    Usage,
)
from watcher.reporters import REPORTERS, Reporter, reporter_for
from watcher.reporters.claude import ClaudeReporter

LOOP = Path(__file__).resolve().parents[1]
FIXTURES = LOOP / "tests" / "fixtures" / "watch"

pytestmark = pytest.mark.usefixtures("watch_env")
STAMP = "2026-12-01T10:00:05Z"
CWD = "/work/proj-ralph"
EVENT_TYPES = Event.__args__


def fed(reporter: ClaudeReporter, *events: dict) -> list:
    """Everything the reporter returns for `events`, in order."""
    return [shared for event in events for shared in reporter.feed(event)]


def assistant(*blocks: dict, usage: dict | None = None) -> dict:
    return {
        "type": "assistant",
        "timestamp": STAMP,
        "message": {"content": list(blocks), "usage": usage or {}},
    }


def of(kind: type, events: list) -> list:
    return [event for event in events if isinstance(event, kind)]


# --- the registry -----------------------------------------------------------


def test_the_registry_serves_claude_and_fw_with_the_claude_reporter():
    assert REPORTERS["claude"] is ClaudeReporter
    assert REPORTERS["fw"] is ClaudeReporter


def test_reporter_for_builds_the_engines_reporter():
    reporter = reporter_for("fw", estimate=lambda *a, **k: None, cwd=CWD)
    assert isinstance(reporter, ClaudeReporter)
    assert isinstance(reporter, Reporter)
    assert reporter.engine == "fw"


def test_reporter_for_an_engine_with_no_reporter_is_none():
    assert reporter_for("unknown") is None


# --- one raw event at a time ------------------------------------------------


def test_init_starts_the_session_and_marks_it():
    reporter = ClaudeReporter("claude")
    init = {
        "type": "system",
        "subtype": "init",
        "timestamp": STAMP,
        "cwd": CWD,
        "model": "claude-opus-5-5",
    }
    assert reporter.feed(init) == [
        SessionStarted("claude", "claude-opus-5-5", None, CWD, STAMP),
        Marker(STAMP),
    ]


def test_a_tool_use_block_is_a_classified_tool_call_with_its_command():
    reporter = ClaudeReporter("claude", cwd=CWD)
    block = {"type": "tool_use", "name": "Bash", "input": {"command": "bd ready"}}
    events = reporter.feed(assistant(block))
    assert events[0] == ToolCall("1", "find work", "bd ready", None, "bd ready", STAMP)
    assert isinstance(events[-1], Usage)


def test_a_file_tool_is_shown_relative_to_the_cwd_of_init():
    reporter = ClaudeReporter("claude")
    reporter.feed({"type": "system", "subtype": "init", "cwd": CWD, "model": "m"})
    block = {
        "type": "tool_use",
        "name": "Edit",
        "input": {"file_path": f"{CWD}/src/a.py"},
    }
    [call] = of(ToolCall, reporter.feed(assistant(block)))
    assert call == ToolCall("1", "edit code", "src/a.py", None, None, STAMP)


def test_a_skill_call_takes_the_skill_style():
    reporter = ClaudeReporter("claude")
    block = {"type": "tool_use", "name": "Skill", "input": {"skill": "simplify"}}
    [call] = of(ToolCall, reporter.feed(assistant(block)))
    assert call == ToolCall("2", "REVIEW", "/simplify", SKILL_STYLE, None, STAMP)


def test_text_and_thinking_blocks_keep_their_order():
    reporter = ClaudeReporter("claude")
    events = reporter.feed(
        assistant(
            {"type": "thinking", "thinking": "Plan it."},
            {"type": "text", "text": "Done."},
        )
    )
    assert events[:2] == [Thinking("Plan it.", STAMP), Text("Done.", STAMP)]


def test_an_assistant_event_ends_with_the_session_totals():
    reporter = ClaudeReporter("claude")
    usage = {
        "input_tokens": 6,
        "cache_read_input_tokens": 1000,
        "cache_creation_input_tokens": 300,
        "output_tokens": 40,
    }
    fed(
        reporter, assistant(usage=usage), assistant(usage={**usage, "output_tokens": 2})
    )
    events = reporter.feed(assistant(usage={"input_tokens": 5}))
    assert events == [
        Usage(
            turns=3,
            tools=None,
            output=42,
            thinking=0,
            context=1306,
            cached=0,
            inputs=None,
            stamp=STAMP,
        )
    ]


def test_thinking_tokens_add_to_the_thinking_total():
    reporter = ClaudeReporter("claude")
    event = {
        "type": "system",
        "subtype": "thinking_tokens",
        "timestamp": STAMP,
        "estimated_tokens_delta": 320,
    }
    [usage] = fed(reporter, event, event)[1:]
    assert usage.thinking == 640


def test_a_rate_limit_event_is_a_notice_with_todays_text():
    reporter = ClaudeReporter("claude")
    event = {
        "type": "rate_limit_event",
        "timestamp": STAMP,
        "rate_limit_info": {
            "status": "allowed",
            "unifiedWindows": {
                "five_hour": {"utilization": 0.42},
                "seven_day": {"utilization": 0.08},
            },
        },
    }
    assert reporter.feed(event) == [
        Notice("rate limit", "allowed — five_hour 42%, seven_day 8%", STAMP)
    ]


def test_a_result_gives_the_final_usage_then_closed():
    reporter = ClaudeReporter("claude")
    reporter.feed(assistant(usage={"output_tokens": 10}))
    result = {
        "type": "result",
        "timestamp": STAMP,
        "num_turns": 4,
        "total_cost_usd": 0.5,
        "modelUsage": {"m": {"outputTokens": 900}},
    }
    usage, closed = reporter.feed(result)
    assert (usage.turns, usage.output) == (4, 900)
    assert closed == Closed(0.5, "reported", None, STAMP)


def test_result_turns_add_up_over_results():
    reporter = ClaudeReporter("claude")
    result = {"type": "result", "num_turns": 3, "total_cost_usd": 1}
    usage = fed(reporter, result, result)[-2]
    assert usage.turns == 6


def test_a_claude_result_with_no_cost_is_closed_with_cost_none():
    reporter = ClaudeReporter("claude")
    assert reporter.feed({"type": "result"})[-1] == Closed(None, "reported", None)


@pytest.mark.parametrize(
    "cost",
    [-1, "1.5", True, None, float("nan"), float("inf"), 10**400],
    ids=["negative", "string", "bool", "none", "nan", "inf", "huge int"],
)
def test_a_bad_reported_cost_is_none(cost):
    reporter = ClaudeReporter("claude")
    closed = reporter.feed({"type": "result", "total_cost_usd": cost})[-1]
    assert closed == Closed(None, "reported", None)


def test_a_failed_tool_result_gives_only_a_tick():
    reporter = ClaudeReporter("claude")
    event = {
        "type": "user",
        "timestamp": STAMP,
        "message": {
            "role": "user",
            "content": [{"type": "tool_result", "content": "Exit 1", "is_error": True}],
        },
    }
    assert reporter.feed(event) == [Tick(STAMP)]


def test_a_timestamped_line_with_nothing_else_is_a_tick():
    reporter = ClaudeReporter("claude")
    assert reporter.feed({"type": "command_lifecycle", "timestamp": STAMP}) == [
        Tick(STAMP)
    ]


def test_a_line_with_no_timestamp_and_nothing_else_gives_nothing():
    assert ClaudeReporter("claude").feed({"type": "command_lifecycle"}) == []


def test_a_session_line_gives_nothing():
    session = {"type": "loop.session", "engine": "claude", "timestamp": STAMP}
    assert ClaudeReporter("claude").feed(session) == []


def test_flush_holds_nothing():
    assert ClaudeReporter("claude").flush() == []


# --- the golden logs --------------------------------------------------------

LABEL_COLUMN = 8 + 2 + 9 + 1
NOT_TOOLS = {"says", "thinking", "rate limit", "\u2500\u2500 session \u2500\u2500"}
# A copy of the two fw models' entries in prices.json when the golden
# summary was written.
FAKE_PRICES = {
    "accounts/fireworks/models/glm-5p3": {
        "provider": "fireworks",
        "input": 1.4,
        "cached_input": 0.26,
        "output": 4.4,
        "checked": "2026-11-09",
    },
    "deepseek-flash-latest": {
        "provider": "fireworks",
        "input": 0.3,
        "cached_input": 0.006,
        "output": 1.2,
        "checked": "2026-11-05",
    },
}


def fake_estimate(provider, model, **counts):
    return pricing.estimate(FAKE_PRICES, provider, model, **counts)


def golden(engine: str, estimate=None) -> list:
    """The events of a golden log, every line after its session line."""
    lines = (FIXTURES / f"{engine}.jsonl").read_text().splitlines()
    reporter = ClaudeReporter(engine, estimate=estimate)
    return fed(reporter, *(json.loads(line) for line in lines[1:]))


def replayed_tools(engine: str) -> list:
    """(label, detail) of every tool line in a golden replay, in order."""
    tools = []
    for line in (FIXTURES / f"{engine}.replay.txt").read_text().splitlines():
        if not line[:2].isdigit():
            continue
        label = line[LABEL_COLUMN : LABEL_COLUMN + 16].strip()
        if label not in NOT_TOOLS:
            tools.append((label, line[LABEL_COLUMN + 17 :]))
    return tools


@pytest.mark.parametrize("engine, estimate", [("claude", None), ("fw", fake_estimate)])
def test_a_golden_log_gives_the_summarys_totals_and_the_replays_tools(engine, estimate):
    summary = json.loads((FIXTURES / f"{engine}.summary.json").read_text())
    events = golden(engine, estimate)

    usage = of(Usage, events)[-1]
    [closed] = of(Closed, events)
    assert events[-2:] == [usage, closed]
    for field in ("turns", "output", "thinking", "context", "cached"):
        assert getattr(usage, field) == summary[field], field
    assert closed.cost == pytest.approx(summary["cost"])
    assert closed.prices_of == summary["prices_of"]
    assert closed.cost_kind == ("estimated" if estimate else "reported")
    calls = [(call.label, call.detail) for call in of(ToolCall, events)]
    assert len(calls) == summary["tools"]
    assert calls == replayed_tools(engine)


def test_an_fw_log_with_an_unpriced_model_costs_unknown():
    [closed] = of(Closed, golden("fw", lambda *a, **k: None))
    assert closed == Closed(None, "unknown", None, closed.stamp)


def test_an_fw_log_with_no_estimate_costs_unknown():
    [closed] = of(Closed, golden("fw"))
    assert (closed.cost, closed.cost_kind) == (None, "unknown")


# --- bad input --------------------------------------------------------------

VALUES = (None, -3, 7, True, "x", [1, "a"], {"k": 1})


def golden_events() -> list[dict]:
    return [
        json.loads(line)
        for engine in ("claude", "fw")
        for line in (FIXTURES / f"{engine}.jsonl").read_text().splitlines()
    ]


def golden_keys() -> list[str]:
    """Every key the golden logs use at the top level and inside message,
    usage and modelUsage."""
    keys = set()
    for event in golden_events():
        keys |= set(event)
        message = event.get("message") or {}
        keys |= set(message) | set(message.get("usage") or {})
        keys |= set(event.get("usage") or {})
        for tokens in (event.get("modelUsage") or {}).values():
            keys |= set(tokens)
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
        if isinstance(event, Closed):
            assert event.cost is None or event.cost >= 0


def random_event(rng: random.Random, keys: list[str], depth: int = 0) -> dict:
    event = {}
    for key in rng.sample(keys, rng.randint(1, 8)):
        value = rng.choice(VALUES)
        if isinstance(value, dict) and depth < 2:
            value = random_event(rng, keys, depth + 1)
        event[key] = value
    if rng.random() < 0.5:
        event["type"] = rng.choice(
            ["system", "assistant", "user", "result", "rate_limit_event"]
        )
    if rng.random() < 0.3:
        event["subtype"] = rng.choice(["init", "thinking_tokens"])
    return event


@pytest.mark.parametrize("engine", ["claude", "fw"])
def test_random_events_never_raise_and_stay_sound(engine):
    rng = random.Random(0)
    keys = golden_keys()
    reporter = ClaudeReporter(engine, estimate=fake_estimate)
    for _ in range(500):
        assert_sound(reporter.feed(random_event(rng, keys)))
    assert_sound(reporter.flush())


def without(mapping: dict, key: str) -> dict:
    return {k: v for k, v in mapping.items() if k != key}


@pytest.mark.parametrize("engine", ["claude", "fw"])
def test_golden_lines_with_one_key_removed_never_raise(engine):
    reporter = ClaudeReporter(engine, estimate=fake_estimate)
    for event in golden_events():
        for key in event:
            assert_sound(reporter.feed(without(event, key)))
        message = event.get("message")
        for key in message or {}:
            assert_sound(reporter.feed({**event, "message": without(message, key)}))


@pytest.mark.parametrize(
    "event",
    [
        {"type": "assistant", "message": [1]},
        {"type": "assistant", "message": {"content": "text"}},
        {"type": "assistant", "message": {"content": [1, None, "x"]}},
        {
            "type": "assistant",
            "message": {"content": [{"type": "tool_use", "input": 3}]},
        },
        {
            "type": "assistant",
            "message": {
                "content": [
                    {
                        "type": "tool_use",
                        "name": 4,
                        "input": {"file_path": 1, "command": [], "skill": {}},
                    }
                ]
            },
        },
        {"type": "assistant", "message": {"usage": {"output_tokens": -5}}},
        {"type": "assistant", "message": {"usage": {"output_tokens": True}}},
        {"type": "rate_limit_event", "rate_limit_info": {"unifiedWindows": [1]}},
        {
            "type": "rate_limit_event",
            "rate_limit_info": {"unifiedWindows": {"a": 1, "b": {"utilization": "x"}}},
        },
        {"type": "result", "modelUsage": [1], "num_turns": -2},
        {"type": "result", "modelUsage": {"m": {"outputTokens": -9}}},
        {"type": "system", "subtype": "init", "cwd": 5, "model": None},
        {"type": "system", "subtype": "thinking_tokens", "estimated_tokens_delta": -1},
        {"timestamp": 12},
    ],
)
def test_a_wrong_shape_counts_as_absent(event):
    for engine in ("claude", "fw"):
        assert_sound(ClaudeReporter(engine, estimate=fake_estimate).feed(event))


def test_a_negative_estimate_is_no_cost():
    reporter = ClaudeReporter("fw", estimate=lambda *a, **k: (-1.0, "2026-01-01"))
    closed = reporter.feed({"type": "result", "modelUsage": {"m": {}}})[-1]
    assert (closed.cost, closed.cost_kind) == (None, "unknown")


@pytest.mark.parametrize("utilization", [10**400, 1e308], ids=["huge int", "1e308"])
def test_an_overflowing_utilization_counts_as_absent(utilization):
    reporter = ClaudeReporter("claude")
    event = {
        "type": "rate_limit_event",
        "rate_limit_info": {
            "status": "allowed",
            "unifiedWindows": {"five_hour": {"utilization": utilization}},
        },
    }
    assert reporter.feed(event) == [Notice("rate limit", "allowed — five_hour 0%")]


def test_an_overflowing_token_count_costs_unknown():
    reporter = ClaudeReporter("fw", estimate=fake_estimate)
    model = "deepseek-flash-latest"
    result = {"type": "result", "modelUsage": {model: {"outputTokens": 10**400}}}
    events = reporter.feed(result)
    assert_sound(events)
    assert (events[-1].cost, events[-1].cost_kind) == (None, "unknown")


def test_the_claude_reporter_imports_neither_watch_nor_rich():
    source = (LOOP / "watcher" / "reporters" / "claude.py").read_text()
    imported = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            imported |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert not imported & {"watch", "rich"}


# --- the fw engine (lpe-6v6.1) -------------------------------------------------
# fw runs Claude Code against a Fireworks model, so its log is a Claude log
# after the session line. Claude Code has no price for a Fireworks model, so
# its dollar figure is wrong, and the watcher must not report or total it. The
# watcher prices it from prices.json instead (lpe-6v6.2).


def test_an_fw_log_replays_as_a_claude_log(w, renderer, tmp_path, capsys):
    log = fw_log(tmp_path / "20261105-101500.jsonl", result_line(cost=3.10))

    core.replay(log, w, renderer)

    out = capsys.readouterr().out
    assert " Ralph · agents-ype" in out
    assert f" · cc@fw/{FW_MODEL}" in out
    assert "bd ready --assignee=Ralph" in out, "the Claude events never printed"
    assert w.session.engine == "fw"
    assert w.session.turns == 3


def test_an_fw_session_note_says_cost_unknown_and_keeps_the_tokens(tmp_path, capsys):
    log = fw_log(tmp_path / "20261105-101500.jsonl", result_line(cost=3.10))

    summary = summary_of(log, capsys=capsys)

    assert summary["bead"] == "agents-ype"
    assert summary["cost"] is None
    assert summary["note"] == (
        f"Session cost: Ralph, cc@fw/{FW_MODEL}, cost unknown (fw),"
        " model not in prices.json, 12m00s wall,"
        " 3 turns, 58.9k out, 0.0k think, 0k ctx"
    )


def test_the_fw_footer_shows_no_dollar_figure(w, tmp_path):
    feed_log(w, fw_log(tmp_path / "20261105-101500.jsonl", result_line(cost=3.10)))

    totals = w.session.totals()
    assert "cost unknown (fw)" in totals
    assert "session $" not in totals, "an fw session was given a dollar figure"


def test_the_totals_count_fw_sessions_apart_from_the_dollar_total(
    w, renderer, tmp_path
):
    claude = session_log(tmp_path / "20261002-114315.jsonl", result_line(cost=1.20))
    fw = fw_log(tmp_path / "20261105-101500.jsonl", result_line(cost=3.10))

    with pytest.raises(Stop):
        core.follow(paths(claude, fw), w, renderer)

    totals = w.session.totals()
    assert "watcher $1.20 est. over 1 sessions" in totals
    assert "1 fw sessions (cost unknown)" in totals


def test_an_fw_note_estimates_from_the_token_counts(tmp_path, capsys, fw_prices):
    # 1M input at $1 + 4M cache reads at $0.10 + 0.5M output at $2 = $2.40.
    # Counting the cache reads as input too would give $6.40.
    result = fw_result(
        **{FW_MODEL: usage(inputs=1_000_000, cached=4_000_000, output=500_000)}
    )
    log = fw_log(tmp_path / "20261105-101500.jsonl", result)

    summary = summary_of(log, capsys=capsys)

    assert summary["cost"] == pytest.approx(2.40)
    assert summary["note"] == (
        f"Session cost: Ralph, cc@fw/{FW_MODEL}, $2.40 est."
        " (Fireworks prices of 2026-11-05), 12m00s wall,"
        " 3 turns, 500.0k out, 0.0k think, 0k ctx"
    )


def test_a_subagent_model_adds_to_the_session_estimate(w, tmp_path, fw_prices):
    result = fw_result(
        **{
            FW_MODEL: usage(inputs=1_000_000),
            "priced-with-writes": usage(output=1_000_000),
        }
    )
    feed_log(w, fw_log(tmp_path / "20261105-101500.jsonl", result))

    assert w.session.cost == pytest.approx(3.00)
    # Two price dates: the note gives the older one.
    assert w.session.prices_of == "2026-11-01"


def test_a_model_missing_from_the_table_leaves_the_cost_unknown(
    tmp_path, capsys, fw_prices
):
    result = fw_result(**{"kimi-fast-latest": usage(inputs=1_000_000)})
    log = fw_log(tmp_path / "20261105-101500.jsonl", result)

    summary = summary_of(log, capsys=capsys)

    assert summary["cost"] is None
    assert summary["note"].startswith(
        f"Session cost: Ralph, cc@fw/{FW_MODEL}, cost unknown (fw),"
        " model not in prices.json, 12m00s wall,"
    )


def test_one_unpriced_model_leaves_the_whole_session_unknown(w, tmp_path, fw_prices):
    result = fw_result(
        **{FW_MODEL: usage(inputs=1_000_000), "kimi-fast-latest": usage(inputs=1)}
    )
    feed_log(w, fw_log(tmp_path / "20261105-101500.jsonl", result))

    assert w.session.cost is None
    assert "cost unknown (fw)" in w.session.totals()


def test_the_watcher_total_includes_a_priced_fw_session(
    w, renderer, tmp_path, fw_prices
):
    claude = session_log(tmp_path / "20261002-114315.jsonl", result_line(cost=1.20))
    fw = fw_log(
        tmp_path / "20261105-101500.jsonl",
        fw_result(**{FW_MODEL: usage(output=1_000_000)}),
    )

    with pytest.raises(Stop):
        core.follow(paths(claude, fw), w, renderer)

    totals = w.session.totals()
    assert "session $2.00 est." in totals
    assert "watcher $3.20 est. over 2 sessions" in totals
    assert "fw sessions" not in totals, "a priced fw session was counted apart"
