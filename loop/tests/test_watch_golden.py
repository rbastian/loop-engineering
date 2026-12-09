"""Golden replay tests: the full output of watch.py, pinned per engine (lpe-4fx.1).

Each engine has two hand-written session logs in fixtures/watch/: a full
session (<engine>.jsonl) and one that stops without a closing event
(<engine>-crash.jsonl). Beside each log are the stdout of `watch.py --file
<log> --replay` (<name>.replay.txt) and of `watch.py --summary <log>`
(<name>.summary.json). The tests run loop/watch.py as a subprocess, the
entry script and not an imported module, and compare its stdout byte for
byte with those files.

An expected file changes only when a bead says so. When one does, rewrite
the expected files from the logs with

    loop/tests/fixtures/watch/regenerate.sh

which runs from anywhere and uses the same environment as these tests, and
review the diff before committing it.

The summaries of the full fw and agy logs hold the date of their prices
(prices_of) from loop/prices.json, so a change to prices.json needs
regenerate.sh as well.

The environment keeps the output off the clock, bd and the machine: TZ=UTC,
NO_COLOR=1, COLUMNS=120, an empty LOOP_LOG_DIR, and the stub
fixtures/watch/bin/bd first on PATH, which names every bead "Golden fixture
bead".
"""

import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "loop" / "tests" / "fixtures" / "watch"
ENGINES = ("claude", "fw", "codex", "agy", "freehand")
LOGS = [name for engine in ENGINES for name in (engine, f"{engine}-crash")]
ARGS = ("--agent", "Ralph", "--prefix", "lpe")


def watch(env: dict, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["uv", "run", "--quiet", "loop/watch.py", *args, *ARGS],
        cwd=ROOT,
        env=env,
        capture_output=True,
        check=False,
    )


@pytest.fixture
def env(tmp_path) -> dict:
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    return {
        **os.environ,
        "TZ": "UTC",
        "NO_COLOR": "1",
        "COLUMNS": "120",
        "LOOP_LOG_DIR": str(log_dir),
        "PATH": f"{FIXTURES / 'bin'}{os.pathsep}{os.environ['PATH']}",
    }


@pytest.mark.parametrize("name", LOGS)
def test_the_replay_and_the_summary_match_the_expected_files(env, name):
    log = f"loop/tests/fixtures/watch/{name}.jsonl"

    replay = watch(env, "--file", log, "--replay")
    assert replay.returncode == 0, replay.stderr.decode()
    assert replay.stdout == (FIXTURES / f"{name}.replay.txt").read_bytes()

    summary = watch(env, "--summary", log)
    assert summary.returncode == 0, summary.stderr.decode()
    assert summary.stdout == (FIXTURES / f"{name}.summary.json").read_bytes()
