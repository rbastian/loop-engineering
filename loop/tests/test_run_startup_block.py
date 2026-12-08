"""loop/run.sh prints its configuration at startup and its identity per session (lpe-a2h).

After every startup check passes, run.sh prints one block: the agent and its
role, the harness label, the ship mode, the prompt, the logs, the time limit
and the harness version. Each session start line names the agent, the role
and the same label. These tests reuse the fakes from test_run_watchdog.py and
test_run_fw.py, write loop.toml beside run.sh, and write a project overlay
beside the prompt.
"""

import subprocess
from pathlib import Path

import pytest
from _loop_toml import RUN_SH, write_loop_toml
from test_harness_drift import function_text
from test_run_fw import FW_MODEL, setup_fw
from test_run_watchdog import run_loop, setup_loop, write_exe
from test_watch import watch

TOKEN = "gho_secrettoken987"
API_KEY = "fw_secretkey654"


def write_overlay(tmp_path: Path, ship: str = "pr", primary: Path | None = None):
    """Write loop.toml and the prose overlay. Without PRIMARY, the primary is
    a clean repository on main outside tmp_path's files, so that the reviewer
    does not wait for it in local mode."""
    if primary is None:
        primary = tmp_path / "primary"
        git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com"]
        subprocess.run([*git, "init", "-q", "-b", "main", str(primary)], check=True)
        subprocess.run(
            [*git, "-C", str(primary), "commit", "-q", "--allow-empty", "-m", "x"],
            check=True,
        )
    write_loop_toml(
        tmp_path / ".loop/loop.toml",
        {
            "project.primary": str(primary),
            "ship.mode": ship,
            "ship.github_account": "rbastian" if ship == "pr" else "",
        },
    )
    (tmp_path / "project.md").write_text("# Project\n")
    write_exe(tmp_path / "bin" / "gh", f"echo {TOKEN}\n")


def run_as(tmp_path: Path, env: dict[str, str], agent: str = "Alice"):
    env = {k: v for k, v in env.items() if k != "LOOP_OVERLAY"}
    return subprocess.run(
        ["bash", str(tmp_path / ".loop/run.sh"), agent, "CODER.md"],
        check=False,
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )


def block_of(stdout: str) -> list[str]:
    """The startup block: from its === title to the first blank line."""
    lines = stdout.splitlines()
    start = next(i for i, line in enumerate(lines) if line.endswith(") ==="))
    end = lines.index("", start) if "" in lines[start:] else len(lines)
    return lines[start:end]


def test_the_reviewer_on_fw_prints_the_startup_block(tmp_path):
    env = setup_fw(tmp_path)
    write_overlay(tmp_path, primary=tmp_path)
    env["LOOP_STREAM_LOG"] = "1"
    env["LOOP_LOG_DIR"] = str(tmp_path / "alice-logs")
    env["LOOP_SESSION_TIMEOUT"] = "90m"

    result = run_as(tmp_path, env)

    assert block_of(result.stdout) == [
        "=== Alice (reviewer) ===",
        f"harness  cc@fw/{FW_MODEL}",
        "ship     pr, as rbastian",
        "prompt   CODER.md + project.md",
        "logs     alice-logs",
        "timeout  90m",
        "version  unknown",
        "notifications off",
    ], result.stdout


def test_the_block_prints_before_the_first_poll(tmp_path):
    env = setup_fw(tmp_path)
    write_overlay(tmp_path, ship="local")

    result = run_as(tmp_path, env)

    out = result.stdout
    assert out.count("=== Alice (reviewer) ===") == 1
    assert out.index("=== Alice (reviewer) ===") < out.index("In-progress beads")


def test_defaults_without_logs_or_limit_or_overlay_inside_primary(tmp_path):
    env = setup_loop(tmp_path, "exit 0\n")
    write_overlay(tmp_path, ship="local")
    env["LOOP_SESSION_TIMEOUT"] = "0"

    result = run_as(tmp_path, env, agent="Ralph")

    block = block_of(result.stdout)
    assert block[0] == "=== Ralph (coder) ==="
    assert "harness  cc/claude-opus-5-5" in block
    assert "ship     local" in block
    # The primary is a sibling folder: the paths stay absolute.
    assert f"prompt   {tmp_path}/CODER.md + {tmp_path}/project.md" in block
    assert "logs     off" in block
    assert "timeout  none" in block


def test_no_overlay_prints_no_overlay(tmp_path):
    env = setup_loop(tmp_path, "exit 0\n")

    result = run_loop(tmp_path, env)

    block = block_of(result.stdout)
    assert block[0] == "=== Ralph (coder) ==="
    assert f"prompt   {tmp_path}/CODER.md + no overlay" in block


@pytest.mark.parametrize(
    "agent, role",
    [("Ralph", "coder"), ("Alice", "reviewer"), ("Bob", "unknown role")],
)
def test_the_role_comes_from_loop_toml(tmp_path, agent, role):
    env = setup_loop(tmp_path, "exit 0\n")
    write_overlay(tmp_path, ship="local")

    result = run_as(tmp_path, env, agent=agent)

    assert block_of(result.stdout)[0] == f"=== {agent} ({role}) ==="


def harness_label(engine: str, model: str) -> str:
    """Run run.sh's harness_label function alone."""
    func = function_text(RUN_SH, "harness_label")
    return subprocess.run(
        ["bash", "-c", func + 'harness_label "$1" "$2"', "-", engine, model],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


@pytest.mark.parametrize(
    "engine, model, label",
    [
        ("claude", "claude-opus-5-5", "cc/claude-opus-5-5"),
        ("codex", "gpt-5.5", "codex/gpt-5.5"),
        ("codex", "", "codex/codex default"),
        ("agy", "gemini-4-neon-high", "agy/gemini-4-neon-high"),
        ("agy", "", "agy/agy default"),
        ("fw", FW_MODEL, f"cc@fw/{FW_MODEL}"),
        ("freehand", "claude-opus-5-5", "fh/claude-opus-5-5"),
    ],
)
def test_run_sh_and_watch_py_give_the_same_label(engine, model, label):
    session = watch.Session()
    session.engine = engine
    session.model = model
    assert session.label == label
    assert harness_label(engine, model) == label


def test_the_session_start_line_names_agent_role_and_label(tmp_path):
    env = setup_fw(tmp_path)
    write_overlay(tmp_path, ship="local")

    result = run_as(tmp_path, env)

    starts = [line for line in result.stdout.splitlines() if "session starts" in line]
    assert len(starts) == 1, result.stdout
    assert starts[0].endswith(
        f"=== Alice (reviewer) on cc@fw/{FW_MODEL}: session starts ==="
    )
    assert "Starting" not in result.stdout


def test_no_token_or_key_appears_in_the_output(tmp_path):
    env = setup_fw(tmp_path)
    write_overlay(tmp_path)
    env["GH_TOKEN"] = TOKEN
    env["FIREWORKS_API_KEY"] = API_KEY

    result = run_as(tmp_path, env)

    out = result.stdout + result.stderr
    assert "=== Alice (reviewer) ===" in out
    assert TOKEN not in out
    assert API_KEY not in out


def test_print_prompt_prints_only_the_prompt(tmp_path):
    env = setup_loop(tmp_path, "exit 0\n")
    write_overlay(tmp_path, ship="local")
    env["LOOP_PRINT_PROMPT"] = "1"

    result = run_as(tmp_path, env, agent="Ralph")

    assert result.returncode == 0
    assert "===" not in result.stdout
    assert result.stdout.startswith("code\n")
