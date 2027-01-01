"""CodexReporter: raw `codex exec --json` events in, shared watcher events out
(lpe-4fx.4).

These tests feed the reporter raw events directly and check the shared events
it returns, then feed the golden codex log through a Watcher to check that the
printing path and the summary path fold it the same way.
"""

import ast
import json
import random
import re
from datetime import datetime
from pathlib import Path

import pytest
from _watch_helpers import (
    CODEX_MODEL,
    CODEX_SAYS,
    CODEX_STARTED,
    Stop,
    codex_command,
    codex_log,
    codex_usage,
    feed_log,
    local,
    paths,
    replay_codex,
    replayed,
    result_line,
    session_log,
    summarized,
    summary_of,
)
from watch import main
from watcher import core
from watcher.classify import SKILL_STYLE, classify_command
from watcher.core import Session, fold
from watcher.events import Closed, Event, Marker, Notice, Text, ToolCall, Usage
from watcher.render import phase_line
from watcher.reporters import REPORTERS, Reporter, reporter_for
from watcher.reporters.codex import CodexReporter

LOOP = Path(__file__).resolve().parents[1]
FIXTURES = LOOP / "tests" / "fixtures" / "watch"

pytestmark = pytest.mark.usefixtures("watch_env")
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
    "prices_of",
    "first",
    "last",
    "result_at",
    "closed",
)


def values(session: Session) -> dict:
    return {field: getattr(session, field) for field in FIELDS}


def test_a_marker_with_a_stamp_does_not_move_last():
    folded = Session("fold.jsonl")
    fold(folded, Marker(STARTED))
    assert folded.last is None


def test_the_summary_and_the_replay_fold_the_same_codex_values(capsys):
    log = FIXTURES / "codex.jsonl"

    from_summary = values(summarized(log))

    from_replay = values(replayed(log))
    capsys.readouterr()

    assert from_replay == from_summary
    assert from_summary["closed"] is True
    assert from_summary["last"] is None
    assert from_summary["result_at"] is None
    assert from_summary["first"] == datetime.fromisoformat(STARTED)


def test_a_live_codex_session_moves_last_on_the_clock(w):
    for event in golden_events():
        w.feed(json.dumps(event))
    assert w.session.last is not None
    assert w.session.finished == w.session.last
    assert w.session.elapsed() != "?"


# --- Codex logs through the Watcher and watch.main (agents-b86) ---------------
# Alice can review on Codex instead of Claude, so one watcher reads two event
# vocabularies. Codex's JSON names no model and carries no timestamps at all,
# so run.sh writes both into a `loop.session` line at the top of every log.


def test_the_session_line_gives_the_header_its_model_and_start(
    w, renderer, tmp_path, capsys
):
    """The two values a Codex stream never reports, read back off the header —
    including for a watcher that attached after the line scrolled past."""
    feed_log(w, codex_log(tmp_path / "20261005-143012.jsonl", model=CODEX_MODEL))

    renderer.header(w.session)

    out = capsys.readouterr().out
    assert " Ralph · agents-ype" in out
    assert f"started {local(CODEX_STARTED)}" in out
    assert f" · codex/{CODEX_MODEL}" in out


def test_a_codex_session_with_no_model_says_so(w, renderer, tmp_path, capsys):
    """run.sh passes no -m unless LOOP_MODEL is set, so the model really is
    unknown here — and `model ?` would read as a watcher that lost it."""
    feed_log(w, codex_log(tmp_path / "20261005-143012.jsonl"))

    renderer.header(w.session)

    assert " · codex/codex default" in capsys.readouterr().out


def test_a_codex_log_renders_its_bead_commands_and_messages(
    w, renderer, tmp_path, capsys
):
    """The header's bead comes from the same `Review round <n> started` note on
    either engine: Codex reports it as a command, so it goes through bead_in."""
    replay_codex(w, renderer, tmp_path)

    out = capsys.readouterr().out
    assert " Ralph · agents-ype" in out
    assert "Review round 1 started" in out, "the command line never printed"
    assert CODEX_SAYS in out, "Alice's own narration never printed"


def test_the_codex_footer_shows_tokens_and_no_cost(w, tmp_path):
    """A ChatGPT plan bills no per-session figure, so the footer says so rather
    than promising one that never arrives."""
    feed_log(
        w,
        codex_log(
            tmp_path / "20261005-143012.jsonl",
            codex_usage(output=58914, reasoning=4096),
        ),
    )

    totals = w.session.totals()
    assert "58.9k out" in totals
    assert "4.1k think" in totals
    assert "33k ctx (25k cached)" in totals
    assert "no cost (ChatGPT plan)" in totals
    assert "session $" not in totals, "a Codex session was given a dollar figure"


