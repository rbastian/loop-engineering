"""skills/dev-env-setup/scripts/layout.sh without a terminal manager (lpe-g81).

With neither HERDR_ENV=1 nor REX_BLOCK, layout.sh runs the same checks, then
prints one block for each terminal and exits 0. It opens and starts nothing.
"""

import shlex
import subprocess

import pytest
from _layout_helpers import (
    LAYOUT,
    operation_records,
    printed_blocks,
    rex_records,
    run_layout,
)


def printed(tmp_path, lines=(), env=None, **kwargs):
    result, commands = run_layout(tmp_path, list(lines), env, mode="none", **kwargs)
    assert result.returncode == 0, result.stdout + result.stderr
    assert operation_records(tmp_path) == []
    assert rex_records(tmp_path) == []
    return result, commands, printed_blocks(result.stdout)


def test_one_block_for_each_terminal(tmp_path):
    _, _, blocks = printed(tmp_path)
    assert list(blocks) == [
        "Bob watcher",
        "Carol watcher",
        "Beads",
        "Bob queue",
        "Carol queue",
        "Bob",
        "Carol",
    ]
    project = tmp_path / "proj"
    cds = {name: shlex.split(lines[0]) for name, lines in blocks.items()}
    assert cds["Bob"] == ["cd", str(tmp_path / "proj-bob")]
    assert cds["Carol"] == ["cd", str(tmp_path / "proj-carol")]
    for name in ("Bob watcher", "Carol watcher", "Beads", "Bob queue", "Carol queue"):
        assert cds[name] == ["cd", str(project)]
    assert all(len(lines) == 2 for lines in blocks.values())
    assert "bd list" in blocks["Beads"][1]
    queue = str(LAYOUT.parent / "queue.sh")
    assert shlex.split(blocks["Bob queue"][1]) == [queue, "--watch", "Bob"]


def test_the_commands_have_the_resolved_values(tmp_path):
    _, commands, blocks = printed(
        tmp_path, ["REVIEWER_ENGINE=fw", "REVIEWER_MODEL=deepseek-flash-latest[1m]"]
    )
    assert commands["coder"]["LOOP_ENGINE"] == "claude"
    assert commands["coder"]["LOOP_MODEL"] == "claude-opus-5-5"
    assert commands["coder"]["LOOP_LOG_DIR"] == "/tmp/proj-bob-sessions"
    assert commands["reviewer"]["LOOP_ENGINE"] == "fw"
    assert commands["reviewer"]["LOOP_MODEL"] == "deepseek-flash-latest[1m]"
    watcher = shlex.split(blocks["Carol watcher"][1])
    assert watcher[0] == "LOOP_LOG_DIR=/tmp/proj-carol-sessions"


def test_each_block_passes_bash_n(tmp_path):
    _, _, blocks = printed(tmp_path)
    for name, lines in blocks.items():
        check = subprocess.run(
            ["bash", "-n"],
            input="\n".join(lines) + "\n",
            capture_output=True,
            text=True,
            check=False,
        )
        assert check.returncode == 0, (name, check.stderr)


def test_the_output_says_to_open_a_terminal_for_each_block(tmp_path):
    result, _, _ = printed(tmp_path)
    assert "no terminal manager" in result.stdout.lower()


@pytest.mark.parametrize("mode", ["none", "rex"])
def test_an_invalid_loop_toml_stops_layout(tmp_path, mode):
    result, commands = run_layout(tmp_path, ["CODER_ENGINE=gemini"], mode=mode)
    assert result.returncode == 1
    assert "is not valid" in result.stdout
    assert "==> " not in result.stdout
    assert commands == {}
    assert rex_records(tmp_path) == []


@pytest.mark.parametrize("mode", ["none", "rex"])
def test_a_missing_engine_cli_stops_layout(tmp_path, mode):
    result, commands = run_layout(tmp_path, ["CODER_ENGINE=agy"], mode=mode, agy=False)
    assert result.returncode == 1
    assert "agy is not installed" in result.stdout
    assert "==> " not in result.stdout
    assert commands == {}
    assert rex_records(tmp_path) == []
