"""The review-bead skill and its cold-reader agent (lpe-3or.7).

The source lives in skills/review-bead/. bootstrap.sh and update.sh copy it
into the project's .claude/, and write the coder's model into the agent's
frontmatter when the coder runs on claude. A commit under skills/review-bead/
counts as harness drift.
"""

import re
import subprocess
from pathlib import Path

import pytest
from _loop_toml import write_loop_toml
from test_bootstrap_interactive import run_bootstrap
from test_harness_drift import ONE_BEHIND, loop_project, run_layout, run_loop
from test_update import (
    commit_all,
    git,
    loop_toml_values,
    make_clone,
    make_project,
    run_update,
)

ROOT = Path(__file__).parents[2]
SOURCE = ROOT / "skills/review-bead"
SKILL = SOURCE / "SKILL.md"
AGENT = SOURCE / "agents/cold-reader.md"
PLACEHOLDER = "{{CODER_MODEL}}"
INSTALLED_SKILL = ".claude/skills/review-bead/SKILL.md"
INSTALLED_AGENT = ".claude/agents/cold-reader.md"


def frontmatter(text: str) -> list[str]:
    assert text.startswith("---\n")
    return text[4 : text.index("\n---\n", 4)].splitlines()


def model_lines(text: str) -> list[str]:
    return [line for line in frontmatter(text) if line.startswith("model:")]


# Criterion 1: the ported source.


def test_source_files_exist_with_frontmatter():
    assert frontmatter(SKILL.read_text())[0] == "name: review-bead"
    assert frontmatter(AGENT.read_text())[0] == "name: cold-reader"


def test_source_agent_holds_the_model_placeholder():
    assert model_lines(AGENT.read_text()) == [f"model: {PLACEHOLDER}"]


@pytest.mark.parametrize("path", [SKILL, AGENT])
def test_source_is_generic(path):
    text = path.read_text()
    assert "types.py" not in text
    assert "base model" not in text
    assert "Ralph" not in text
    assert "combat" not in text
    assert "CODER_MODEL` in `.loop/project.md" not in text
    assert ".loop/loop.toml" in text


def test_skill_reads_the_coder_from_loop_toml_and_keeps_the_rules():
    text = SKILL.read_text()
    assert "coder.name" in text
    assert "coder.model" in text
    # The fallback when the agent is not available.
    assert "not available" in text
    # It assigns only after the person agrees.
    assert "When the person agrees" in text
    # A cold read on another model says so in the note.
    assert "different model" in text


# Criteria 2 and 3: bootstrap.sh installs the files.


def bootstrap(tmp_path: Path, engine: str, model: str) -> Path:
    project = tmp_path / "proj"
    stubs = () if engine == "claude" else (engine,)
    result = run_bootstrap(
        tmp_path,
        project,
        {"LOOP_CODER_ENGINE": engine, "LOOP_CODER_MODEL": model},
        extra_stubs=stubs,
    )
    assert f"wrote {INSTALLED_SKILL}" in result.stdout
    assert f"wrote {INSTALLED_AGENT}" in result.stdout
    return project


def test_bootstrap_installs_the_model_of_a_claude_coder(tmp_path):
    project = bootstrap(tmp_path, "claude", "claude-opus-5-5")
    assert (project / INSTALLED_SKILL).read_bytes() == SKILL.read_bytes()
    agent = (project / INSTALLED_AGENT).read_text()
    assert model_lines(agent) == ["model: claude-opus-5-5"]
    assert agent == AGENT.read_text().replace(PLACEHOLDER, "claude-opus-5-5")


@pytest.mark.parametrize(
    ("engine", "model"),
    [("codex", ""), ("agy", "gemini-4-neon-high"), ("fw", "deepseek[1m]")],
)
def test_bootstrap_writes_no_model_for_another_engine(tmp_path, engine, model):
    project = bootstrap(tmp_path, engine, model)
    agent = (project / INSTALLED_AGENT).read_text()
    assert model_lines(agent) == []
    assert PLACEHOLDER not in agent
    assert "tools: Bash, Read" in frontmatter(agent)


def test_bootstrap_writes_no_model_for_claude_on_its_default(tmp_path):
    project = bootstrap(tmp_path, "claude", "")
    agent = (project / INSTALLED_AGENT).read_text()
    assert model_lines(agent) == []
    assert PLACEHOLDER not in agent


