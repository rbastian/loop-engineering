"""FreehandReporter: raw `freehand -p --json` events in, shared watcher events
out (lpe-4fx.6).

These tests feed the reporter raw events directly and check the shared events
it returns, then feed the golden freehand log through a Watcher to check that
the printing path and the summary path fold it the same way. The last tests
check that the old dispatch and cost tables are gone from watch.py, what the
watcher does with an engine that has no reporter, and how freehand logs read
through the Watcher and watch.main.
"""

import ast
import json
import random
import re
from pathlib import Path

import pytest
from _watch_helpers import (
    FH_MODEL,
    feed_log,
    fh,
    fh_log,
    fh_result,
    replayed,
    session_line,
    summarized,
    summary_of,
)
from watch import main
from watcher import core
from watcher.classify import classify_command
from watcher.core import Session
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

pytestmark = pytest.mark.usefixtures("watch_env")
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


# --- the fold, and the Watcher on top of it -------------------------------------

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


def values(session: Session) -> dict:
    return {field: getattr(session, field) for field in FIELDS}


def test_the_summary_and_the_replay_fold_the_same_freehand_values(capsys):
    log = FIXTURES / "freehand.jsonl"

    from_summary = values(summarized(log))

    from_replay = values(replayed(log))
    capsys.readouterr()

    assert from_replay == from_summary
    assert from_summary["closed"] is True
    assert from_summary["bead"] == "lpe-abc"
    assert from_summary["tools"] == 7
    assert from_summary["cost"] == pytest.approx(1.875)
    assert from_summary["cost_kind"] == "reported"
    assert from_summary["reports_tools"] is True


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


def test_replay_says_once_that_an_engine_has_no_reporter(w, renderer, tmp_path, capsys):
    log = martian_log(tmp_path / "20261226-100000.jsonl")

    core.replay(log, w, renderer)

    out = capsys.readouterr().out
    assert out.count(NO_REPORTER) == 1
    assert w.session.closed is False
    assert w.session.turns == 0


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
    w, renderer, tmp_path, capsys
):
    first = martian_log(tmp_path / "20261226-100000.jsonl")
    second = martian_log(tmp_path / "20261226-110000.jsonl")

    with pytest.raises(Stop):
        core.follow(paths(first, second), w, renderer)

    assert capsys.readouterr().out.count(NO_REPORTER) == 2


def test_follow_from_the_start_says_it_once_too(w, renderer, tmp_path, capsys):
    log = martian_log(tmp_path / "20261226-100000.jsonl")

    with pytest.raises(Stop):
        core.follow(paths(log), w, renderer, from_start=True)

    assert capsys.readouterr().out.count(NO_REPORTER) == 1


def test_summary_prints_nothing_for_an_engine_with_no_reporter(tmp_path, capsys):
    log = martian_log(tmp_path / "20261226-100000.jsonl")

    assert main(["--summary", str(log), "--prefix", "lpe"]) == 0

    out = capsys.readouterr().out
    summary = json.loads(out)
    assert NO_REPORTER not in out
    assert summary["closed"] is False
    assert summary["note"] is None


# --- freehand logs through the Watcher and watch.main (lpe-v10.2) ---------------
# A freehand log is run.sh's session line, then the stdout of `freehand -p
# --json`: one JSON object per line, each with a "type" and no clock. The
# result event comes last, and its usage holds the session's totals and
# Freehand's own cost_usd, which is 0 when Freehand does not know the price.


def test_a_freehand_log_shows_its_tool_line_and_its_joined_text(tmp_path, capsys):
    log = fh_log(tmp_path / "20261208-100000.jsonl", fh_result())

    assert main(["--file", str(log), "--replay"]) == 0
    out = capsys.readouterr().out
    assert "PHASE 1   claim + branch   bd update agents-ype --claim" in out
    lines = out.splitlines()
    says = [
        i for i, line in enumerate(lines) if "The gate passes on the branch." in line
    ]
    assert len(says) == 1, "the text deltas were not joined into one line"
    assert "says" in lines[says[0]]
    assert f"fh/{FH_MODEL}" in out


def test_freehand_text_is_printed_before_the_next_model_call(
    w, renderer, tmp_path, capsys
):
    log = fh_log(tmp_path / "20261208-100000.jsonl")
    w.session.name = log.name
    events = log.read_text().splitlines()

    for line in events[:-1]:
        w.feed(line, renderer=renderer)
    renderer.flush_pending()
    assert "The gate passes" not in capsys.readouterr().out

    w.feed(events[-1], renderer=renderer)
    renderer.flush_pending()
    assert "The gate passes on the branch." in capsys.readouterr().out


