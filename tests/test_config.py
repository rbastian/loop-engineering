"""loop.config: read and check .loop/loop.toml from the package (lpe-7zg.1)."""

import io
import json
import os
import shlex
import subprocess
import sys
import tempfile
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace

import pytest
from hypothesis import assume, given
from hypothesis import strategies as st

from loop import config

DEFAULTS = {
    "project.primary": "/work/project",
    "project.bead_prefix": "lpe",
    "project.human": "Rob Bastian",
    "ship.github_account": "rbastian",
    "coder.name": "Ralph",
    "coder.engine": "claude",
    "coder.model": "claude-opus-5-5",
    "coder.worktree": "/work/project-ralph",
    "reviewer.name": "Alice",
    "reviewer.engine": "codex",
    "reviewer.model": "gpt-5.5",
    "reviewer.worktree": "/work/project-alice",
}

SHELL_NAMES = [
    "PRIMARY",
    "BEAD_PREFIX",
    "HUMAN",
    "GITHUB_ACCOUNT",
    "CODER",
    "CODER_ENGINE",
    "CODER_MODEL",
    "CODER_WORKTREE",
    "REVIEWER",
    "REVIEWER_ENGINE",
    "REVIEWER_MODEL",
    "REVIEWER_WORKTREE",
]

ENGINES = ("claude", "codex", "fw", "agy", "freehand")


def toml_string(value: str) -> str:
    """VALUE as a TOML basic string. JSON's escapes are TOML's, but TOML also
    escapes DEL and takes other characters as they are."""
    return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007f")


def toml_text(values: dict[str, str | None]) -> str:
    """The text of a loop.toml: DEFAULTS with VALUES on top. None drops a key."""
    tables: dict[str, list[str]] = {}
    for path, value in {**DEFAULTS, **values}.items():
        table, key = path.split(".")
        lines = tables.setdefault(table, [])
        if value is not None:
            lines.append(f"{key} = {toml_string(value)}")
    return "\n".join(f"[{t}]\n" + "\n".join(ls) + "\n" for t, ls in tables.items())


def run(path: Path, *args: str) -> SimpleNamespace:
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = config.main(["--file", str(path), *args])
    return SimpleNamespace(
        returncode=code, stdout=out.getvalue(), stderr=err.getvalue()
    )


def errors_of(values: dict[str, str | None]) -> list[str]:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "loop.toml"
        path.write_text(toml_text(values))
        try:
            config.load(path)
        except config.ConfigError as error:
            return error.errors
    return []


def export_of(values: dict[str, str | None]) -> SimpleNamespace:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "loop.toml"
        path.write_text(toml_text(values))
        return run(path, "export")


# --- harness_version ----------------------------------------------------------


def test_harness_version_defaults_to_empty(tmp_path):
    path = tmp_path / "loop.toml"
    path.write_text(toml_text({}))
    assert config.load(path)["project"]["harness_version"] == ""
    assert run(path, "get", "project.harness_version").stdout == "\n"


def test_harness_version_is_read_and_not_exported(tmp_path):
    path = tmp_path / "loop.toml"
    path.write_text(toml_text({"project.harness_version": "2.0.0"}))
    assert run(path, "get", "project.harness_version").stdout == "2.0.0\n"
    assert list(config.SHELL_NAMES) == SHELL_NAMES
    assert "2.0.0" not in run(path, "export").stdout


def test_harness_version_rejects_a_placeholder_before_whitespace():
    assert errors_of({"project.harness_version": "{{ version }}"}) == [
        (
            "loop.toml: project.harness_version: contains a template placeholder"
            " (got: {{ version }})"
        )
    ]


def test_harness_version_rejects_a_non_string(tmp_path):
    path = tmp_path / "loop.toml"
    path.write_text(toml_text({}).replace("[ship]", "harness_version = 2\n\n[ship]"))
    assert run(path, "check").stderr == (
        "loop.toml: project.harness_version: must be a string (got: 2)\n"
    )


@given(st.text().filter(lambda v: "{{" not in v))
def test_harness_version_is_valid_iff_it_has_no_whitespace(value):
    errors = errors_of({"project.harness_version": value})
    if any(c.isspace() for c in value):
        assert errors == [
            (
                "loop.toml: project.harness_version: must not contain whitespace"
                f" (got: {value})"
            )
        ]
    else:
        assert errors == []


@given(st.text(), st.text())
def test_harness_version_with_a_placeholder_is_always_rejected(before, after):
    value = before + "{{" + after
    assert errors_of({"project.harness_version": value}) == [
        (
            "loop.toml: project.harness_version: contains a template placeholder"
            f" (got: {value})"
        )
    ]


# --- properties of the rest of the schema -------------------------------------

# A value that passes its own checks: no "{{", not blank.
plain = st.text(min_size=1).filter(lambda v: "{{" not in v and v.strip())


