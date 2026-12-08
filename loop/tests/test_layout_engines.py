"""skills/dev-env-setup/scripts/layout.sh: the engine and the model of each agent.

.loop/loop.toml names the engine and the model of [coder] and [reviewer], and
the environment variables CODER_ENGINE, CODER_MODEL, REVIEWER_ENGINE and
REVIEWER_MODEL override them for one start. layout.sh passes LOOP_ENGINE and LOOP_MODEL to both run.sh
commands (lpe-6v6.3). These tests run layout.sh with a fake herdr on PATH that
records each `herdr pane run` command.
"""

import pytest
from _layout_helpers import operation_records, run_layout


def test_reviewer_on_fw_gets_engine_and_model_from_loop_toml(tmp_path):
    result, commands = run_layout(
        tmp_path,
        ["REVIEWER_ENGINE=fw", "REVIEWER_MODEL=deepseek-flash-latest[1m]"],
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert commands["reviewer"]["LOOP_ENGINE"] == "fw"
    assert commands["reviewer"]["LOOP_MODEL"] == "deepseek-flash-latest[1m]"
    assert commands["coder"]["LOOP_ENGINE"] == "claude"


def test_coder_on_fw_gets_engine_and_model_from_loop_toml(tmp_path):
    result, commands = run_layout(
        tmp_path,
        ["CODER_ENGINE=fw", "CODER_MODEL=deepseek-flash-latest[1m]"],
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert commands["coder"]["LOOP_ENGINE"] == "fw"
    assert commands["coder"]["LOOP_MODEL"] == "deepseek-flash-latest[1m]"
    assert commands["reviewer"]["LOOP_ENGINE"] == "claude"


@pytest.mark.parametrize("role", ["CODER", "REVIEWER"])
def test_fw_with_an_empty_model_exits_1(tmp_path, role):
    result, commands = run_layout(tmp_path, [f"{role}_ENGINE=fw", f"{role}_MODEL="])
    assert result.returncode == 1
    table = role.lower()
    assert f"loop.toml: {table}.model: must be set when engine is fw" in result.stderr
    assert commands == {}
    assert operation_records(tmp_path) == []


@pytest.mark.parametrize("role", ["CODER", "REVIEWER"])
def test_fw_missing_from_path_exits_1(tmp_path, role):
    result, commands = run_layout(
        tmp_path,
        [f"{role}_ENGINE=fw", f"{role}_MODEL=deepseek-flash-latest[1m]"],
        fw=False,
    )
    assert result.returncode == 1
    assert "fw" in result.stdout
    assert commands == {}


def test_no_engines_or_models_keep_todays_defaults(tmp_path):
    result, commands = run_layout(tmp_path, [])
    assert result.returncode == 0, result.stdout + result.stderr
    assert commands["coder"]["LOOP_ENGINE"] == "claude"
    assert commands["coder"]["LOOP_MODEL"] == "claude-opus-5-5"
    assert commands["reviewer"]["LOOP_ENGINE"] == "claude"
    assert commands["reviewer"]["LOOP_MODEL"] == "claude-sonnet-5-5"


def test_empty_fields_on_claude_give_the_defaults(tmp_path):
    result, commands = run_layout(
        tmp_path,
        [
            "CODER_ENGINE=claude",
            "CODER_MODEL=",
            "REVIEWER_ENGINE=claude",
            "REVIEWER_MODEL=",
        ],
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert commands["coder"]["LOOP_MODEL"] == "claude-opus-5-5"
    assert commands["reviewer"]["LOOP_MODEL"] == "claude-sonnet-5-5"


def test_environment_overrides_loop_toml_for_one_start(tmp_path):
    result, commands = run_layout(
        tmp_path,
        [
            "CODER_ENGINE=claude",
            "CODER_MODEL=claude-opus-5-5",
            "REVIEWER_ENGINE=claude",
            "REVIEWER_MODEL=claude-sonnet-5-5",
        ],
        {
            "CODER_ENGINE": "fw",
            "CODER_MODEL": "kimi-latest",
            "REVIEWER_ENGINE": "fw",
            "REVIEWER_MODEL": "deepseek-flash-latest[1m]",
        },
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert commands["coder"]["LOOP_ENGINE"] == "fw"
    assert commands["coder"]["LOOP_MODEL"] == "kimi-latest"
    assert commands["reviewer"]["LOOP_ENGINE"] == "fw"
    assert commands["reviewer"]["LOOP_MODEL"] == "deepseek-flash-latest[1m]"
    assert "(fw)" in result.stdout


def test_engine_override_drops_the_model_of_the_other_engine(tmp_path):
    """A model in loop.toml belongs to the engine in loop.toml. An override
    to claude does not hand a Fireworks model to Claude Code."""
    result, commands = run_layout(
        tmp_path,
        ["REVIEWER_ENGINE=fw", "REVIEWER_MODEL=deepseek-flash-latest[1m]"],
        {"REVIEWER_ENGINE": "claude"},
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert commands["reviewer"]["LOOP_ENGINE"] == "claude"
    assert commands["reviewer"]["LOOP_MODEL"] == "claude-sonnet-5-5"


@pytest.mark.parametrize("coder_engine", ["claude", "codex", "agy"])
@pytest.mark.parametrize("reviewer_engine", ["claude", "codex", "agy"])
def test_codex_and_agy_work_for_both_roles(tmp_path, coder_engine, reviewer_engine):
    result, commands = run_layout(
        tmp_path,
        [f"CODER_ENGINE={coder_engine}", f"REVIEWER_ENGINE={reviewer_engine}"],
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert commands["coder"]["LOOP_ENGINE"] == coder_engine
    assert commands["reviewer"]["LOOP_ENGINE"] == reviewer_engine


@pytest.mark.parametrize("role", ["CODER", "REVIEWER"])
def test_agy_missing_from_path_exits_1(tmp_path, role):
    result, commands = run_layout(tmp_path, [f"{role}_ENGINE=agy"], agy=False)
    assert result.returncode == 1
    assert "agy" in result.stdout
    assert commands == {}


def test_unknown_engine_is_not_allowed_for_the_coder(tmp_path):
    result, commands = run_layout(tmp_path, ["CODER_ENGINE=gemini"])
    assert result.returncode == 1
    assert (
        "loop.toml: coder.engine: must be claude, codex, fw, agy or freehand (got: gemini)"
        in result.stderr
    )
    assert "is not valid" in result.stdout
    assert commands == {}
    assert operation_records(tmp_path) == []


def test_an_engine_override_is_still_checked(tmp_path):
    result, commands = run_layout(tmp_path, [], {"CODER_ENGINE": "gemini"})
    assert result.returncode == 1
    assert (
        "CODER_ENGINE must be one of: claude codex fw agy freehand (got: gemini)"
        in result.stdout
    )
    assert commands == {}


@pytest.mark.parametrize("role", ["CODER", "REVIEWER"])
def test_freehand_gets_engine_and_model_from_loop_toml(tmp_path, role):
    result, commands = run_layout(
        tmp_path, [f"{role}_ENGINE=freehand", f"{role}_MODEL=gpt-6.2-sol"]
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert commands[role.lower()]["LOOP_ENGINE"] == "freehand"
    assert commands[role.lower()]["LOOP_MODEL"] == "gpt-6.2-sol"


@pytest.mark.parametrize("role", ["CODER", "REVIEWER"])
def test_freehand_missing_from_path_exits_1(tmp_path, role):
    result, commands = run_layout(
        tmp_path,
        [f"{role}_ENGINE=freehand", f"{role}_MODEL=claude-opus-5-5"],
        freehand=False,
    )
    assert result.returncode == 1
    assert (
        f"ERROR: {role}_ENGINE=freehand, but freehand is not on PATH" in result.stdout
    )
    assert commands == {}


@pytest.mark.parametrize("role", ["CODER", "REVIEWER"])
def test_freehand_with_an_empty_model_exits_1(tmp_path, role):
    result, commands = run_layout(
        tmp_path, [f"{role}_ENGINE=freehand", f"{role}_MODEL="]
    )
    assert result.returncode == 1
    table = role.lower()
    assert (
        f"loop.toml: {table}.model: must be set when engine is freehand"
        in result.stderr
    )
    assert commands == {}
    assert operation_records(tmp_path) == []


def test_summary_names_both_engines(tmp_path):
    result, _ = run_layout(
        tmp_path,
        ["CODER_ENGINE=fw", "CODER_MODEL=deepseek-flash-latest[1m]"],
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Bob: p0 (fw)" in result.stdout
    assert "(claude)" in result.stdout
