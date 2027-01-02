"""loop.init: `loop init [project_dir]` (lpe-7zg.4).

The end-to-end tests call init.main() with a PATH that holds a wrapper for
the real git and fakes for bd, gh and the engines. The fake bd records its
calls and writes nothing. origin is a bare repository in tmp_path, so no test
touches the network. The agent names are Tester and Checker, never the names
of the live loops.
"""

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from hypothesis import assume, given
from hypothesis import strategies as st

from loop import config, init, resources

GIT = shutil.which("git")
BEGIN = init.INTERACTIVE_BEGIN
END = init.INTERACTIVE_END
NAMES = ["--coder", "Tester", "--reviewer", "Checker", "--human", "Rob Tester"]
BASE = ["--prefix", "tst", "--github-account", "octo", *NAMES]

FAKE = """#!{python}
import os, sys
with open(os.environ["FAKE_LOG"], "a") as log:
    log.write(os.path.basename(sys.argv[0]) + " " + " ".join(sys.argv[1:]) + "\\n")
if sys.argv[1:3] == ["list", "--json"]:
    print("[]")
"""


@pytest.fixture
def env(tmp_path, monkeypatch):
    """A PATH with git, fake bd, gh, claude and codex, and a git identity."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "git").write_text(f'#!/bin/sh\nexec "{GIT}" "$@"\n')
    for name in ("bd", "gh", "claude", "codex"):
        (bin_dir / name).write_text(FAKE.format(python=sys.executable))
    for path in bin_dir.iterdir():
        path.chmod(0o755)
    log = tmp_path / "fake.log"
    log.touch()
    monkeypatch.setenv("PATH", str(bin_dir))
    monkeypatch.setenv("FAKE_LOG", str(log))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "gitconfig"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for role in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{role}_NAME", "Test")
        monkeypatch.setenv(f"GIT_{role}_EMAIL", "test@example.com")
    return {"bin": bin_dir, "log": log}


def git(cwd: Path, *args: str) -> str:
    result = subprocess.run(
        [GIT, *args], cwd=cwd, capture_output=True, text=True, check=True
    )
    return result.stdout.strip()


def repo_with_origin(tmp_path: Path, name: str = "proj") -> Path:
    """An empty repository on main whose origin is a bare repository."""
    origin = tmp_path / "origin.git"
    git(tmp_path, "init", "-q", "--bare", str(origin))
    project = tmp_path / name
    project.mkdir()
    git(project, "init", "-q", "-b", "main")
    git(project, "remote", "add", "origin", str(origin))
    return project


def run_init(capsys, *args: str) -> tuple[int, str, str]:
    code = init.main(list(args))
    out, err = capsys.readouterr()
    return code, out, err


# --- setup files ------------------------------------------------------------


def test_fresh_no_worktrees_writes_only_setup_files(env, tmp_path, capsys):
    project = tmp_path / "new proj"
    code, _, err = run_init(capsys, str(project), *BASE, "--no-worktrees")
    assert code == 0, err

    assert sorted(p.name for p in (project / ".loop").iterdir()) == [
        "loop.toml",
        "project.md",
    ]
    values = config.load(project / ".loop/loop.toml")
    assert values["project"] == {
        "primary": str(project),
        "bead_prefix": "tst",
        "human": "Rob Tester",
        "harness_version": "",
    }
    assert values["ship"] == {"github_account": "octo"}
    assert values["coder"] == {
        "name": "Tester",
        "engine": "claude",
        "model": "",
        "worktree": str(tmp_path / "new proj-tester"),
    }
    assert values["reviewer"]["worktree"] == str(tmp_path / "new proj-checker")
    assert "harness_version" not in (project / ".loop/loop.toml").read_text()

    project_md = (project / ".loop/project.md").read_text()
    assert project_md == resources.read_text("project.template.md")
    assert "## How to verify" in project_md

    gitignore = (project / ".gitignore").read_text().splitlines()
    assert ".loop/*" in gitignore and "!.loop/project.md" in gitignore

    for doc in ("CLAUDE.md", "AGENTS.md"):
        text = (project / doc).read_text()
        assert text.count(BEGIN) == 1 and text.count(END) == 1
        assert "Tester, the coder" in text and "{{" not in text

    skill = project / ".claude/skills/review-bead/SKILL.md"
    assert skill.read_text() == resources.read_text("review-bead/SKILL.md")
    assert (project / ".claude/agents/cold-reader.md").exists()

    # Stack-agnostic: no Python project files.
    for name in ("pyproject.toml", "tests", "uv.lock", "ruff.toml"):
        assert not (project / name).exists()
    assert git(project, "symbolic-ref", "--short", "HEAD") == "main"
    # No commit and no worktrees.
    assert (
        subprocess.run(
            [GIT, "rev-parse", "-q", "--verify", "HEAD"],
            cwd=project,
            capture_output=True,
            check=False,
        ).returncode
        != 0
    )
    assert not (tmp_path / "new proj-tester").exists()

    calls = env["log"].read_text().splitlines()
    assert "bd init --prefix tst --non-interactive --init-if-missing" in calls
    assert "bd setup claude" in calls and "bd setup codex" in calls


def test_harness_version_is_written_when_given(env, tmp_path, capsys):
    project = tmp_path / "p"
    code, _, err = run_init(
        capsys, str(project), *BASE, "--no-worktrees", "--harness-version", "v2.1"
    )
    assert code == 0, err
    assert (
        config.load(project / ".loop/loop.toml")["project"]["harness_version"] == "v2.1"
    )


def test_project_dir_defaults_to_cwd(env, tmp_path, capsys, monkeypatch):
    project = tmp_path / "here"
    project.mkdir()
    monkeypatch.chdir(project)
    code, _, err = run_init(capsys, *BASE, "--no-worktrees")
    assert code == 0, err
    assert (project / ".loop/loop.toml").exists()


@pytest.mark.parametrize(
    ("engine", "model", "line"),
    [
        ("claude", "claude-opus-5-5", "model: claude-opus-5-5"),
        ("claude", "", None),
        ("codex", "gpt-5.5", None),
    ],
)
def test_cold_reader_model_follows_the_claude_coder(
    env, tmp_path, capsys, engine, model, line
):
    project = tmp_path / "p"
    args = [str(project), *BASE, "--no-worktrees", "--coder-engine", engine]
    code, _, err = run_init(capsys, *args, "--coder-model", model)
    assert code == 0, err
    text = (project / ".claude/agents/cold-reader.md").read_text()
    assert "{{CODER_MODEL}}" not in text
    models = [x for x in text.splitlines() if x.startswith("model:")]
    assert models == ([line] if line else [])


def test_agy_engine_needs_agy_on_path(env, tmp_path, capsys):
    project = tmp_path / "p"
    code, _, err = run_init(
        capsys, str(project), *BASE, "--no-worktrees", "--reviewer-engine", "agy"
    )
    assert code == 1
    assert "agy" in err
    assert not project.exists()


# --- worktrees --------------------------------------------------------------


def test_full_run_commits_pushes_and_creates_worktrees(env, tmp_path, capsys):
    project = repo_with_origin(tmp_path)
    (project / "notes.txt").write_text("unrelated\n")
    code, _, err = run_init(capsys, str(project), *BASE)
    assert code == 0, err

    assert git(project, "log", "--format=%s") == (
        "Initial commit: beads and .loop/ configuration"
    )
    committed = set(git(project, "ls-files").splitlines())
    assert committed == {
        ".gitignore",
        ".loop/project.md",
        "AGENTS.md",
        "CLAUDE.md",
        ".claude/agents/cold-reader.md",
        ".claude/skills/review-bead/SKILL.md",
    }
    assert git(project, "status", "--porcelain") == "?? notes.txt"
    origin = tmp_path / "origin.git"
    assert git(origin, "rev-parse", "main") == git(project, "rev-parse", "HEAD")

    coder, reviewer = tmp_path / "proj-tester", tmp_path / "proj-checker"
    assert git(coder, "symbolic-ref", "--short", "HEAD") == "loop"
    assert (
        subprocess.run(
            [GIT, "symbolic-ref", "-q", "HEAD"], cwd=reviewer, check=False
        ).returncode
        != 0
    )
    assert git(reviewer, "rev-parse", "HEAD") == git(project, "rev-parse", "HEAD")

    calls = env["log"].read_text().splitlines()
    assert calls.count("bd list --json") == 2


def test_rerun_is_idempotent_and_keeps_existing_files(env, tmp_path, capsys):
    project = repo_with_origin(tmp_path)
    assert run_init(capsys, str(project), *BASE)[0] == 0
    toml_before = (project / ".loop/loop.toml").read_text()
    (project / ".loop/project.md").write_text("# My project prose\n")
    git(project, "commit", "-qam", "edit prose")
    (project / "dirty.txt").write_text("x\n")
    (project / "CLAUDE.md").write_text(
        (project / "CLAUDE.md").read_text() + "\nmy own line\n"
    )
    head = git(project, "rev-parse", "HEAD")

    code, _, err = run_init(capsys, str(project), "--coder", "Other")
    assert code == 0, err
    assert "loop.toml" in err  # the differing --coder is reported as ignored
    assert (project / ".loop/loop.toml").read_text() == toml_before
    assert (project / ".loop/project.md").read_text() == "# My project prose\n"
    assert "my own line" in (project / "CLAUDE.md").read_text()
    # CLAUDE.md is a setup file, so its change is committed; dirty.txt is not.
    assert git(project, "rev-parse", "HEAD~1") == head
    assert git(project, "log", "-1", "--format=%s") == (
        "Set up the Tester and Checker loop"
    )
    assert git(project, "status", "--porcelain") == "?? dirty.txt"
    assert not (tmp_path / "proj-other").exists()

    # A third run has nothing to commit.
    head = git(project, "rev-parse", "HEAD")
    assert run_init(capsys, str(project))[0] == 0
    assert git(project, "rev-parse", "HEAD") == head


def test_no_push_creates_worktrees_without_origin(env, tmp_path, capsys):
    project = tmp_path / "p"
    code, _, err = run_init(capsys, str(project), *BASE, "--no-push")
    assert code == 0, err
    assert git(tmp_path / "p-tester", "symbolic-ref", "--short", "HEAD") == "loop"
    assert (tmp_path / "p-checker" / "CLAUDE.md").exists()


def test_existing_loop_branch_is_reused(env, tmp_path, capsys):
    project = repo_with_origin(tmp_path)
    (project / "README").write_text("x\n")
    git(project, "add", "README")
    git(project, "commit", "-qm", "first")
    git(project, "branch", "loop")
    code, _, err = run_init(capsys, str(project), *BASE)
    assert code == 0, err
    assert git(tmp_path / "proj-tester", "rev-parse", "HEAD") == git(
        project, "rev-parse", "HEAD~1"
    )


def test_a_failing_bd_in_a_worktree_exits_1(env, tmp_path, capsys):
    project = repo_with_origin(tmp_path)
    (env["bin"] / "bd").write_text(
        FAKE.format(python=sys.executable)
        + "if sys.argv[1:2] == ['list']:\n    sys.exit(4)\n"
    )
    code, _, err = run_init(capsys, str(project), *BASE)
    assert code == 1
    assert "bd list --json" in err


# --- validation before mutation ---------------------------------------------


@pytest.mark.parametrize(
    "args",
    [
        ["--github-account", "octo"],
        ["--prefix", "tst"],
        ["--prefix", "9x", "--github-account", "octo"],
        ["--prefix", "tst", "--github-account", "bad_name"],
        [*BASE, "--coder", "Same", "--reviewer", "same"],
        [*BASE, "--coder", "Te-ster"],
        [*BASE, "--coder-engine", "vim"],
        [*BASE, "--coder-engine", "fw"],
        [*BASE, "--coder-model", "a b"],
        [*BASE, "--human", "a{{b"],
        [*BASE, "--human", "  "],
        [*BASE, "--harness-version", "v 1"],
    ],
)
def test_bad_flags_exit_1_before_any_change(env, tmp_path, capsys, args):
    project = tmp_path / "p"
    code, _, err = run_init(capsys, str(project), *args, "--no-worktrees")
    assert code == 1
    assert err.strip()
    assert not project.exists()
    assert env["log"].read_text() == ""


def test_missing_gh_exits_1_before_any_change(env, tmp_path, capsys):
    (env["bin"] / "gh").unlink()
    code, _, err = run_init(capsys, str(tmp_path / "p"), *BASE, "--no-worktrees")
    assert code == 1 and "gh" in err
    assert not (tmp_path / "p").exists()


def test_project_dir_that_is_a_file_is_rejected(env, tmp_path, capsys):
    target = tmp_path / "file"
    target.write_text("x")
    code, _, err = run_init(capsys, str(target), *BASE, "--no-worktrees")
    assert code == 1 and err.strip()
    assert env["log"].read_text() == ""


def test_root_is_rejected(env, capsys):
    code, _, err = run_init(capsys, "/", *BASE, "--no-worktrees")
    assert code == 1 and err.strip()


def test_invalid_existing_loop_toml_fails_first(env, tmp_path, capsys):
    project = tmp_path / "p"
    (project / ".loop").mkdir(parents=True)
    (project / ".loop/loop.toml").write_text("[project]\n")
    code, _, err = run_init(capsys, str(project), "--no-worktrees")
    assert code == 1 and "loop.toml" in err
    assert sorted(p.name for p in project.rglob("*")) == [".loop", "loop.toml"]
    assert (project / ".loop/loop.toml").read_text() == "[project]\n"
    assert env["log"].read_text() == ""
    assert not (project / ".git").exists()


@pytest.mark.parametrize("branch", ["other", None])
def test_checkout_not_on_main_is_rejected(env, tmp_path, capsys, branch):
    project = tmp_path / "p"
    project.mkdir()
    git(project, "init", "-q", "-b", "main")
    (project / "f").write_text("x")
    git(project, "add", "f")
    git(project, "commit", "-qm", "c")
    if branch:
        git(project, "checkout", "-qb", branch)
    else:
        git(project, "checkout", "-q", "--detach")
    code, _, err = run_init(capsys, str(project), *BASE, "--no-worktrees")
    assert code == 1 and "main" in err
    assert not (project / ".loop").exists()
    assert env["log"].read_text() == ""


def test_push_without_origin_is_rejected(env, tmp_path, capsys):
    project = tmp_path / "p"
    project.mkdir()
    git(project, "init", "-q", "-b", "main")
    code, _, err = run_init(capsys, str(project), *BASE)
    assert code == 1 and "origin" in err
    assert not (project / ".loop").exists()


def test_new_dir_with_push_is_rejected(env, tmp_path, capsys):
    code, _, err = run_init(capsys, str(tmp_path / "p"), *BASE)
    assert code == 1 and "--no-push" in err
    assert not (tmp_path / "p").exists()


@pytest.mark.parametrize("doc", ["CLAUDE.md", "AGENTS.md"])
def test_unclosed_marker_is_rejected(env, tmp_path, capsys, doc):
    project = tmp_path / "p"
    project.mkdir()
    (project / doc).write_text(f"# T\n{BEGIN}\nold\n")
    code, _, err = run_init(capsys, str(project), *BASE, "--no-worktrees")
    assert code == 1 and doc in err
    assert (project / doc).read_text() == f"# T\n{BEGIN}\nold\n"
    assert not (project / ".git").exists()


def test_update_interactive_replaces_only_the_block(env, tmp_path, capsys):
    project = tmp_path / "p"
    project.mkdir()
    before, after = "# Title\r\n\nintro  \n", "\n<!-- BEGIN BEADS -->\ntail"
    (project / "CLAUDE.md").write_bytes(
        f"{before}{BEGIN}\nold\n{END}\n{after}".encode()
    )
    assert run_init(capsys, str(project), *BASE, "--no-worktrees")[0] == 0
    assert "old" in (project / "CLAUDE.md").read_text()
    code, _, err = run_init(
        capsys, str(project), "--no-worktrees", "--update-interactive"
    )
    assert code == 0, err
    text = (project / "CLAUDE.md").read_bytes().decode()
    section = init.render_interactive("Tester", "Checker", "Rob Tester")
    assert text == before + section + after


# --- properties -------------------------------------------------------------

LOWER_ALNUM = "abcdefghijklmnopqrstuvwxyz0123456789"
LETTERS = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"

prefixes = st.builds(
    lambda first, rest: first + "".join(rest),
    st.sampled_from("abcdefghijklmnopqrstuvwxyz"),
    st.lists(
        st.one_of(
            st.sampled_from(LOWER_ALNUM),
            st.builds(
                lambda s, c: s + c, st.sampled_from("-_"), st.sampled_from(LOWER_ALNUM)
            ),
        ),
        max_size=10,
    ),
)


@given(prefixes)
def test_valid_prefixes_pass(prefix):
    assert init.check_prefix(prefix) is None


@given(prefixes, st.data())
def test_broken_prefixes_fail(prefix, data):
    kind = data.draw(st.sampled_from(["digit", "end", "double", "upper", "other"]))
    if kind == "digit":
        bad = data.draw(st.sampled_from("0123456789-_")) + prefix
    elif kind == "end":
        bad = prefix + data.draw(st.sampled_from("-_"))
    elif kind == "double":
        i = data.draw(st.integers(1, len(prefix)))
        bad = (
            prefix[:i]
            + data.draw(st.sampled_from(["--", "__", "-_", "_-"]))
            + prefix[i:]
            + "a"
        )
    elif kind == "upper":
        i = data.draw(st.integers(0, len(prefix)))
        bad = prefix[:i] + data.draw(st.sampled_from("ABCZ")) + prefix[i:]
    else:
        i = data.draw(st.integers(0, len(prefix)))
        char = data.draw(st.characters().filter(lambda c: c not in LOWER_ALNUM + "-_"))
        bad = prefix[:i] + char + prefix[i:]
    assert init.check_prefix(bad) is not None


names = st.text(LETTERS, min_size=1, max_size=12)


@given(names, names)
def test_agent_names_pass_when_letters_and_distinct(coder, reviewer):
    assume(coder.lower() != reviewer.lower())
    assert init.check_agents(coder, reviewer) == []


@given(names)
def test_agent_names_collide_case_insensitively(coder):
    assert init.check_agents(coder, coder.swapcase()) != []
    assert init.check_agents(coder, coder) != []


@given(names, st.characters().filter(lambda c: c not in LETTERS), st.data())
def test_agent_names_with_a_non_letter_fail(name, char, data):
    i = data.draw(st.integers(0, len(name)))
    assert init.check_agents(name[:i] + char + name[i:], "Zzzzzzzzzzzzzz") != []
    assert init.check_agents("", "Zed") != []


ACCOUNT = LETTERS + "0123456789-"


@given(st.text(ACCOUNT, min_size=1, max_size=20))
def test_github_accounts_pass(account):
    assert init.check_github_account(account) is None


@given(
    st.text(ACCOUNT, max_size=20), st.characters().filter(lambda c: c not in ACCOUNT)
)
def test_github_accounts_with_other_characters_fail(account, char):
    assert init.check_github_account(account + char) is not None
    assert init.check_github_account("") is not None


MODEL = LETTERS + "0123456789._:/@-[]"


@given(st.text(MODEL, max_size=30))
def test_models_pass(model):
    assert init.check_model(model) is None


@given(st.text(MODEL, max_size=30), st.characters().filter(lambda c: c not in MODEL))
def test_models_with_other_characters_fail(model, char):
    assert init.check_model(model + char) is not None
    assert init.check_model(char + model) is not None


# Lines of a doc without the loop markers. H1s, fences and beads markers are
# frequent, so the property meets every branch of the insertion rule.
doc_lines = st.lists(
    st.one_of(
        st.sampled_from(
            [
                "",
                "# Title",
                "#  H1?",
                "## Sub",
                "```",
                "~~~ py",
                "```bash",
                "<!-- BEGIN BEADS INTEGRATION -->",
                "<!-- END BEADS -->",
                " # not",
                "text",
                "\tx",
                "trailing \r",
            ]
        ),
        st.text(
            st.characters(blacklist_characters="\n", blacklist_categories=("Cs",)),
            max_size=8,
        ),
    ).filter(lambda line: line not in (BEGIN, END)),
    max_size=14,
)

SECTION = f"{BEGIN}\nrendered\nsection\n{END}\n"


def expected_h1(lines: list[str]) -> int | None:
    fence = False
    for i, line in enumerate(lines):
        if line.startswith(("```", "~~~")):
            fence = not fence
        elif not fence and line.startswith("<!-- BEGIN BEADS"):
            return None
        elif not fence and line.startswith("# "):
            return i
    return None


@given(doc_lines, st.booleans())
def test_insertion_keeps_every_outside_line_and_finds_the_h1(lines, final_newline):
    text = "\n".join(lines) + ("\n" if final_newline and lines else "")
    result = init.install_section(text, SECTION, replace=False)
    assert result.count(BEGIN) == 1 and result.count(END) == 1
    head, rest = result.split(BEGIN + "\n", 1)
    _, tail = rest.split(END + "\n", 1)
    outside = (head + tail).split("\n")
    assert [x for x in outside if x] == [x for x in lines if x]
    h1 = expected_h1(lines)
    non_blank_before = [x for x in head.split("\n") if x]
    if h1 is None:
        assert non_blank_before == []
    else:
        assert non_blank_before == [x for x in lines[: h1 + 1] if x]


@given(doc_lines, doc_lines, st.lists(st.sampled_from(["old", "", "# x"]), max_size=4))
def test_replacement_is_byte_exact_outside_the_block(before, after, old):
    prefix = "".join(x + "\n" for x in before)
    suffix = "\n".join(after)
    block = "".join(x + "\n" for x in [BEGIN, *old, END])
    text = prefix + block + suffix
    assert (
        init.install_section(text, SECTION, replace=True) == prefix + SECTION + suffix
    )
    assert init.install_section(text, SECTION, replace=False) == text
    assert init.unclosed_marker(text) is False
    assert init.unclosed_marker(prefix + BEGIN + "\n" + suffix) is True


humans = st.text(
    st.characters(blacklist_categories=("Cs",), blacklist_characters="\n"),
    min_size=1,
    max_size=20,
).filter(lambda s: s.strip() and "{{" not in s)
dir_names = st.text(
    st.characters(blacklist_categories=("Cs",), blacklist_characters="/\x00\n{"),
    min_size=1,
    max_size=12,
).filter(lambda s: s not in (".", ".."))


@given(humans, dir_names, st.sampled_from(["", "v2.0", "abc123"]))
def test_loop_toml_round_trips(tmp_path_factory, human, name, version):
    values = init.new_values(
        project=Path("/work") / name,
        prefix="tst",
        github_account="octo",
        human=human,
        coder="Tester",
        reviewer="Checker",
        coder_engine="claude",
        coder_model="claude-opus-5-5",
        reviewer_engine="codex",
        reviewer_model="",
        harness_version=version,
    )
    path = tmp_path_factory.getbasetemp() / "round-trip.toml"
    path.write_text(init.render_loop_toml(values), encoding="utf-8")
    assert config.load(path) == values


@pytest.mark.parametrize("human", ['Rob "the" \\ Tester', "O'Neil"])
def test_quotes_in_human_and_dir_round_trip_end_to_end(env, tmp_path, capsys, human):
    project = tmp_path / 'we "ird\\ dir'
    args = ["--prefix", "tst", "--github-account", "octo", "--human", human]
    code, _, err = run_init(capsys, str(project), *args, "--no-worktrees")
    assert code == 0, err
    values = config.load(project / ".loop/loop.toml")
    assert values["project"]["human"] == human
    assert values["project"]["primary"] == str(project)


def test_init_is_a_cli_command():
    from loop import cli

    assert cli.COMMANDS["init"][0] == "loop.init"
    assert re.search("worktrees", cli.COMMANDS["init"][1])
