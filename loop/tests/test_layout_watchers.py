"""skills/dev-env-setup/scripts/layout.sh: the watchers get their own Python.

watch.py names Python 3.13 and Rich in its inline script metadata. uv reads
that metadata only for `uv run <script>`. With `uv run python <script>` it runs
the file in the project venv, which bootstrap.sh gives only ruff and pytest, so
the watcher panes failed with ModuleNotFoundError: rich (lpe-a8p).
"""

import shlex

import pytest
from _layout_helpers import LAYOUT, pane_commands, run_layout


def watcher_commands(tmp_path, mode) -> list[list[str]]:
    result, _ = run_layout(tmp_path, [], mode=mode)
    assert result.returncode == 0, result.stdout + result.stderr
    commands = [
        shlex.split(c) for c in pane_commands(tmp_path, result) if "watch.py" in c
    ]
    assert len(commands) == 2
    return commands


@pytest.mark.parametrize("mode", ["herdr", "rex", "none"])
def test_both_watchers_run_watch_py_as_a_uv_script(tmp_path, mode):
    for words in watcher_commands(tmp_path, mode):
        assert words[1:4] == ["uv", "run", ".loop/watch.py"]


@pytest.mark.parametrize("mode", ["herdr", "rex", "none"])
def test_both_watchers_get_the_bead_prefix(tmp_path, mode):
    """watch.py matches bead IDs with the project's prefix only when it is
    given one, so layout.sh passes project.bead_prefix from .loop/loop.toml
    (lpe-7fn)."""
    assert 'load_loop_config "$PROJECT/.loop/loop.toml"' in LAYOUT.read_text()
    for words in watcher_commands(tmp_path, mode):
        assert words[words.index("--prefix") + 1] == "demo"