def test_a_freehand_session_note_uses_its_cost_and_usage(tmp_path, capsys):
    log = fh_log(tmp_path / "20261208-100000.jsonl", fh_result())

    summary = summary_of(log, capsys=capsys)

    assert summary["bead"] == "agents-ype"
    assert summary["engine"] == "freehand"
    assert summary["cost"] == pytest.approx(1.234)
    assert summary["turns"] == 7
    assert summary["tools"] == 12
    assert summary["output"] == 3_400
    assert summary["cached"] == 80_000
    assert summary["inputs"] == 120_000
    assert summary["closed"] is True
    assert summary["note"] == (
        f"Session cost: Ralph, fh/{FH_MODEL}, $1.23 est., 7 turns, 12 tools,"
        " 3.4k out, 0.0k think, 120k in (80k cached), ? ctx"
    )


@pytest.mark.parametrize("cost", [0, None, "1.5"])
def test_a_freehand_session_without_a_known_price_says_cost_unknown(
    tmp_path, capsys, cost
):
    log = fh_log(tmp_path / "20261208-100000.jsonl", fh_result(cost=cost))

    summary = summary_of(log, capsys=capsys)

    assert summary["cost"] is None
    assert "fh/claude-opus-5-5, cost unknown (freehand), 7 turns" in summary["note"]


def test_a_freehand_session_with_no_output_and_no_cost_costs_nothing(tmp_path, capsys):
    log = fh_log(tmp_path / "20261208-100000.jsonl", fh_result(cost=0, output=0))

    assert summary_of(log, capsys=capsys)["cost"] == 0


def test_unknown_freehand_events_and_fields_are_ignored(tmp_path, capsys):
    log = fh_log(
        tmp_path / "20261208-100000.jsonl",
        fh("telemetry", payload={"x": 1}),
        fh("model_call", turn=3, extra_field=True),
        fh_result(new_counter=9),
    )

    summary = summary_of(log, capsys=capsys)

    assert summary["cost"] == pytest.approx(1.234)
    assert summary["note"].startswith(f"Session cost: Ralph, fh/{FH_MODEL}, $1.23 est.")


def test_the_footer_total_adds_only_a_known_freehand_cost(w, tmp_path):
    feed_log(w, fh_log(tmp_path / "20261208-100000.jsonl", fh_result(cost=2.5)))
    assert "session $2.50 est." in w.session.totals()

    w.session = w.new_session()
    feed_log(w, fh_log(tmp_path / "20261208-110000.jsonl", fh_result(cost=0)))

    totals = w.session.totals()
    assert "cost unknown (freehand)" in totals
    assert "watcher $2.50 est. over 1 sessions" in totals
    assert "1 freehand sessions (cost unknown)" in totals


def test_a_running_freehand_session_promises_its_cost(w, tmp_path):
    feed_log(w, fh_log(tmp_path / "20261208-100000.jsonl"))

    assert "session cost at end" in w.session.totals()


def test_a_failed_freehand_result_still_closes_and_records_its_cost(w, tmp_path):
    feed_log(w, fh_log(tmp_path / "20261208-100000.jsonl", fh_result(status="error")))

    assert w.session.closed is True
    assert w.session.cost == pytest.approx(1.234)


def test_a_freehand_result_reaches_neither_claude_nor_agy_closing(
    tmp_path, capsys, monkeypatch
):
    def refuse(*args):
        raise AssertionError("a freehand result reached another engine's close")

    monkeypatch.setattr(ClaudeReporter, "feed", refuse)
    monkeypatch.setattr(AgyReporter, "feed", refuse)
    log = fh_log(tmp_path / "20261208-100000.jsonl", fh_result())

    assert main(["--file", str(log), "--replay"]) == 0
    capsys.readouterr()
    assert summary_of(log, capsys=capsys)["cost"] == pytest.approx(1.234)


def test_buffered_freehand_text_is_printed_when_the_log_ends(tmp_path, capsys):
    log = tmp_path / "20261208-100000.jsonl"
    log.write_text(
        "\n".join(
            [
                session_line(engine="freehand", model=FH_MODEL),
                fh("model_call", turn=1),
                fh("text", delta="Stopped "),
                fh("text", delta="mid-thought."),
            ]
        )
        + "\n"
    )

    assert main(["--file", str(log), "--replay"]) == 0
    assert "Stopped mid-thought." in capsys.readouterr().out


def test_a_freehand_retry_and_a_commandless_tool_are_shown(tmp_path, capsys):
    log = fh_log(
        tmp_path / "20261208-100000.jsonl",
        fh("retry", reason="rate limited", status=429, wait_s=4.6, attempt=2),
        fh("tool_start", name="bash", args={}),
        fh("reasoning", delta="secret thoughts"),
    )

    assert main(["--file", str(log), "--replay"]) == 0
    out = capsys.readouterr().out
    assert re.search(r"retry\s+rate limited, waiting 5s \(attempt 2\)", out)
    assert re.search(r"\bbash\s*$", out, re.MULTILINE)
    assert "secret thoughts" not in out


def test_a_replayed_freehand_log_invents_no_clock_times(tmp_path, capsys):
    log = fh_log(tmp_path / "20261208-100000.jsonl", fh_result())

    assert main(["--file", str(log), "--replay"]) == 0
    out = capsys.readouterr().out
    body = [line for line in out.splitlines() if "claim + branch" in line]
    assert body and body[0].startswith(" " * 8)
