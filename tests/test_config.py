"""loop.config: read and check .loop/loop.toml from the package (lpe-7zg.1)."""

import io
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

from ._loop_toml import toml_text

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

ENGINES = config.ALLOWED["coder.engine"]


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


def test_main_names_an_unknown_key_of_the_default_file(repo, monkeypatch, capsys):
    (repo / ".loop").mkdir()
    (repo / ".loop" / "loop.toml").write_text(toml_text({}))
    monkeypatch.chdir(repo)
    assert config.main(["get", "coder.nope"]) == 1
    assert capsys.readouterr().err == "loop.toml: coder.nope: unknown key\n"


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


# --- validation and the subcommands (from loop/tests/test_config.py) ---------

VALID = """\
[project]
primary = "/work/project"
bead_prefix = "lpe"
human = "Rob Bastian"

[ship]
github_account = "rbastian"

[coder]
name = "Ralph"
engine = "claude"
model = "claude-opus-5-5"
worktree = "/work/project-ralph"

[reviewer]
name = "Alice"
engine = "codex"
model = "gpt-5.5"
worktree = "/work/project-alice"
"""

MINIMAL = """\
[project]
primary = "/work/project"
bead_prefix = "lpe"
human = "Rob Bastian"

[ship]
github_account = "rbastian"

[coder]
name = "Ralph"
worktree = "/work/project-ralph"

[reviewer]
name = "Alice"
worktree = "/work/project-alice"
"""


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "loop.toml"
    path.write_text(text)
    return path


def errors_for(tmp_path: Path, text: str) -> list[str]:
    with pytest.raises(config.ConfigError) as info:
        config.load(write(tmp_path, text))
    return info.value.errors


# Criterion 2: each validation rule, with the key path in each error.


def test_a_valid_file_has_no_errors(tmp_path):
    config.load(write(tmp_path, VALID))
    config.load(write(tmp_path, MINIMAL))


def test_unknown_table(tmp_path):
    errors = errors_for(tmp_path, VALID + '\n[extra]\nx = "1"\n')
    assert errors == ["loop.toml: extra: unknown table"]


def test_unknown_key(tmp_path):
    text = VALID.replace('name = "Ralph"', 'name = "Ralph"\nalias = "R"')
    assert errors_for(tmp_path, text) == ["loop.toml: coder.alias: unknown key"]


@pytest.mark.parametrize(
    "line, path",
    [
        ('primary = "/work/project"', "project.primary"),
        ('bead_prefix = "lpe"', "project.bead_prefix"),
        ('human = "Rob Bastian"', "project.human"),
        ('github_account = "rbastian"', "ship.github_account"),
        ('name = "Ralph"', "coder.name"),
        ('worktree = "/work/project-ralph"', "coder.worktree"),
        ('name = "Alice"', "reviewer.name"),
        ('worktree = "/work/project-alice"', "reviewer.worktree"),
    ],
)
def test_missing_required_key(tmp_path, line, path):
    errors = errors_for(tmp_path, VALID.replace(line + "\n", ""))
    assert f"loop.toml: {path}: missing required key" in errors


def test_missing_table_reports_its_required_keys(tmp_path):
    text = VALID.split("[reviewer]")[0]
    errors = errors_for(tmp_path, text)
    assert errors == [
        "loop.toml: reviewer.name: missing required key",
        "loop.toml: reviewer.worktree: missing required key",
    ]


def test_coder_engine_outside_allowed_values(tmp_path):
    text = VALID.replace('engine = "claude"', 'engine = "gemini"')
    assert errors_for(tmp_path, text) == [
        "loop.toml: coder.engine: must be claude, codex, fw, agy or freehand (got: gemini)"
    ]


def test_reviewer_engine_outside_allowed_values(tmp_path):
    text = VALID.replace('engine = "codex"', 'engine = "gemini"')
    assert errors_for(tmp_path, text) == [
        "loop.toml: reviewer.engine: must be claude, codex, fw, agy or freehand (got: gemini)"
    ]


@pytest.mark.parametrize("coder_engine", ["claude", "codex", "agy"])
@pytest.mark.parametrize("reviewer_engine", ["claude", "codex", "agy"])
def test_any_engine_combination_is_valid(tmp_path, coder_engine, reviewer_engine):
    head, reviewer = VALID.split("[reviewer]")
    text = (
        head.replace('engine = "claude"', f'engine = "{coder_engine}"')
        + "[reviewer]"
        + reviewer.replace('engine = "codex"', f'engine = "{reviewer_engine}"')
    )
    loaded = config.load(write(tmp_path, text))
    assert loaded["coder"]["engine"] == coder_engine
    assert loaded["reviewer"]["engine"] == reviewer_engine