@st.composite
def valid_values(draw) -> dict[str, str]:
    primary, coder_tree, reviewer_tree = draw(
        st.lists(plain.map(lambda v: "/" + v), min_size=3, max_size=3, unique=True)
    )
    normed = {os.path.normpath(p) for p in (primary, coder_tree, reviewer_tree)}
    assume(len(normed) == 3)
    coder, reviewer = draw(st.lists(plain, min_size=2, max_size=2, unique=True))
    values = {
        "project.primary": primary,
        "project.bead_prefix": draw(plain),
        "project.human": draw(plain),
        "ship.github_account": draw(plain),
        "coder.name": coder,
        "coder.engine": draw(st.sampled_from(ENGINES)),
        "coder.model": draw(plain),
        "coder.worktree": coder_tree,
        "reviewer.name": reviewer,
        "reviewer.engine": draw(st.sampled_from(ENGINES)),
        "reviewer.model": draw(plain),
        "reviewer.worktree": reviewer_tree,
    }
    return values


@given(valid_values())
def test_export_round_trips_all_twelve_shell_names(values):
    result = export_of(values)
    assert result.returncode == 0, result.stderr
    pairs = [token.split("=", 1) for token in shlex.split(result.stdout)]
    assert [name for name, _ in pairs] == SHELL_NAMES
    exported = dict(pairs)
    for name, path in config.SHELL_NAMES.items():
        assert exported[name] == values[path]


NAME_KEYS = (
    "project.bead_prefix",
    "project.human",
    "ship.github_account",
    "coder.name",
    "reviewer.name",
)


@given(st.sampled_from(NAME_KEYS), st.text(alphabet=" \t\n\r\f\v"))
def test_an_empty_name_is_rejected(key, blank):
    assert f"loop.toml: {key}: must not be empty" in errors_of({key: blank})


@given(st.text().filter(lambda v: "{{" not in v))
def test_an_unknown_ship_mode_is_rejected(mode):
    assert "loop.toml: ship.mode: unknown key" in errors_of({"ship.mode": mode})


# --- finding the project ------------------------------------------------------


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout


@pytest.fixture
def repo(tmp_path) -> Path:
    primary = tmp_path / "primary"
    primary.mkdir()
    git(primary, "init", "-q", "-b", "main")
    git(primary, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q",
        "--allow-empty", "-m", "init")  # fmt: skip
    return primary.resolve()


def test_find_project_dir_from_the_primary_checkout(repo):
    (repo / "sub").mkdir()
    assert config.find_project_dir(repo) == repo
    assert config.find_project_dir(repo / "sub") == repo


def test_find_project_dir_from_a_worktree(repo, tmp_path):
    worktree = tmp_path / "primary-ralph"
    git(repo, "worktree", "add", "-q", str(worktree))
    assert config.find_project_dir(worktree) == repo


def test_find_project_dir_from_a_file(repo):
    file = repo / "README"
    file.write_text("x")
    assert config.find_project_dir(file) == repo


def test_find_project_dir_defaults_to_the_current_directory(repo, monkeypatch):
    monkeypatch.chdir(repo)
    assert config.find_project_dir() == repo
    assert config.config_path() == repo / ".loop" / "loop.toml"


def test_find_project_dir_outside_a_repo_raises(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    with pytest.raises(FileNotFoundError, match="git"):
        config.find_project_dir(tmp_path)


def test_find_project_dir_of_a_missing_path_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        config.find_project_dir(tmp_path / "missing")


def test_find_project_dir_without_git_raises(repo, monkeypatch):
    monkeypatch.setenv("PATH", "/nonexistent")
    with pytest.raises(FileNotFoundError, match="git"):
        config.find_project_dir(repo)


def test_config_path_of_a_project(tmp_path):
    assert config.config_path(tmp_path) == tmp_path / ".loop" / "loop.toml"


def test_load_defaults_to_the_projects_loop_toml(repo, monkeypatch):
    (repo / ".loop").mkdir()
    (repo / ".loop" / "loop.toml").write_text(toml_text({}))
    monkeypatch.chdir(repo)
    assert config.load()["coder"]["name"] == "Ralph"


def test_main_reads_the_projects_loop_toml_by_default(repo, monkeypatch, capsys):
    (repo / ".loop").mkdir()
    (repo / ".loop" / "loop.toml").write_text(toml_text({}))
    monkeypatch.chdir(repo)
    assert config.main(["get", "coder.name"]) == 0
    assert capsys.readouterr().out == "Ralph\n"


def test_main_outside_a_repo_exits_1_with_an_error(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    assert config.main(["check"]) == 1
    err = capsys.readouterr().err
    assert err.startswith("ERROR: ")
    assert "Traceback" not in err


def test_main_with_file_works_outside_a_repo(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    path = tmp_path / "x.toml"
    path.write_text(toml_text({}))
    assert run(path, "check").returncode == 0
    # --file after the subcommand as well.
    assert config.main(["check", "--file", str(path)]) == 0


def test_loop_config_command_line(tmp_path):
    path = tmp_path / "loop.toml"
    path.write_text(toml_text({}))
    ok = subprocess.run(
        [sys.executable, "-m", "loop.cli", "config", "--file", str(path), "check"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert (ok.returncode, ok.stdout, ok.stderr) == (0, "", "")
    outside = subprocess.run(
        [sys.executable, "-m", "loop.cli", "config", "check"],
        cwd=tmp_path,
        env={"PATH": "/usr/bin:/bin", "GIT_CEILING_DIRECTORIES": str(tmp_path)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert outside.returncode == 1
    assert outside.stderr.startswith("ERROR: ")
    assert "Traceback" not in outside.stderr
