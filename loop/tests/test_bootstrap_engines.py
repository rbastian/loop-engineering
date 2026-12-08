"""bootstrap.sh writes the engine and the model of each agent (lpe-6v6.3).

LOOP_CODER_ENGINE, LOOP_CODER_MODEL, LOOP_REVIEWER_ENGINE and
LOOP_REVIEWER_MODEL go into .loop/loop.toml. The coder runs on claude or fw,
the reviewer on claude, codex or fw. fw has no default model.
"""

import tomllib
from pathlib import Path

import pytest
from test_bootstrap_interactive import run_bootstrap

SKILL = Path(__file__).parents[2] / "skills/dev-env-setup/SKILL.md"


def roles(project: Path) -> dict:
    values = tomllib.loads((project / ".loop" / "loop.toml").read_text())
    return {role: values[role] for role in ("coder", "reviewer")}


def test_defaults_write_claude_and_empty_models(tmp_path):
    project = tmp_path / "proj"
    run_bootstrap(tmp_path, project)
    for role in roles(project).values():
        assert role["engine"] == "claude"
        assert role["model"] == ""


def test_fw_engines_and_models_go_into_loop_toml(tmp_path):
    project = tmp_path / "proj"
    run_bootstrap(
        tmp_path,
        project,
        {
            "LOOP_CODER_ENGINE": "fw",
            "LOOP_CODER_MODEL": "deepseek-flash-latest[1m]",
            "LOOP_REVIEWER_ENGINE": "fw",
            "LOOP_REVIEWER_MODEL": "kimi-latest",
        },
        extra_stubs=("fw",),
    )
    values = roles(project)
    assert values["coder"]["engine"] == "fw"
    assert values["coder"]["model"] == "deepseek-flash-latest[1m]"
    assert values["reviewer"]["engine"] == "fw"
    assert values["reviewer"]["model"] == "kimi-latest"


def test_codex_and_agy_engines_go_into_loop_toml(tmp_path):
    project = tmp_path / "proj"
    run_bootstrap(
        tmp_path,
        project,
        {
            "LOOP_CODER_ENGINE": "codex",
            "LOOP_CODER_MODEL": "",
            "LOOP_REVIEWER_ENGINE": "agy",
            "LOOP_REVIEWER_MODEL": "gemini-4-neon-high",
        },
        extra_stubs=("codex", "agy"),
    )
    values = roles(project)
    assert values["coder"]["engine"] == "codex"
    assert values["coder"]["model"] == ""
    assert values["reviewer"]["engine"] == "agy"
    assert values["reviewer"]["model"] == "gemini-4-neon-high"


def test_unknown_engine_for_the_coder_is_rejected(tmp_path):
    project = tmp_path / "proj"
    result = run_bootstrap(
        tmp_path,
        project,
        {"LOOP_CODER_ENGINE": "gemini"},
        check=False,
    )
    assert result.returncode == 1
    assert "LOOP_CODER_ENGINE" in result.stdout
    assert not (project / ".loop" / "project.md").exists()
    assert not (project / ".loop" / "loop.toml").exists()


def test_agy_is_a_required_tool_when_an_agent_uses_it(tmp_path):
    project = tmp_path / "proj"
    result = run_bootstrap(
        tmp_path,
        project,
        {"LOOP_REVIEWER_ENGINE": "agy"},
        check=False,
    )
    assert result.returncode == 1
    assert "agy not found" in result.stdout


@pytest.mark.parametrize("role", ["CODER", "REVIEWER"])
def test_fw_with_an_empty_model_is_rejected(tmp_path, role):
    project = tmp_path / "proj"
    result = run_bootstrap(
        tmp_path,
        project,
        {f"LOOP_{role}_ENGINE": "fw"},
        check=False,
        extra_stubs=("fw",),
    )
    assert result.returncode == 1
    assert f"LOOP_{role}_MODEL" in result.stdout
    assert not (project / ".loop" / "project.md").exists()


def test_fw_is_a_required_tool_when_an_agent_uses_it(tmp_path):
    project = tmp_path / "proj"
    result = run_bootstrap(
        tmp_path,
        project,
        {"LOOP_REVIEWER_ENGINE": "fw", "LOOP_REVIEWER_MODEL": "kimi-latest"},
        check=False,
    )
    assert result.returncode == 1
    assert "fw not found" in result.stdout


def test_freehand_engines_and_models_go_into_loop_toml(tmp_path):
    project = tmp_path / "proj"
    run_bootstrap(
        tmp_path,
        project,
        {
            "LOOP_CODER_ENGINE": "freehand",
            "LOOP_CODER_MODEL": "claude-opus-5-5",
            "LOOP_REVIEWER_ENGINE": "freehand",
            "LOOP_REVIEWER_MODEL": "gemini-4-neon",
        },
        extra_stubs=("freehand",),
    )
    values = roles(project)
    assert values["coder"]["engine"] == "freehand"
    assert values["coder"]["model"] == "claude-opus-5-5"
    assert values["reviewer"]["engine"] == "freehand"
    assert values["reviewer"]["model"] == "gemini-4-neon"


@pytest.mark.parametrize("role", ["CODER", "REVIEWER"])
def test_freehand_with_an_empty_model_is_rejected(tmp_path, role):
    project = tmp_path / "proj"
    result = run_bootstrap(
        tmp_path,
        project,
        {f"LOOP_{role}_ENGINE": "freehand"},
        check=False,
        extra_stubs=("freehand",),
    )
    assert result.returncode == 1
    assert (
        f"ERROR: LOOP_{role}_ENGINE=freehand needs LOOP_{role}_MODEL, "
        "for example claude-opus-5-5"
    ) in result.stdout
    assert not (project / ".loop" / "project.md").exists()


def test_a_model_with_shell_or_sed_characters_is_rejected(tmp_path):
    project = tmp_path / "proj"
    result = run_bootstrap(
        tmp_path,
        project,
        {"LOOP_CODER_ENGINE": "fw", "LOOP_CODER_MODEL": "a#b'c"},
        check=False,
        extra_stubs=("fw",),
    )
    assert result.returncode == 1
    assert "LOOP_CODER_MODEL" in result.stdout


def test_skill_asks_the_engine_of_each_agent():
    text = SKILL.read_text()
    assert "The coder's engine" in text
    assert "The reviewer's engine" in text
    assert "If `fw` is on `PATH`, offer `fw`." in text
    assert "deepseek-flash-latest[1m]" in text
    assert "For a reviewer on `fw`, suggest `glm-fast-latest[1m]`." in text
    assert "If `freehand` is on `PATH`, offer `freehand`." in text
    for var in (
        "LOOP_CODER_ENGINE",
        "LOOP_CODER_MODEL",
        "LOOP_REVIEWER_ENGINE",
        "LOOP_REVIEWER_MODEL",
    ):
        assert var in text
