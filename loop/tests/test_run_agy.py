"""loop/run.sh: LOOP_ENGINE=agy runs the Antigravity CLI."""

import json
import time

import pytest
from test_run_fw import lines_of
from test_run_watchdog import alive, claude_pid, run_loop, setup_loop, write_exe

AGY_MODEL = "gemini-4-neon-high"


def setup_agy(tmp_path, session_body: str = "exit 0\n") -> dict[str, str]:
    env = setup_loop(tmp_path, "exit 0\n")
    write_exe(
        tmp_path / "bin" / "agy",
        'echo $$ >"$WORK/claude.pid"\n'
        'printf \'%s\\n\' "$@" >"$WORK/agy.args"\n' + session_body,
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
    expected = ["-p", "code", "--dangerously-skip-permissions"]
    if model:
        expected += ["--model", model]
    if stream_log:
        expected += ["--output-format", "stream-json"]
    assert lines_of(tmp_path / "agy.args") == expected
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
