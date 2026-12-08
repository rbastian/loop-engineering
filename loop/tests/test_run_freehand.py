"""loop/run.sh: LOOP_ENGINE=freehand runs the Freehand CLI (lpe-v10.1).

The provider comes from the model prefix: claude-* is anthropic, gpt-* is
openai-responses, and gemini-* is Google's OpenAI-compatible endpoint with
GEMINI_API_KEY.
"""

import json
import time

import pytest
from test_run_fw import args_of, lines_of
from test_run_watchdog import alive, claude_pid, run_loop, setup_loop, write_exe

GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta/openai"

PROVIDER_ARGS = {
    "claude-opus-5-5": ["--provider", "anthropic"],
    "gpt-6.2-sol": ["--provider", "openai-responses"],
    "gemini-4-neon": [
        "--provider",
        "openai-chat",
        "--api-base",
        GEMINI_BASE,
        "--api-key-env",
        "GEMINI_API_KEY",
    ],
}


def setup_freehand(
    tmp_path, model: str = "claude-opus-5-5", session_body: str = "exit 0\n"
) -> dict[str, str]:
    env = setup_loop(tmp_path, "exit 0\n")
    write_exe(
        tmp_path / "bin" / "freehand",
        'echo $$ >"$WORK/claude.pid"\n'
        'printf \'%s\\0\' "$@" >"$WORK/freehand.args"\n' + session_body,
    )
    env["LOOP_ENGINE"] = "freehand"
    env["LOOP_MODEL"] = model
    env["GEMINI_API_KEY"] = "gm_secretkey321"
    return env


def session_args(tmp_path) -> list[str]:
    """The freehand arguments, with the prompt checked and left out."""
    args = args_of(tmp_path / "freehand.args")
    assert args[0] == "-p"
    assert args[1].startswith("code\n\n## Roles and paths\n")
    return args[:1] + args[2:]


@pytest.mark.parametrize("model", list(PROVIDER_ARGS))
def test_a_freehand_session_passes_the_provider_from_the_model(tmp_path, model):
    env = setup_freehand(tmp_path, model)

    result = run_loop(tmp_path, env)

    assert "freehand exited with 0" in result.stdout, result.stdout
    assert session_args(tmp_path) == ["-p", "--model", model, *PROVIDER_ARGS[model]]


@pytest.mark.parametrize("stream_log", [True, False])
def test_json_is_passed_only_with_the_stream_log(tmp_path, stream_log):
    env = setup_freehand(tmp_path)
    if stream_log:
        env["LOOP_STREAM_LOG"] = "1"
        env["LOOP_LOG_DIR"] = str(tmp_path / "logs")

    result = run_loop(tmp_path, env)

    assert "freehand exited with 0" in result.stdout, result.stdout
    expected = ["-p", "--model", "claude-opus-5-5", "--provider", "anthropic"]
    if stream_log:
        expected.append("--json")
    assert session_args(tmp_path) == expected


@pytest.mark.parametrize("effort", ["high", ""])
def test_effort_is_passed_only_when_set(tmp_path, effort):
    env = setup_freehand(tmp_path, "gpt-6.2-sol")
    env["LOOP_STREAM_LOG"] = "1"
    env["LOOP_LOG_DIR"] = str(tmp_path / "logs")
    if effort:
        env["LOOP_EFFORT"] = effort

    result = run_loop(tmp_path, env)

    assert "freehand exited with 0" in result.stdout, result.stdout
    expected = ["-p", "--model", "gpt-6.2-sol", "--provider", "openai-responses"]
    if effort:
        expected += ["--effort", effort]
    expected.append("--json")
    assert session_args(tmp_path) == expected


def test_the_first_log_line_names_freehand_and_the_model(tmp_path):
    env = setup_freehand(tmp_path, "gemini-4-neon")
    env["LOOP_STREAM_LOG"] = "1"
    env["LOOP_LOG_DIR"] = str(tmp_path / "logs")

    result = run_loop(tmp_path, env)

    assert "freehand exited with 0" in result.stdout, result.stdout
    first = json.loads(lines_of(tmp_path / "logs" / "current.jsonl")[0])
    assert first["type"] == "loop.session"
    assert first["engine"] == "freehand"
    assert first["model"] == "gemini-4-neon"


def test_a_nonzero_exit_is_reported_like_any_other(tmp_path):
    env = setup_freehand(tmp_path, session_body="exit 2\n")

    result = run_loop(tmp_path, env)

    assert "freehand exited with 2" in result.stdout, result.stdout


def stops_at_start(result, message: str, tmp_path) -> None:
    assert result.returncode == 1, result.stdout + result.stderr
    assert message in result.stdout
    assert "session starts" not in result.stdout
    assert not (tmp_path / "claude.pid").exists()


def test_an_empty_model_stops_the_loop(tmp_path):
    env = setup_freehand(tmp_path, "")

    result = run_loop(tmp_path, env)

    stops_at_start(
        result,
        "ERROR: LOOP_ENGINE=freehand needs LOOP_MODEL, for example claude-opus-5-5",
        tmp_path,
    )


@pytest.mark.parametrize("model", ["deepseek-v4", "Claude-opus-5-5", "o5"])
def test_an_unknown_model_prefix_stops_the_loop(tmp_path, model):
    env = setup_freehand(tmp_path, model)

    result = run_loop(tmp_path, env)

    stops_at_start(
        result,
        f"ERROR: LOOP_ENGINE=freehand cannot choose a provider for model {model}; "
        "use a claude-*, gpt-* or gemini-* model",
        tmp_path,
    )


def test_freehand_not_on_path_stops_the_loop(tmp_path):
    env = setup_freehand(tmp_path)
    (tmp_path / "bin" / "freehand").unlink()

    result = run_loop(tmp_path, env)

    stops_at_start(
        result,
        "ERROR: LOOP_ENGINE=freehand needs freehand on PATH "
        "(install it with: uv tool install freehand-ai)",
        tmp_path,
    )


@pytest.mark.parametrize("key", ["", None])
def test_a_gemini_model_without_its_key_stops_the_loop(tmp_path, key):
    env = setup_freehand(tmp_path, "gemini-4-neon")
    if key is None:
        del env["GEMINI_API_KEY"]
    else:
        env["GEMINI_API_KEY"] = key

    result = run_loop(tmp_path, env)

    stops_at_start(
        result,
        "ERROR: LOOP_ENGINE=freehand with model gemini-4-neon needs "
        "GEMINI_API_KEY in the environment",
        tmp_path,
    )


@pytest.mark.parametrize("model", ["claude-opus-5-5", "gpt-6.2-sol"])
def test_only_gemini_needs_the_gemini_key(tmp_path, model):
    env = setup_freehand(tmp_path, model)
    del env["GEMINI_API_KEY"]

    result = run_loop(tmp_path, env)

    assert "freehand exited with 0" in result.stdout, result.stdout


def test_the_watchdog_stops_a_freehand_session_that_runs_too_long(tmp_path):
    env = setup_freehand(tmp_path, session_body="exec /bin/sleep 300\n")
    env["LOOP_SESSION_TIMEOUT"] = "2s"
    start = time.monotonic()

    result = run_loop(tmp_path, env)

    assert "freehand session timed out after 2s" in result.stdout
    assert time.monotonic() - start < 8
    assert not alive(claude_pid(tmp_path))
