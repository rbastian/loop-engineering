"""The review-bead skill and its cold-reader agent (lpe-3or.7).

The source lives in skills/review-bead/, and src/loop/data/review-bead/ bundles
the same files. loop init copies them into the project's .claude/, and writes
the coder's model into the agent's frontmatter when the coder runs on claude.
"""

from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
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


# Criterion 6: the docs.


def test_docs_describe_the_skill_and_the_installed_files():
    setup = (ROOT / "skills/dev-env-setup/SKILL.md").read_text()
    assert INSTALLED_SKILL in setup
    assert INSTALLED_AGENT in setup
    loop_readme = (ROOT / "docs/loop.md").read_text()
    assert "review-bead" in loop_readme
    assert "before" in loop_readme[loop_readme.index("review-bead") :]
    assert "review-bead" in (ROOT / "README.md").read_text()
