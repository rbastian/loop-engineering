"""loop/run.sh: LOOP_ENGINE=agy runs the Antigravity CLI."""

import json
import time

import pytest
from test_run_fw import args_of, lines_of
from test_run_watchdog import alive, claude_pid, run_loop, setup_loop, write_exe

AGY_MODEL = "gemini-4-neon-high"


def setup_agy(tmp_path, session_body: str = "exit 0\n") -> dict[str, str]:
    env = setup_loop(tmp_path, "exit 0\n")
    write_exe(
        tmp_path / "bin" / "agy",
        'echo $$ >"$WORK/claude.pid"\n'
        'printf \'%s\\0\' "$@" >"$WORK/agy.args"\n' + session_body,
    )
    env["LOOP_ENGINE"] = "agy"
    return env


@pytest.mark.parametrize("stream_log", [True, False])
@pytest.mark.parametrize("model", ["", AGY_MODEL])
def test_an_agy_session_runs_agy_print_mode(tmp_path, stream_log, model):
    env = setup_agy(tmp_path)
    if model:
        env["LOOP_MODEL"] = model
    if stream_log:
        env["LOOP_STREAM_LOG"] = "1"
        env["LOOP_LOG_DIR"] = str(tmp_path / "logs")

    result = run_loop(tmp_path, env)

    assert "agy exited with 0" in result.stdout, result.stdout
    expected = ["-p", "--dangerously-skip-permissions"]
    if model:
        expected += ["--model", model]
    if stream_log:
        expected += ["--output-format", "stream-json"]
    args = args_of(tmp_path / "agy.args")
    assert args[1].startswith("code\n\n## Roles and paths\n")
    assert args[:1] + args[2:] == expected
    if stream_log:
        first = json.loads(lines_of(tmp_path / "logs" / "current.jsonl")[0])
        assert first["type"] == "loop.session"
        assert first["engine"] == "agy"
        assert first["model"] == model


def test_the_watchdog_stops_an_agy_session_that_runs_too_long(tmp_path):
    env = setup_agy(tmp_path, "exec /bin/sleep 300\n")
    env["LOOP_SESSION_TIMEOUT"] = "2s"
    start = time.monotonic()

    result = run_loop(tmp_path, env)

    assert "agy session timed out after 2s" in result.stdout
    assert time.monotonic() - start < 8
    assert not alive(claude_pid(tmp_path))


@pytest.mark.parametrize(
    "engine, expected_args",
    [
        ("claude", ["--effort", "medium"]),
        ("codex", ["-c", "model_reasoning_effort=medium"]),
        ("agy", ["--effort", "medium"]),
    ],
)
def test_loop_effort_passes_engine_flag(tmp_path, engine, expected_args):
    env = setup_loop(tmp_path, "exit 0\n")
    env["LOOP_ENGINE"] = engine
    env["LOOP_EFFORT"] = "medium"
    write_exe(
        tmp_path / "bin" / engine,
        'printf \'%s\\n\' "$@" >"$WORK/agent.args"\n',
    )

    result = run_loop(tmp_path, env)

    assert f"{engine} exited with 0" in result.stdout, result.stdout + result.stderr
    args = lines_of(tmp_path / "agent.args")
    idx = args.index(expected_args[0])
    assert args[idx : idx + len(expected_args)] == expected_args


def test_invalid_loop_effort_stops_at_start(tmp_path):
    env = setup_loop(tmp_path, "exit 0\n")
    env["LOOP_EFFORT"] = "turbo"

    result = run_loop(tmp_path, env)

    assert result.returncode == 1
    assert "LOOP_EFFORT must be low, medium or high (got: turbo)" in result.stdout
