"""skills/dev-env-setup/scripts/layout.sh: where the panes go in Herdr.

The watchers share the top row, half each. The Beads pane sits beside the
calling pane, which keeps the left two thirds of the bottom area (lpe-7af).
The queues sit above the loops. Since lpe-g81 the Herdr adapter
(layout-herdr.sh) makes the herdr calls, and layout.sh makes none.
"""

import re

import pytest
from _layout_helpers import LAYOUT, operation_records, rex_records, run_layout


def herdr_layout(tmp_path, mode="herdr"):
    result, _ = run_layout(tmp_path, [], mode=mode)
    assert result.returncode == 0, result.stdout + result.stderr
    return [r for r in operation_records(tmp_path) if r[0] != "run"]


def expected_operations(tmp_path):
    """The splits, swaps and focus of the layout before lpe-g81. Each pane now
    gets its label right after its split."""
    project = str(tmp_path / "proj")
    return [
        ["tab", "create"],
        ["rename", "p0", "Bob"],
        ["split", "p0", "right", "0.5", str(tmp_path / "proj-carol")],
        ["rename", "p1", "Carol"],
        ["split", "p0", "down", "0.33", project],
        ["swap", "p2", "p0"],
        ["rename", "p2", "Bob queue"],
        ["split", "p1", "down", "0.33", project],
        ["swap", "p3", "p1"],
        ["rename", "p3", "Carol queue"],
        ["split", "caller", "down", "0.33", project],
        ["swap", "p4", "caller"],
        ["rename", "p4", "Bob watcher"],
        ["split", "p4", "right", "0.5", project],
        ["rename", "p5", "Carol watcher"],
        ["focus", "--direction", "down", "--pane", "p4"],
        ["split", "caller", "right", "0.67", project],
        ["rename", "p6", "Beads"],
    ]


def test_the_herdr_operations_are_the_same_as_before(tmp_path):
    assert herdr_layout(tmp_path) == expected_operations(tmp_path)


def test_herdr_wins_when_it_runs_inside_a_rex_pane(tmp_path):
    """Herdr panes inside a Rex pane inherit REX_BLOCK."""
    assert herdr_layout(tmp_path, mode="both") == expected_operations(tmp_path)
    assert rex_records(tmp_path) == []


def test_layout_sh_has_no_herdr_or_rex_command():
    """The adapters make every call to the terminal manager."""
    command = re.compile(r"(^|\$\(|[;&|]|\bthen|\bdo)\s*(herdr|rex)\b")
    for line in LAYOUT.read_text().splitlines():
        code = line.split("#", 1)[0] if line.lstrip().startswith("#") else line
        assert not command.search(code), line


def test_each_adapter_defines_the_same_functions():
    def functions(name):
        text = (LAYOUT.parent / name).read_text()
        return sorted(re.findall(r"^(\w+)\(\)", text, re.MULTILINE))

    assert functions("layout-herdr.sh") == functions("layout-rex.sh")
    assert all(name.startswith("tm_") for name in functions("layout-herdr.sh"))
    assert functions("layout-herdr.sh")


@pytest.mark.parametrize(
    "kwargs, message",
    [
        ({"tabs": [{"label": "proj loop"}]}, "a tab named 'proj loop' already exists"),
        (
            {"panes": [{"pane_id": "x", "tab_id": "t1", "label": "Bob watcher"}]},
            "already has watcher or Beads panes",
        ),
        (
            {"panes": [{"pane_id": "x", "tab_id": "t1", "label": "Beads"}]},
            "already has watcher or Beads panes",
        ),
        (
            {"panes": [{"pane_id": "x", "tab_id": "t9", "label": "Old queue"}]},
            "a pane named 'Old queue' already exists",
        ),
    ],
)
def test_herdr_refuses_when_the_layout_exists(tmp_path, kwargs, message):
    result, _ = run_layout(tmp_path, [], **kwargs)
    assert result.returncode == 1
    assert message in result.stdout
    assert "close" in result.stdout
    assert not any(r[0] in ("tab", "split") for r in operation_records(tmp_path))


def test_a_watcher_in_another_tab_does_not_stop_herdr(tmp_path):
    result, _ = run_layout(
        tmp_path, [], panes=[{"pane_id": "x", "tab_id": "t9", "label": "Bob watcher"}]
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("call", ["window", "split"])
def test_herdr_stops_when_it_returns_no_pane_id(tmp_path, call):
    result, _ = run_layout(tmp_path, [], {"FAKE_NO_ID": call})
    assert result.returncode != 0
    assert "no pane ID" in result.stderr
    records = operation_records(tmp_path)
    assert [r[0] for r in records if r[0] in ("split", "run")] == (
        ["split"] if call == "split" else []
    )