@pytest.mark.parametrize("mode", ['"pr"', '"local"', "1", "true"])
def test_ship_mode_is_an_unknown_key(tmp_path, mode):
    text = VALID.replace("[ship]\n", f"[ship]\nmode = {mode}\n")
    assert errors_for(tmp_path, text) == ["loop.toml: ship.mode: unknown key"]


def test_template_placeholder(tmp_path):
    text = VALID.replace('"lpe"', '"{{BEAD_PREFIX}}"')
    assert errors_for(tmp_path, text) == [
        (
            "loop.toml: project.bead_prefix: contains a template placeholder "
            "(got: {{BEAD_PREFIX}})"
        )
    ]


@pytest.mark.parametrize("model", ['model = ""', None])
def test_fw_engine_needs_a_model(tmp_path, model):
    text = VALID.replace('engine = "claude"', 'engine = "fw"')
    old = 'model = "claude-opus-5-5"'
    text = text.replace(old, model) if model else text.replace(old + "\n", "")
    assert errors_for(tmp_path, text) == [
        "loop.toml: coder.model: must be set when engine is fw"
    ]


@pytest.mark.parametrize("model", ['model = ""', None])
def test_freehand_engine_needs_a_model(tmp_path, model):
    text = VALID.replace('engine = "claude"', 'engine = "freehand"')
    old = 'model = "claude-opus-5-5"'
    text = text.replace(old, model) if model else text.replace(old + "\n", "")
    assert errors_for(tmp_path, text) == [
        "loop.toml: coder.model: must be set when engine is freehand"
    ]


def test_freehand_is_allowed_for_both_roles(tmp_path):
    text = VALID.replace('engine = "claude"', 'engine = "freehand"').replace(
        'engine = "codex"', 'engine = "freehand"'
    )
    loaded = config.load(write(tmp_path, text))
    assert loaded["coder"]["engine"] == "freehand"
    assert loaded["reviewer"]["engine"] == "freehand"


@pytest.mark.parametrize(
    "old, path",
    [
        ('"/work/project"', "project.primary"),
        ('"/work/project-ralph"', "coder.worktree"),
        ('"/work/project-alice"', "reviewer.worktree"),
    ],
)
def test_relative_path(tmp_path, old, path):
    text = VALID.replace(old, '"work/x"')
    assert errors_for(tmp_path, text) == [
        f"loop.toml: {path}: must be an absolute path (got: work/x)"
    ]


def test_coder_and_reviewer_names_must_differ(tmp_path):
    text = VALID.replace('name = "Alice"', 'name = "Ralph"')
    assert errors_for(tmp_path, text) == [
        "loop.toml: reviewer.name: must differ from coder.name (got: Ralph)"
    ]


@pytest.mark.parametrize(
    "old, new, path",
    [
        ('bead_prefix = "lpe"', 'bead_prefix = ""', "project.bead_prefix"),
        ('human = "Rob Bastian"', 'human = " \\t"', "project.human"),
        ('github_account = "rbastian"', 'github_account = ""', "ship.github_account"),
        (
            'github_account = "rbastian"',
            'github_account = " "',
            "ship.github_account",
        ),
        ('name = "Ralph"', 'name = ""', "coder.name"),
        ('name = "Alice"', 'name = "  "', "reviewer.name"),
    ],
)
def test_an_empty_name(tmp_path, old, new, path):
    text = VALID.replace(old, new)
    assert errors_for(tmp_path, text) == [f"loop.toml: {path}: must not be empty"]


def test_two_empty_names_do_not_also_have_to_differ(tmp_path):
    text = VALID.replace('name = "Ralph"', 'name = ""').replace(
        'name = "Alice"', 'name = ""'
    )
    assert errors_for(tmp_path, text) == [
        "loop.toml: coder.name: must not be empty",
        "loop.toml: reviewer.name: must not be empty",
    ]


def test_a_name_is_not_stripped(tmp_path):
    text = VALID.replace('name = "Ralph"', 'name = " Ralph "')
    assert config.load(write(tmp_path, text))["coder"]["name"] == " Ralph "


def test_three_equal_paths_give_each_pair_in_order(tmp_path):
    text = VALID.replace('"/work/project-ralph"', '"/work/project/"').replace(
        '"/work/project-alice"', '"/work/project"'
    )
    assert errors_for(tmp_path, text) == [
        (
            "loop.toml: coder.worktree: must differ from project.primary"
            " (got: /work/project/)"
        ),
        (
            "loop.toml: reviewer.worktree: must differ from project.primary"
            " (got: /work/project)"
        ),
        (
            "loop.toml: reviewer.worktree: must differ from coder.worktree"
            " (got: /work/project)"
        ),
    ]


