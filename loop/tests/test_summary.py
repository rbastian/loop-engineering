"""watcher/summary.py: the cost note path without display code (lpe-4fx.7).

run.sh calls `watch.py --summary` after every session to write the Session
cost: note. That path lives in watcher/summary.py, which imports neither rich,
watch.py nor any display code.
"""

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest
from _watch_helpers import (
    COMMAND_LIFECYCLE,
    LABELLED_LOGS,
    MODEL,
    RESUMED,
    REVIEW,
    TWO_RESULTS,
    result_line,
    session_log,
    summary_of,
)
from hypothesis import given
from hypothesis import strategies as st
from watcher import summary

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "loop" / "tests" / "fixtures" / "watch"
ENGINES = ("claude", "fw", "codex", "agy", "freehand")
LOGS = [name for engine in ENGINES for name in (engine, f"{engine}-crash")]
# The keys of the summary dict, in the order of the golden .summary.json files.
KEYS = [
    "bead",
    "agent",
    "engine",
    "model",
    "label",
    "cost",
    "prices_of",
    "elapsed",
    "turns",
    "tools",
    "output",
    "thinking",
    "context",
    "cached",
    "inputs",
    "closed",
    "note",
]


def golden_env(tmp_path: Path) -> dict:
    """The environment of test_watch_golden.py."""
    log_dir = tmp_path / "logs"
    log_dir.mkdir(exist_ok=True)
    return {
        **os.environ,
        "TZ": "UTC",
        "NO_COLOR": "1",
        "COLUMNS": "120",
        "LOOP_LOG_DIR": str(log_dir),
        "PATH": f"{FIXTURES / 'bin'}{os.pathsep}{os.environ['PATH']}",
    }


def no_rich_env(tmp_path: Path) -> dict:
    """The golden environment with a rich package that cannot be imported."""
    stub = tmp_path / "stub" / "rich"
    stub.mkdir(parents=True)
    (stub / "__init__.py").write_text(
        'raise ImportError("the stub rich package was imported")\n', encoding="utf-8"
    )
    env = golden_env(tmp_path)
    env["PYTHONPATH"] = os.pathsep.join(
        filter(None, [str(stub.parent), os.environ.get("PYTHONPATH")])
    )
    return env


def uv_run(env: dict, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["uv", "run", "--quiet", *args],
        cwd=ROOT,
        env=env,
        capture_output=True,
        check=False,
    )


# Criterion 2.
def test_the_stub_rich_package_cannot_be_imported(tmp_path):
    check = ("python", "-c", "import rich")
    assert uv_run(golden_env(tmp_path), *check).returncode == 0

    result = uv_run(no_rich_env(tmp_path), *check)

    assert result.returncode != 0
    assert b"ImportError: the stub rich package was imported" in result.stderr


@pytest.mark.parametrize("name", LOGS)
def test_the_summary_runs_without_rich(tmp_path, name):
    result = uv_run(
        no_rich_env(tmp_path),
        "loop/watch.py",
        "--summary",
        f"loop/tests/fixtures/watch/{name}.jsonl",
        "--agent",
        "Ralph",
        "--prefix",
        "lpe",
    )

    assert result.returncode == 0, result.stderr.decode()
    assert result.stdout == (FIXTURES / f"{name}.summary.json").read_bytes()


# Criterion 3.
ISOLATED = """
import json, sys
from watcher import summary

result = summary.summarize(sys.argv[1], "Ralph", prefix="lpe")
note = summary.cost_note(result) if result["closed"] else None
loaded = sorted(
    name
    for name in ("rich", "watch", "watcher.render")
    if name in sys.modules or any(m.startswith(name + ".") for m in sys.modules)
)
print(json.dumps({"summary": result, "note": note, "loaded": loaded}))
"""