def test_the_installed_files_are_not_ignored(tmp_path):
    project = bootstrap(tmp_path, "claude", "claude-opus-5-5")
    result = subprocess.run(
        ["git", "-C", str(project), "check-ignore", INSTALLED_SKILL, INSTALLED_AGENT],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1, result.stdout


# Criterion 4: update.sh replaces the files and rewrites the model line.


def test_update_replaces_both_files_and_rewrites_the_model(tmp_path):
    clone = make_clone(tmp_path)
    project = make_project(tmp_path, clone)
    toml = project / ".loop/loop.toml"
    write_loop_toml(toml, {**loop_toml_values(project), "coder.model": "old-model"})
    (project / ".claude/skills/review-bead").mkdir(parents=True)
    (project / ".claude/agents").mkdir(parents=True)
    (project / INSTALLED_SKILL).write_text("stale skill\n")
    (project / INSTALLED_AGENT).write_text("---\nmodel: old-model\n---\nstale\n")
    commit_all(project, "an older install")

    write_loop_toml(toml, {**loop_toml_values(project), "coder.model": "new-model"})
    result = run_update(tmp_path, clone, project)

    assert result.returncode == 0, result.stdout + result.stderr
    source = clone / "skills/review-bead"
    assert (project / INSTALLED_SKILL).read_bytes() == (
        source / "SKILL.md"
    ).read_bytes()
    agent = (project / INSTALLED_AGENT).read_text()
    assert agent == (source / "agents/cold-reader.md").read_text().replace(
        PLACEHOLDER, "new-model"
    )
    assert f"wrote {INSTALLED_SKILL}" in result.stdout
    assert f"wrote {INSTALLED_AGENT}" in result.stdout
    # The diff of the tracked files shows the change; nothing is committed.
    assert "+model: new-model" in result.stdout
    assert git(project, "status", "--short", "--", ".claude") != ""


def test_update_removes_the_model_line_when_the_coder_leaves_claude(tmp_path):
    clone = make_clone(tmp_path)
    project = make_project(tmp_path, clone)
    toml = project / ".loop/loop.toml"
    write_loop_toml(toml, {**loop_toml_values(project), "coder.model": "m1"})
    assert run_update(tmp_path, clone, project).returncode == 0
    assert model_lines((project / INSTALLED_AGENT).read_text()) == ["model: m1"]

    write_loop_toml(toml, {**loop_toml_values(project), "coder.engine": "codex"})
    result = run_update(tmp_path, clone, project)

    assert result.returncode == 0, result.stdout + result.stderr
    agent = (project / INSTALLED_AGENT).read_text()
    assert model_lines(agent) == []
    assert PLACEHOLDER not in agent


def test_update_needs_the_source_in_the_clone(tmp_path):
    clone = make_clone(tmp_path)
    project = make_project(tmp_path, clone)
    (clone / "skills/review-bead/agents/cold-reader.md").unlink()
    commit_all(clone, "no agent")
    result = run_update(tmp_path, clone, project)
    assert result.returncode == 1
    assert "skills/review-bead/agents/cold-reader.md not found" in result.stdout
    assert not (project / ".claude").exists()


# Criterion 5: a commit under skills/review-bead/ is drift.


@pytest.mark.parametrize("rel", ["SKILL.md", "agents/cold-reader.md"])
def test_a_change_to_the_review_bead_source_is_drift(tmp_path, rel):
    clone, harness = loop_project(tmp_path)
    target = clone / "skills/review-bead" / rel
    target.write_text(target.read_text() + "\n")
    commit_all(clone, f"change {rel}")
    assert ONE_BEHIND in run_loop(tmp_path, harness).stdout
    assert ONE_BEHIND in run_layout(tmp_path, harness.parent).stdout


def test_a_change_to_the_source_is_drift_without_a_list(tmp_path):
    clone, harness = loop_project(tmp_path)
    (harness / "harness-files").unlink()
    target = clone / "skills/review-bead/SKILL.md"
    target.write_text(target.read_text() + "\n")
    commit_all(clone, "change SKILL.md")
    assert ONE_BEHIND in run_loop(tmp_path, harness).stdout


def test_other_skills_are_not_drift(tmp_path):
    clone, harness = loop_project(tmp_path)
    other = clone / "skills/dev-env-setup/SKILL.md"
    other.parent.mkdir(parents=True)
    other.write_text("not installed\n")
    commit_all(clone, "change another skill")
    assert "behind" not in run_loop(tmp_path, harness).stdout


# Criterion 6: the docs.


def test_docs_describe_the_skill_and_the_installed_files():
    setup = (ROOT / "skills/dev-env-setup/SKILL.md").read_text()
    assert INSTALLED_SKILL in setup
    assert INSTALLED_AGENT in setup
    loop_readme = (ROOT / "loop/README.md").read_text()
    assert re.search(r"review-bead", loop_readme)
    assert "before" in loop_readme[loop_readme.index("review-bead") :]
    assert "review-bead" in (ROOT / "README.md").read_text()