def test_equal_worktrees_are_reported_after_the_present_checks(tmp_path):
    text = VALID.replace('"/work/project-alice"', '"/work/project-ralph/"').replace(
        'name = "Alice"', 'name = "Ralph"'
    )
    assert errors_for(tmp_path, text) == [
        "loop.toml: reviewer.name: must differ from coder.name (got: Ralph)",
        (
            "loop.toml: reviewer.worktree: must differ from coder.worktree"
            " (got: /work/project-ralph/)"
        ),
    ]


def test_a_relative_path_is_not_compared(tmp_path):
    text = VALID.replace('"/work/project-ralph"', '"work/project"')
    assert errors_for(tmp_path, text) == [
        "loop.toml: coder.worktree: must be an absolute path (got: work/project)"
    ]


def test_returned_paths_are_not_normalized(tmp_path):
    text = VALID.replace('"/work/project-ralph"', '"/work/project-ralph/"')
    assert config.load(write(tmp_path, text))["coder"]["worktree"] == (
        "/work/project-ralph/"
    )


def test_toml_syntax_error_gives_the_line(tmp_path):
    text = VALID.replace('human = "Rob Bastian"', "human = Rob Bastian")
    errors = errors_for(tmp_path, text)
    assert len(errors) == 1
    assert errors[0].startswith("loop.toml: ")
    assert "line 4" in errors[0]


def test_a_value_must_be_a_string(tmp_path):
    text = VALID.replace('bead_prefix = "lpe"', "bead_prefix = 7")
    assert errors_for(tmp_path, text) == [
        "loop.toml: project.bead_prefix: must be a string (got: 7)"
    ]


def test_a_table_must_be_a_table(tmp_path):
    text = 'coder = "Ralph"\n' + VALID.replace("[coder]", "[unused]")
    errors = errors_for(tmp_path, text)
    assert "loop.toml: coder: must be a table" in errors


def test_missing_file(tmp_path):
    with pytest.raises(config.ConfigError) as info:
        config.load(tmp_path / "loop.toml")
    assert len(info.value.errors) == 1
    assert info.value.errors[0].startswith("loop.toml: cannot read the file")


def test_one_run_reports_several_errors(tmp_path):
    text = (
        VALID.replace('engine = "claude"', 'engine = "gemini"')
        .replace('"/work/project"', '"relative"')
        .replace('name = "Alice"', 'name = "Ralph"')
        .replace('human = "Rob Bastian"\n', "")
    )
    assert errors_for(tmp_path, text) == [
        "loop.toml: project.primary: must be an absolute path (got: relative)",
        "loop.toml: project.human: missing required key",
        "loop.toml: coder.engine: must be claude, codex, fw, agy or freehand (got: gemini)",
        "loop.toml: reviewer.name: must differ from coder.name (got: Ralph)",
    ]


def test_check_prints_all_the_errors(tmp_path):
    text = VALID.replace('engine = "claude"', 'engine = "gemini"').replace(
        'github_account = "rbastian"', 'github_account = ""'
    )
    result = run(write(tmp_path, text), "check")
    assert result.returncode == 1
    assert result.stderr.splitlines() == [
        "loop.toml: ship.github_account: must not be empty",
        "loop.toml: coder.engine: must be claude, codex, fw, agy or freehand (got: gemini)",
    ]


# Criterion 3: check.


def test_check_exits_0_with_no_output_for_a_valid_file(tmp_path):
    result = run(write(tmp_path, VALID), "check")
    assert result.returncode == 0
    assert result.stdout == ""
    assert result.stderr == ""


def test_check_exits_1_for_an_invalid_file(tmp_path):
    result = run(write(tmp_path, VALID + "[extra]\n"), "check")
    assert result.returncode == 1
    assert result.stderr == "loop.toml: extra: unknown table\n"


def test_file_option_also_works_after_the_subcommand(tmp_path):
    path = write(tmp_path, VALID)
    result = subprocess.run(
        [sys.executable, "-m", "loop.cli", "config", "check", "--file", str(path)],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    "args", [("check",), ("get", "coder.name"), ("export",), ("roles",)]
)
def test_every_subcommand_validates_first(tmp_path, args):
    result = run(write(tmp_path, VALID + "[extra]\n"), *args)
    assert result.returncode == 1
    assert result.stdout == ""
    assert result.stderr == "loop.toml: extra: unknown table\n"


# Criterion 4: get.


def test_get_prints_a_value(tmp_path):
    result = run(write(tmp_path, VALID), "get", "project.human")
    assert result.returncode == 0
    assert result.stdout == "Rob Bastian\n"


@pytest.mark.parametrize(
    "key, value",
    [
        ("coder.engine", "claude"),
        ("coder.model", ""),
        ("reviewer.engine", "claude"),
        ("reviewer.model", ""),
    ],
)
def test_get_applies_defaults(tmp_path, key, value):
    result = run(write(tmp_path, MINIMAL), "get", key)
    assert result.returncode == 0, result.stderr
    assert result.stdout == value + "\n"


