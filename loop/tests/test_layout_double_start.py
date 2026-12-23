"""skills/dev-env-setup/scripts/layout.sh refuses while a loop of the project runs.

layout.sh and update.sh share project_loops from lib.sh (lpe-g81). The fake ps
and lsof of _layout_helpers stand in for the processes of this computer.
"""

import re
from pathlib import Path

import pytest
from _layout_helpers import operation_records, rex_records, run_layout

SCRIPTS = Path(__file__).parents[2] / "skills/dev-env-setup/scripts"


@pytest.mark.parametrize("mode", ["herdr", "rex", "none"])
def test_a_running_loop_of_the_project_stops_layout(tmp_path, mode):
    project = tmp_path / "proj"
    ps = [
        "101 -zsh",
        f"4242 /bin/bash {project}/.loop/run.sh Bob {project}/.loop/CODER.md",
    ]
    result, commands = run_layout(tmp_path, [], mode=mode, ps=ps)
    assert result.returncode == 1
    assert "PID 4242" in result.stdout
    assert "PID 101" not in result.stdout
    assert "==> " not in result.stdout
    assert commands == {}
    assert operation_records(tmp_path) == []
    assert rex_records(tmp_path) == []


@pytest.mark.parametrize("mode", ["herdr", "rex", "none"])
def test_a_loop_of_another_project_does_not_stop_layout(tmp_path, mode):
    other = tmp_path / "other"
    ps = [f"777 /bin/bash {other}/.loop/run.sh Bob {other}/.loop/CODER.md"]
    result, _ = run_layout(tmp_path, [], mode=mode, ps=ps, lsof=f"p777\nn{other}\n")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "777" not in result.stdout


def test_update_sh_and_layout_sh_share_project_loops():
    lib = (SCRIPTS / "lib.sh").read_text()
    assert re.search(r"^project_loops\(\)", lib, re.MULTILINE)
    for script in ("update.sh", "layout.sh"):
        text = (SCRIPTS / script).read_text()
        assert "project_loops()" not in text
        assert "project_loops " in text