def test_turn_completed_marks_a_codex_session_finished(w, tmp_path):
    feed_log(w, codex_log(tmp_path / "20261005-143012.jsonl", codex_usage()))

    line = phase_line(w.session)
    assert line.startswith("finished ")
    assert line.endswith("ago · waiting for the next session")


def test_a_codex_session_that_works_on_past_a_turn_is_finished(w, tmp_path):
    """The same rule the Claude result event follows: any closing event closes
    the log, whatever follows it."""
    feed_log(
        w,
        codex_log(
            tmp_path / "20261005-143012.jsonl",
            codex_usage(),
            codex_command("uv run pytest -q"),
        ),
    )

    assert phase_line(w.session).startswith("finished ")


def test_the_totals_count_codex_sessions_apart_from_the_dollar_total(
    w, renderer, tmp_path
):
    """COSTS holds dollar figures only: a 0 for a Codex session would dilute
    `over N sessions`, which is what the dollar total is averaged over."""
    claude = session_log(tmp_path / "20261002-114315.jsonl", result_line(cost=1.20))
    codex = codex_log(tmp_path / "20261005-143012.jsonl", codex_usage())

    with pytest.raises(Stop):
        core.follow(paths(claude, codex), w, renderer)

    totals = w.session.totals()
    assert "watcher $1.20 est. over 1 sessions" in totals
    assert "1 Codex sessions (no cost)" in totals


def test_a_failing_codex_command_is_called_out(tmp_path, capsys):
    """`item.started` prints every command; only a non-zero exit prints twice."""
    log = codex_log(
        tmp_path / "20261005-143012.jsonl",
        codex_command("uv run pytest -q", kind="item.completed", exit_code=1),
        codex_usage(),
    )

    assert main(["--file", str(log), "--replay"]) == 0

    out = capsys.readouterr().out
    assert "FAILED" in out
    assert "exit 1" in out


def test_an_unrecorded_codex_event_is_ignored(w, tmp_path):
    """The design lists the event shapes it recorded; anything else is a guess,
    and a later codex-cli will add shapes this watcher has never seen."""
    feed_log(
        w,
        codex_log(
            tmp_path / "20261005-143012.jsonl",
            json.dumps(
                {"type": "item.completed", "item": {"type": "reasoning", "text": "x"}}
            ),
            json.dumps({"type": "nonsense.event"}),
            codex_usage(),
        ),
    )

    assert w.session.bead == "agents-ype"
    assert w.session.engine == "codex"


def test_replaying_a_codex_log_invents_no_clock_times(w, renderer, tmp_path, capsys):
    """Codex events carry no clock, so the live view stamps them as they
    arrive. A replay's arrival time is the replay's, not the session's, and a
    plausible wrong time is worse than none."""
    replay_codex(w, renderer, tmp_path)

    body = [
        line
        for line in capsys.readouterr().out.splitlines()
        if "note " in line or "says " in line
    ]
    assert body, "the replay printed no body lines at all"
    for line in body:
        assert not re.match(r"\s*\d\d:\d\d", line), f"invented a clock time: {line!r}"


def test_a_live_codex_session_reports_how_long_it_has_been_running(w, tmp_path):
    """No Codex event carries a clock, so nothing advances the session's last
    seen moment and the footer's elapsed time would read `?` for the whole
    run. The live view already stamps Codex body lines as they arrive, and the
    footer reads the same clock."""
    feed_log(w, codex_log(tmp_path / "20261005-143012.jsonl"))

    assert w.session.last is not None
    assert not w.session.totals().startswith("?")


def test_replaying_a_codex_log_claims_no_elapsed_time(w, renderer, tmp_path):
    """The other half of the same rule: a replay's clock is its own, not the
    session's, so it reports the duration it does not know as `?`."""
    replay_codex(w, renderer, tmp_path)

    assert w.session.totals().startswith("? · ")


def test_replaying_a_codex_log_prints_no_finish_time(w, renderer, tmp_path, capsys):
    """The same rule again, in the footer. `turn.completed` carries no clock,
    so a replay that fell back to its own printed a finish an hour before the
    start the session line gave, next to an elapsed time of `?`."""
    replay_codex(w, renderer, tmp_path)

    assert w.session.finished is None
    assert "finished " not in capsys.readouterr().out


def test_a_codex_session_reports_tokens_and_no_cost(tmp_path, capsys):
    log = codex_log(
        tmp_path / "20261005-143012.jsonl",
        codex_usage(output=4200, reasoning=1300),
        model=CODEX_MODEL,
    )

    summary = summary_of(log, agent="Alice", capsys=capsys)

    assert summary["bead"] == "agents-ype"
    assert summary["cost"] is None
    assert summary["note"] == (
        f"Session cost: Alice, codex/{CODEX_MODEL}, no cost reported (ChatGPT plan),"
        " 1 turns, 4.2k out, 1.3k think, 33k ctx (25k cached)"
    )
