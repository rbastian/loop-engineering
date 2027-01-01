import json
import signal
import subprocess
from types import SimpleNamespace

import pytest
from _watch_helpers import FW_PRICES, tui_console
from hypothesis import settings
from watcher import core, summary
from watcher.core import Watcher
from watcher.render import Pinned, Renderer

# A shell starts a background job with SIGINT ignored, and child processes
# inherit that. bash cannot trap a signal that was ignored at its start, so
# run.sh would not stop on the watchdog or Ctrl+C. A handled signal goes back
# to its default after exec, so this gives run.sh a normal SIGINT (lpe-rci).
signal.signal(signal.SIGINT, signal.default_int_handler)

# The gate generates the same cases on each run. Run "explore" by hand to
# search further: uv run pytest --hypothesis-profile=explore
# loop/tests/test_properties.py
settings.register_profile(
    "gate", derandomize=True, max_examples=200, deadline=None, database=None
)
settings.register_profile("explore", max_examples=5000, deadline=None)
settings.load_profile("gate")


# --- the watcher --------------------------------------------------------------


@pytest.fixture
def w() -> Watcher:
    """A watcher for Ralph's loop, with any prefix and no bd lookup."""
    return Watcher("Ralph")


@pytest.fixture
def renderer(w) -> Renderer:
    """The plain renderer of `w`: it prints to stdout."""
    return Renderer(Pinned(enabled=False, session_of=lambda: w.session))


@pytest.fixture
def watch_env(monkeypatch):
    """Cut every tie watch.main has to its environment.

    LOOP_LOG_DIR is pinned rather than deleted: without it a suite run from
    Alice's shell, which exports LOOP_LOG_DIR, renames the agent under every
    test that goes through `main`. `bd show` is stubbed, so the header tests
    still run the real title lookup without the suite depending on the issue
    database. POLL_SECONDS is the 0.4 s `follow` would otherwise sleep
    between polls.
    """
    monkeypatch.setenv("LOOP_LOG_DIR", "/tmp/loop-sessions")
    monkeypatch.setattr(core, "POLL_SECONDS", 0)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: SimpleNamespace(stdout=""))


@pytest.fixture
def screen(w):
    """A started --tui screen that draws `w`'s session."""
    pinned = Pinned(enabled=True, session_of=lambda: w.session)
    pinned.enabled = True  # the test's stdout is not a tty
    pinned.start(tui_console())
    yield pinned
    pinned.stop()


@pytest.fixture
def painted(screen, monkeypatch) -> list:
    """One entry per repaint of `screen`."""
    calls = []
    monkeypatch.setattr(screen.live, "refresh", lambda: calls.append(1))
    return calls


@pytest.fixture
def fw_prices(tmp_path, monkeypatch, w):
    """A prices.json with round rates, so each test can state its exact figure.

    Both paths read it: the watcher `w`, and watch.main's --summary.
    """
    path = tmp_path / "prices.json"
    path.write_text(json.dumps(FW_PRICES))
    w.prices_path = path
    monkeypatch.setattr(summary, "PRICES_PATH", path)
    return path
