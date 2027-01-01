"""skills/dev-env-setup/scripts/layout.sh in Rex (lpe-g81).

With REX_BLOCK set, layout.sh sources layout-rex.sh. The
fake rex records the arguments of each call.
"""

import re
import shlex

import pytest
from _layout_helpers import (
    LAYOUT,
    rex_options,
    rex_records,
    run_layout,
)


def rex_layout(tmp_path, lines=(), env=None, **kwargs):
    result, commands = run_layout(tmp_path, list(lines), env, mode="rex", **kwargs)
    return result, commands, [rex_options(args) for args in rex_records(tmp_path)]


def test_rex_opens_all_panes_in_order(tmp_path):
    result, _, calls = rex_layout(tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
    project = str(tmp_path / "proj")
    # Every call selects the session of the caller through REX_BLOCK.
    assert all(options.get("s") == "caller" for _, options in calls)

    new = [(w, o) for w, o in calls if w[:2] == ["window", "new"]]
    assert new == [
        (
            ["window", "new", "proj loop"],
            {
                "s": "caller",
                "focus": "false",
                "cwd": str(tmp_path / "proj-bob"),
                "json": "",
            },
        )
    ]
    assert (["block", "rename", "b0", "Bob"], {"s": "caller"}) in calls

    splits = [
        (o["b"], o["split"], o["ratio"], o["cwd"], o["label"], o["focus"])
        for w, o in calls
        if w == ["split"]
    ]
    assert splits == [
        ("b0", "right", "50", str(tmp_path / "proj-carol"), "Carol", "false"),
        ("b0", "above", "33", project, "Bob queue", "false"),
        ("b1", "above", "33", project, "Carol queue", "false"),
        ("caller", "above", "33", project, "Bob watcher", "false"),
        ("b4", "right", "50", project, "Carol watcher", "false"),
        ("caller", "right", "33", project, "Beads", "false"),
    ]
    assert all(w[0] != "swap" for w, _ in calls)

    # Each command goes to the shell of its pane, so the prompt returns when
    # a loop stops: watchers first, then Beads, the queues and the loops.
    sends = [(o["b"], w[1]) for w, o in calls if w[0] == "send"]
    assert all("submit" in o for w, o in calls if w[0] == "send")
    assert [block for block, _ in sends] == ["b4", "b5", "b6", "b2", "b3", "b0", "b1"]
    words = {block: shlex.split(text) for block, text in sends}
    assert words["b4"][:6] == [
        "LOOP_LOG_DIR=/tmp/proj-bob-sessions",
        "uv",
        "run",
        ".loop/watch.py",
        "--agent",
        "Bob",
    ]
    assert words["b5"][5] == "Carol"
    assert "bd list" in sends[2][1]
    queue = str(LAYOUT.parent / "queue.sh")
    assert words["b2"] == [queue, "--watch", "Bob"]
    assert words["b3"] == [queue, "--watch", "Carol"]
    assert words["b0"][-3:] == [
        f"{project}/.loop/run.sh",
        "Bob",
        f"{project}/.loop/CODER.md",
    ]
    assert words["b1"][-3:] == [
        f"{project}/.loop/run.sh",
        "Carol",
        f"{project}/.loop/REVIEWER.md",
    ]
    assert "LOOP_ENGINE=claude" in words["b1"]
    for block in ("b0", "b1"):
        assert "LOOP_STREAM_LOG=1" in words[block]
        assert "LOOP_SHOW_BEAD=1" in words[block]

    # The focus goes back to the caller.
    assert (["focus", "caller"], {"s": "caller"}) in calls
    assert "Bob: b0 (claude)" in result.stdout


def test_layout_sh_has_no_rex_command():
    """The adapter makes every call to the terminal manager."""
    command = re.compile(r"(^|\$\(|[;&|]|\bthen|\bdo)\s*rex\b")
    for line in LAYOUT.read_text().splitlines():
        code = line.split("#", 1)[0] if line.lstrip().startswith("#") else line
        assert not command.search(code), line


@pytest.mark.parametrize(
    "kwargs, message",
    [
        (
            {"rex_windows": [{"window_id": "w9", "label": "proj loop"}]},
            "a window named 'proj loop' already exists",
        ),
        (
            {
                "rex_blocks": [
                    {"block_id": "x", "label": "Bob watcher", "window_id": "wc"}
                ]
            },
            "already has watcher or Beads panes",
        ),
        (
            {"rex_blocks": [{"block_id": "x", "label": "Beads", "window_id": "wc"}]},
            "already has watcher or Beads panes",
        ),
        (
            {
                "rex_blocks": [
                    {"block_id": "x", "label": "Old queue", "window_id": "w9"}
                ]
            },
            "a pane named 'Old queue' already exists",
        ),
    ],
)
def test_rex_refuses_when_the_layout_exists(tmp_path, kwargs, message):
    result, _, calls = rex_layout(tmp_path, **kwargs)
    assert result.returncode == 1
    assert message in result.stdout
    assert "close" in result.stdout
    assert not any(
        w[0] in ("split", "send") or w[:2] == ["window", "new"] for w, _ in calls
    )


def test_a_watcher_in_another_window_does_not_stop_rex(tmp_path):
    result, _, _ = rex_layout(
        tmp_path,
        rex_blocks=[{"block_id": "x", "label": "Bob watcher", "window_id": "w9"}],
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("call", ["window", "split"])
def test_rex_stops_when_it_returns_no_pane_id(tmp_path, call):
    result, _, calls = rex_layout(tmp_path, env={"FAKE_NO_ID": call})
    assert result.returncode != 0
    assert "no pane ID" in result.stderr
    assert [w[0] for w, _ in calls if w[0] in ("split", "send")] == (
        ["split"] if call == "split" else []
    )
