"""loop.resources: the data files bundled in the package (lpe-7zg.1)."""

from pathlib import Path

import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from loop import resources

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "src" / "loop" / "data"

# The bundled review-bead files are the same bytes as their source in skills/.
BUNDLED = {
    "review-bead/SKILL.md": ROOT / "skills" / "review-bead" / "SKILL.md",
    "review-bead/agents/cold-reader.md": (
        ROOT / "skills" / "review-bead" / "agents" / "cold-reader.md"
    ),
}

# Every data file that the package bundles.
ALL_FILES = [
    "CODER.md",
    "REVIEWER.md",
    "interactive.template.md",
    "project.template.md",
    "prices.json",
    "review-bead/SKILL.md",
    "review-bead/agents/cold-reader.md",
]


@pytest.mark.parametrize("name", sorted(BUNDLED))
def test_a_bundled_copy_matches_its_source(name):
    with resources.as_path(name) as path:
        assert path.read_bytes() == BUNDLED[name].read_bytes()


@pytest.mark.parametrize("name", ALL_FILES)
def test_a_bundled_file_loads_and_is_not_empty(name):
    assert resources.read_text(name).strip()


def test_the_list_names_every_bundled_file():
    found = {
        path.relative_to(DATA).as_posix()
        for path in DATA.rglob("*")
        if path.is_file() and path.suffix in {".md", ".json"}
    }
    assert found == set(ALL_FILES)


def test_the_interactive_template_names_loop_toml():
    text = resources.read_text("interactive.template.md")
    assert "`ship.github_account` in `.loop/loop.toml`" in text
    assert "`GITHUB_ACCOUNT` in `.loop/project.md`" not in text


def test_the_project_template_has_how_to_verify_after_the_gate():
    text = resources.read_text("project.template.md")
    headings = [line for line in text.splitlines() if line.startswith("## ")]
    gate = headings.index("## Format commands and gate")
    assert headings[gate + 1] == "## How to verify"
    section = text.split("## How to verify", 1)[1].split("\n## ", 1)[0]
    for topic in ("PR worktree", "another machine", "Scripted check", "inspect"):
        assert topic in section


def test_as_path_yields_a_readable_file():
    with resources.as_path("review-bead/SKILL.md") as path:
        assert path.read_text(encoding="utf-8") == resources.read_text(
            "review-bead/SKILL.md"
        )


@pytest.mark.parametrize(
    ("name", "error"),
    [
        ("", ValueError),
        ("/etc/passwd", ValueError),
        ("../pyproject.toml", ValueError),
        ("review-bead/../../config.py", ValueError),
        ("missing.md", FileNotFoundError),
        ("review-bead", FileNotFoundError),
        ("review-bead/agents", FileNotFoundError),
    ],
)
def test_a_bad_path_raises(name, error):
    with pytest.raises(error):
        resources.read_text(name)
    with pytest.raises(error), resources.as_path(name):
        pass


REAL = ["prices.json", "CODER.md", "review-bead", "agents", "SKILL.md", "data"]
segment = st.one_of(st.sampled_from(["..", ".", "", *REAL]), st.text(max_size=8))
paths = st.one_of(
    st.text(),
    st.lists(segment, max_size=5).map("/".join),
    st.lists(segment, min_size=1, max_size=5).map(lambda s: "/" + "/".join(s)),
)


@given(paths)
@example("../../pyproject.toml")
@example("/Users")
@example("review-bead/agents/cold-reader.md")
@example("a\x00b")
def test_read_text_returns_only_files_inside_the_data_directory(name):
    try:
        text = resources.read_text(name)
    except (FileNotFoundError, ValueError):
        return
    assert name
    assert not name.startswith("/")
    assert ".." not in name.split("/")
    target = (DATA / name).resolve()
    assert target.is_relative_to(DATA.resolve())
    assert target.is_file()
    assert text == target.read_text(encoding="utf-8")