@pytest.mark.parametrize("key", ["coder.alias", "extra.name", "coder", "x"])
def test_get_unknown_key_exits_1(tmp_path, key):
    result = run(write(tmp_path, VALID), "get", key)
    assert result.returncode == 1
    assert result.stdout == ""
    assert key in result.stderr


# Criterion 5: export, with eval in bash 3.2.


def test_export_prints_the_twelve_names_in_order(tmp_path):
    result = run(write(tmp_path, VALID), "export")
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    assert [line.split("=", 1)[0] for line in lines] == SHELL_NAMES
    assert lines[0] == "PRIMARY='/work/project'"
    assert "HUMAN='Rob Bastian'" in lines


def test_export_round_trips_through_bash_3_2_eval(tmp_path):
    awkward = {
        "human": 'Rob O\'Brien [the human] $HOME `id` \\ "q"',
        "coder_model": "glm-fast-latest[1m]",
        "reviewer_model": "it's   two  spaces*",
    }
    text = (
        VALID.replace('human = "Rob Bastian"', f"human = '''{awkward['human']}'''")
        .replace('engine = "claude"', 'engine = "fw"')
        .replace('"claude-opus-5-5"', f'"{awkward["coder_model"]}"')
        .replace('"gpt-5.5"', f'"{awkward["reviewer_model"]}"')
    )
    path = write(tmp_path, text)
    script = (
        f'eval "$("{sys.executable}" -m loop.cli config --file "{path}" export)"'
        " || exit 9\n"
        'printf "%s\\n" "$HUMAN" "$CODER_MODEL" "$REVIEWER_MODEL" "$CODER_ENGINE"\n'
    )
    bash = "/bin/bash" if Path("/bin/bash").exists() else "bash"
    result = subprocess.run(
        [bash, "--norc", "-c", script], check=False, capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [
        awkward["human"],
        awkward["coder_model"],
        awkward["reviewer_model"],
        "fw",
    ]


# Criterion 6: roles.


def test_roles_prints_the_heading_and_one_bash_block(tmp_path):
    result = run(write(tmp_path, VALID), "roles")
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    assert lines[0] == "## Roles and paths"
    assert lines[1] == ""
    assert lines[2] == "```bash"
    assert lines[-1] == "```"
    assert result.stdout.count("```") == 2
    body = lines[3:-1]
    assert [line.split("=", 1)[0] for line in body] == SHELL_NAMES
    assert "HUMAN=Rob Bastian" in body
    assert "PRIMARY=/work/project" in body
    assert "REVIEWER_ENGINE=codex" in body


# Criterion 7: the Python API.


def test_load_returns_defaults(tmp_path):
    loaded = config.load(write(tmp_path, MINIMAL))
    assert loaded == {
        "project": {
            "primary": "/work/project",
            "bead_prefix": "lpe",
            "human": "Rob Bastian",
            "harness_version": "",
        },
        "ship": {"github_account": "rbastian"},
        "coder": {
            "name": "Ralph",
            "engine": "claude",
            "model": "",
            "worktree": "/work/project-ralph",
        },
        "reviewer": {
            "name": "Alice",
            "engine": "claude",
            "model": "",
            "worktree": "/work/project-alice",
        },
    }


def test_load_raises_config_error_with_the_error_list(tmp_path):
    text = VALID.replace("[ship]\n", '[ship]\nmode = "pr"\n') + "[extra]\n"
    with pytest.raises(config.ConfigError) as info:
        config.load(write(tmp_path, text))
    assert info.value.errors == [
        "loop.toml: extra: unknown table",
        "loop.toml: ship.mode: unknown key",
    ]
    assert str(info.value) == "\n".join(info.value.errors)


# --- each pair of equal paths (from loop/tests/test_properties.py) ------------

# Each pair: the key that starts the error line, then the key it must differ
# from.
PAIRS = (
    ("coder.worktree", "project.primary"),
    ("reviewer.worktree", "project.primary"),
    ("reviewer.worktree", "coder.worktree"),
)
SAME = (
    ("project.primary", "coder.worktree"),
    ("project.primary", "reviewer.worktree"),
    ("coder.worktree", "reviewer.worktree"),
    ("project.primary", "coder.worktree", "reviewer.worktree"),
)


@given(valid_values(), st.sampled_from(SAME), st.data())
def test_check_reports_each_pair_of_equal_paths(values, same, data):
    shared = values[same[0]]
    for key in same:
        slash = data.draw(st.booleans(), label=f"{key} ends with a slash")
        values[key] = shared + "/" if slash else shared
    assert errors_of(values) == [
        f"loop.toml: {key}: must differ from {other} (got: {values[key]})"
        for key, other in PAIRS
        if key in same and other in same
    ]
