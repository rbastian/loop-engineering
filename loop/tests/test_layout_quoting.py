"""skills/dev-env-setup/scripts/layout.sh quotes every value in its commands.

Each command goes through one more shell parse in the pane, so a space, a
glob or an empty value must stay one argument (lpe-gy5, folded into lpe-g81).
"""

import shlex

import pytest
from _layout_helpers import LAYOUT, pane_commands, printed_blocks, run_layout

MODEL = "deepseek-flash-latest[1m]"


def commands_by_kind(tmp_path, result):
    words = [shlex.split(c) for c in pane_commands(tmp_path, result)]
    return {
        "watchers": [w for w in words if ".loop/watch.py" in w],
        "queues": [w for w in words if w[0].endswith("queue.sh")],
        "loops": [w for w in words if w[-1].endswith(("CODER.md", "REVIEWER.md"))],
    }


@pytest.mark.parametrize("mode", ["herdr", "rex", "none"])
def test_spaces_and_globs_stay_one_argument(tmp_path, mode):
    result, commands = run_layout(
        tmp_path,
        ["CODER=Bob Smith", "CODER_ENGINE=fw", f"CODER_MODEL={MODEL}"],
        mode=mode,
        project_name="my proj",
    )
    assert result.returncode == 0, result.stdout + result.stderr
    project = tmp_path / "my proj"
    log = "/tmp/my proj-bob smith-sessions"
    kinds = commands_by_kind(tmp_path, result)

    coder_watcher = kinds["watchers"][0]
    assert coder_watcher[0] == f"LOOP_LOG_DIR={log}"
    assert coder_watcher[coder_watcher.index("--agent") + 1] == "Bob Smith"

    assert kinds["queues"][0] == [
        str(LAYOUT.parent / "queue.sh"),
        "--watch",
        "Bob Smith",
    ]

    coder_loop = next(w for w in kinds["loops"] if w[-1].endswith("CODER.md"))
    assert coder_loop[-3:] == [
        f"{project}/.loop/run.sh",
        "Bob Smith",
        f"{project}/.loop/CODER.md",
    ]
    assert commands["coder"]["LOOP_MODEL"] == MODEL
    assert commands["coder"]["LOOP_LOG_DIR"] == log

    if mode == "none":
        blocks = printed_blocks(result.stdout)
        assert shlex.split(blocks["Bob Smith"][0]) == [
            "cd",
            str(tmp_path / "my proj-bob"),
        ]
        assert shlex.split(blocks["Beads"][0]) == ["cd", str(project)]


@pytest.mark.parametrize("mode", ["herdr", "rex", "none"])
def test_an_empty_bead_prefix_stops_layout(tmp_path, mode):
    # config.py rejects an empty bead prefix (lpe-3or.8), so no empty value
    # reaches a command.
    result, _ = run_layout(tmp_path, ["BEAD_PREFIX="], mode=mode)
    assert result.returncode != 0
    assert "project.bead_prefix: must not be empty" in result.stdout + result.stderr
    assert pane_commands(tmp_path, result) == []
