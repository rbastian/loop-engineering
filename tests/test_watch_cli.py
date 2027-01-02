"""watch.py's command line: main, its flags, and the terminal it leaves.

Every test here goes through watch.main, the one name the tests take from
watch.py (lpe-4fx.9). The rest of the watcher is tested by part: the bead and
the file tools in test_classify.py, the fold in test_core_fold.py, the screen
in test_render.py and test_watch_tui.py.
"""

import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from loop.watch import main
from loop.watcher import core, render
from loop.watcher.core import PREFIX_WARNING, agent_name
from loop.watcher.render import Renderer

from ._watch_helpers import (
    CLAIM,
    ROOT,
    Stop,
    bash_line,
    init_line,
    result_line,
    rows,
    session_log,
    tui_console,
)

pytestmark = pytest.mark.usefixtures("watch_env")


def tool(command: str) -> dict:
    return {
        "type": "assistant",
        "timestamp": "2026-10-14T09:00:00+00:00",
        "message": {
            "usage": {"output_tokens": 1, "input_tokens": 1},
            "content": [
                {"type": "tool_use", "name": "Bash", "input": {"command": command}}
            ],
        },
    }


# --- the agent and the bead prefix ---------------------------------------------


@pytest.mark.parametrize(
    "directory,expected",
    [
        ("/tmp/loop-sessions", "Ralph"),
        ("/tmp/ralph-sessions", "Ralph"),
        ("/tmp/alice-sessions", "Alice"),
        ("/tmp/sessions", "Ralph"),
        ("/var/log", "Ralph"),
        ("/tmp/-sessions", "Ralph"),
    ],
)
def test_agent_name_comes_from_the_log_directory(directory, expected):
    """run.sh gives each loop its own LOOP_LOG_DIR so their `current.jsonl`
    symlinks cannot collide, which makes the directory the one thing that
    already tells the two loops apart."""
    assert agent_name(Path(directory)) == expected


@pytest.mark.parametrize("extra,expected", [([], "Alice"), (["--agent", "Bob"], "Bob")])
def test_the_header_names_the_agent(tmp_path, capsys, monkeypatch, extra, expected):
    """End to end through main: the directory names the agent, --agent wins."""
    log = tmp_path / "20261002-114315.jsonl"
    log.write_text(init_line() + "\n" + bash_line(CLAIM) + "\n")
    monkeypatch.setenv("LOOP_LOG_DIR", "/tmp/alice-sessions")

    assert main(["--file", str(log), "--replay", *extra]) == 0
    assert f" {expected} · agents-ype" in capsys.readouterr().out


def test_without_a_prefix_the_watcher_warns_once(tmp_path, capsys):
    log = session_log(tmp_path / "20261002-114315.jsonl")
    assert main(["--file", str(log), "--replay"]) == 0
    out = capsys.readouterr().out
    assert out.count(PREFIX_WARNING) == 1


def test_with_a_prefix_the_watcher_does_not_warn(tmp_path, capsys):
    log = session_log(tmp_path / "20261002-114315.jsonl")
    assert main(["--file", str(log), "--replay", "--prefix", "agents"]) == 0
    captured = capsys.readouterr()
    assert PREFIX_WARNING not in captured.out + captured.err
    assert " Ralph · agents-ype" in captured.out


def test_without_a_prefix_summary_warns_on_stderr_only(tmp_path, capsys):
    log = session_log(tmp_path / "20261002-114315.jsonl", result_line())
    assert main(["--summary", str(log), "--agent", "Ralph"]) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out)["bead"] == "agents-ype"
    assert captured.err.count(PREFIX_WARNING) == 1


def test_summary_with_a_prefix_names_a_hyphenated_bead(tmp_path, capsys):
    log = session_log(
        tmp_path / "20261002-114315.jsonl",
        result_line(),
        bead_command="bd update my-app-a1b2.3 --claim",
    )
    assert main(["--summary", str(log), "--prefix", "my-app"]) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out)["bead"] == "my-app-a1b2.3"
    assert captured.err == ""


def test_a_failing_bd_show_cannot_take_the_watcher_down(tmp_path, monkeypatch, capsys):
    """`announce` calls lookup_title from outside feed's never-raise guard. An
    absent `bd` would otherwise crash the watcher on attach, before it printed
    anything — and the watcher must never take down the session it watches."""
    log = session_log(tmp_path / "20261002-114315.jsonl")
    calls = []

    def exploding_run(*args, **kwargs):
        calls.append(kwargs)
        raise FileNotFoundError("bd")

    def stop(_):
        raise Stop

    monkeypatch.setattr(subprocess, "run", exploding_run)
    monkeypatch.setattr(core.time, "sleep", stop)

    with pytest.raises(Stop):
        main(["--file", str(log)])

    assert calls[0]["timeout"], "no timeout: a stuck bd would hang the attach"
    assert " Ralph · agents-ype" in capsys.readouterr().out, "header lost the bead"


# --- the terminal main leaves behind (--tui) ------------------------------------


def test_ctrl_c_in_follow_restores_the_terminal(monkeypatch, tmp_path):
    started = []
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    real_start = render.Pinned.start

    def start(self, console_=None):
        real_start(self, tui_console())
        started.append(self)

    monkeypatch.setattr(render.Pinned, "start", start)
    monkeypatch.setenv("LOOP_LOG_DIR", str(tmp_path))
    monkeypatch.setattr(
        core, "follow", lambda *a, **k: (_ for _ in ()).throw(KeyboardInterrupt)
    )

    with pytest.raises(KeyboardInterrupt):
        main(["--tui", "--agent", "Ralph"])

    assert started and started[0].live is None


def test_the_package_declares_rich_as_a_dependency():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]

    assert any(re.match(r"rich\b", dep) for dep in project["dependencies"])
    assert project["requires-python"] == ">=3.13"


def test_replay_and_stdin_stay_plain_even_with_tui(monkeypatch, tmp_path):
    started = []
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    real_start = render.Pinned.start

    def start(self, console_=None):
        real_start(self, tui_console())
        started.append(self)

    monkeypatch.setattr(render.Pinned, "start", start)
    monkeypatch.setenv("LOOP_LOG_DIR", str(tmp_path))
    log = tmp_path / "2026-10-14.jsonl"
    log.write_text(json.dumps(tool("bd ready")) + "\n")

    assert main(["--tui", "--agent", "Ralph", "--replay", "--file", str(log)]) == 0
    assert started and started[0].live is None


def test_waiting_for_the_first_log_still_paints_the_screen(
    w, screen, painted, monkeypatch
):
    """Started before run.sh writes current.jsonl: the screen must not stay blank."""

    class Stop(Exception):
        pass

    def sleep(_):
        raise Stop

    monkeypatch.setattr(core.time, "sleep", sleep)
    screen.add("following current.jsonl — ctrl-c to stop")

    with pytest.raises(Stop):
        core.follow(lambda: None, w, Renderer(screen))

    assert painted and not screen.dirty
    assert any("following current.jsonl" in r for r in rows(screen))