@pytest.mark.parametrize("name", LOGS)
def test_the_summary_module_imports_no_display_code(tmp_path, name):
    env = golden_env(tmp_path)
    env["PYTHONPATH"] = str(ROOT / "loop")
    result = subprocess.run(
        [sys.executable, "-c", ISOLATED, str(FIXTURES / f"{name}.jsonl")],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        check=False,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    out = json.loads(result.stdout)
    assert out["loaded"] == []
    expected = json.loads((FIXTURES / f"{name}.summary.json").read_text())
    assert out["summary"] == expected
    if expected["closed"]:
        assert out["note"].startswith("Session cost: Ralph, ")


def test_an_unknown_engine_is_not_closed(tmp_path, capsys):
    log = tmp_path / "log.jsonl"
    log.write_text(
        json.dumps({"type": "loop.session", "engine": "nope", "model": "m"})
        + "\n"
        + json.dumps({"type": "result", "total_cost_usd": 1.0})
        + "\n",
        encoding="utf-8",
    )

    result = summary.summarize(log, "Ralph")

    assert result["closed"] is False
    assert result["note"] is None
    assert capsys.readouterr() == ("", "")


def claude_log(tmp_path: Path, **session_fields) -> Path:
    """The golden Claude log with its session line's fields set."""
    lines = (FIXTURES / "claude.jsonl").read_text(encoding="utf-8").splitlines()
    session = json.loads(lines[0]) | session_fields
    log = tmp_path / "log.jsonl"
    log.write_text(
        "\n".join([json.dumps(session), *lines[1:]]) + "\n", encoding="utf-8"
    )
    return log


def test_session_line_fields_that_are_not_strings_read_as_missing(tmp_path):
    log = claude_log(tmp_path, engine=["x"], model={"m": 1}, started=7)

    result = summary.summarize(log, "Ralph")

    assert result["engine"] == "claude"
    assert result["closed"] is True
    assert result["note"].startswith("Session cost: Ralph, cc/claude-opus-5-5, ")


def test_a_naive_start_beside_aware_events_has_no_elapsed_time(tmp_path):
    log = claude_log(tmp_path, started="2026-12-01T10:00:00")

    result = summary.summarize(log, "Ralph")

    assert result["elapsed"] == "?"
    assert result["closed"] is True


# Criterion 4.
# Real events of every engine, from the golden logs.
GOLDEN_LINES = [
    line
    for name in LOGS
    for line in (FIXTURES / f"{name}.jsonl").read_text(encoding="utf-8").splitlines()
    if line.strip()
]
JSON = st.recursive(
    st.none() | st.booleans() | st.integers() | st.floats() | st.text(),
    lambda inner: (
        st.lists(inner, max_size=3)
        | st.dictionaries(st.text(max_size=8), inner, max_size=3)
    ),
    max_leaves=8,
)


@st.composite
def changed_event(draw) -> bytes:
    """A golden event with one key set to any JSON value, or removed."""
    event = json.loads(draw(st.sampled_from(GOLDEN_LINES)))
    key = draw(st.sampled_from([*event, "type", "engine", "model", "started"]))
    if draw(st.booleans()):
        event.pop(key, None)
    else:
        event[key] = draw(JSON)
    return json.dumps(event).encode()


SESSION_LINE = st.builds(
    lambda engine, model, started: json.dumps(
        {"type": "loop.session", "engine": engine, "model": model, "started": started}
    ).encode(),
    st.sampled_from(ENGINES) | JSON,
    JSON,
    st.sampled_from(["2026-12-01T10:00:00+00:00", "2026-12-01T10:00:00"]) | JSON,
)
LINE = st.one_of(
    st.sampled_from(GOLDEN_LINES).map(str.encode),
    changed_event(),
    SESSION_LINE,
    JSON.map(lambda value: json.dumps(value).encode()),
    st.binary(max_size=40).map(lambda raw: raw.replace(b"\n", b"")),
    st.just(b""),
)


@given(st.lists(LINE, max_size=12), st.text(), st.booleans())
def test_any_log_gives_the_seventeen_keys_and_a_note_only_when_closed(
    lines, agent, trailing
):
    with tempfile.TemporaryDirectory() as folder:
        log = Path(folder) / "log.jsonl"
        log.write_bytes(b"\n".join(lines) + (b"\n" if trailing else b""))

        result = summary.summarize(log, agent, prefix="lpe")

    json.dumps(result)
    assert list(result) == KEYS
    assert result["agent"] == agent
    if result["closed"] is True:
        assert isinstance(result["note"], str)
        assert result["note"].startswith("Session cost: ")
    else:
        assert result["closed"] is False
        assert result["note"] is None


# --- the cost note run.sh writes ----------------------------------------------
# An agent cannot record its own cost: the figure arrives in the closing event,
# after the agent has exited. run.sh reads it back with --summary once the
# session is over and appends the note to the bead (lpe-q5k). These go through
# watch.main, the way run.sh calls it.


def test_a_finished_claude_session_gets_a_cost_note(tmp_path, capsys):
    summary = summary_of(
        session_log(tmp_path / "20261002-114315.jsonl", result_line()), capsys=capsys
    )

    assert summary["bead"] == "agents-ype"
    assert summary["cost"] == 5.38
    assert summary["closed"] is True
    assert summary["note"] == (
        f"Session cost: Ralph, cc/{MODEL}, $5.38 est., 7m00s wall, 3 turns,"
        " 58.9k out, 0.0k think, 0k ctx"
    )


def test_a_reviewer_session_names_its_bead_from_the_review_note(tmp_path, capsys):
    log = session_log(
        tmp_path / "20261002-114315.jsonl", result_line(), bead_command=REVIEW
    )

    summary = summary_of(log, agent="Alice", capsys=capsys)

    assert summary["bead"] == "agents-ype"
    assert summary["note"].startswith("Session cost: Alice, ")


def test_a_session_that_never_closed_gets_no_note(tmp_path, capsys):
    """A crash or a timeout leaves no closing event, and a partial figure on
    the bead would read as the whole session's."""
    summary = summary_of(session_log(tmp_path / "20261002-114315.jsonl"), capsys=capsys)

    assert summary["closed"] is False
    assert summary["note"] is None


def test_a_result_followed_by_a_command_lifecycle_event_gets_a_note(tmp_path, capsys):
    """Claude Code 2.1.322 writes a command_lifecycle event after the final
    result, and the coder's cost note went missing (lpe-cpr)."""
    log = session_log(
        tmp_path / "20261002-114315.jsonl", result_line(), COMMAND_LIFECYCLE
    )

    summary = summary_of(log, capsys=capsys)

    assert summary["closed"] is True
    assert (
        summary["note"]
        == summary_of(
            session_log(tmp_path / "20261002-120000.jsonl", result_line()),
            capsys=capsys,
        )["note"]
    ), "the trailing event changed the note"


def test_bookkeeping_without_a_result_gets_no_note(tmp_path, capsys):
    log = session_log(tmp_path / "20261002-114315.jsonl", COMMAND_LIFECYCLE)

    summary = summary_of(log, capsys=capsys)

    assert summary["closed"] is False
    assert summary["note"] is None


def test_two_results_give_the_last_cost_the_summed_turns_and_the_last_time(
    tmp_path, capsys
):
    log = session_log(tmp_path / "20261002-114315.jsonl", *TWO_RESULTS)

    summary = summary_of(log, capsys=capsys)

    assert summary["closed"] is True
    assert summary["cost"] == 2.75
    assert summary["turns"] == 48
    assert summary["elapsed"] == "12m00s"
    assert "$2.75 est., 12m00s wall, 48 turns" in summary["note"]


def test_the_last_result_sets_the_cost(tmp_path, capsys):
    log = session_log(
        tmp_path / "20261002-114315.jsonl", *RESUMED, result_line(cost=7.10)
    )

    summary = summary_of(log, capsys=capsys)

    assert summary["cost"] == 7.10
    assert "$7.10 est." in summary["note"]


def test_a_session_without_a_bead_still_gets_its_note(tmp_path, capsys):
    """A resumed session can finish without claiming, tagging or reviewing.
    The note is still written; run.sh supplies the bead it knows the agent held."""
    log = session_log(
        tmp_path / "20261002-114315.jsonl", result_line(), bead_command="git status"
    )

    summary = summary_of(log, capsys=capsys)

    assert summary["bead"] is None
    assert summary["note"].startswith("Session cost: Ralph, ")


def test_the_cost_note_is_not_a_status_marker():
    """CODER.md and REVIEWER.md route on the last status marker in a bead's
    notes, and the cost note always lands after the agent's own. None of the
    markers the prompts route on may start the way the note does."""
    loop = ROOT / "loop"
    prompts = (loop / "CODER.md").read_text() + (loop / "REVIEWER.md").read_text()
    markers = set(re.findall(r'bd note <id> "([A-Z][a-z]+(?: [a-z]+)?)', prompts))

    assert markers, "found no markers to compare against"
    assert not any("Session cost:".startswith(marker) for marker in markers)
    assert "Session cost" not in markers


@pytest.mark.parametrize("engine", LABELLED_LOGS)
def test_the_cost_note_shows_the_harness_label(tmp_path, capsys, engine):
    make, label = LABELLED_LOGS[engine]
    log = make(tmp_path / "20261105-101500.jsonl")

    summary = summary_of(log, capsys=capsys)

    assert summary["label"] == label
    assert summary["note"].startswith(f"Session cost: Ralph, {label}, ")
