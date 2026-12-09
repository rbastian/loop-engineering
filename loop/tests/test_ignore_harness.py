"""Git ignores .loop/ except project.md (lpe-umq.3).

bootstrap.sh and update.sh add two ignore rules to the project's .gitignore,
and update.sh untracks every .loop/ file except project.md. The files stay on
disk, and update.sh never commits.
"""

import re

from test_bootstrap_interactive import existing_repo, run_bootstrap
from test_update import (
    FILES,
    ROOT,
    advance_clone,
    commit_all,
    git,
    make_clone,
    make_project,
    run_update,
)

RULES = (
    "# Installed loop harness; only project.md is shared",
    ".loop/*",
    "!.loop/project.md",
)
# The files that git ignores after update.sh: all of .loop/ but project.md.
IGNORED = (*FILES, "loop.toml", "HARNESS_VERSION")
COMMIT_HINT = "git commit -m 'chore: stop tracking the installed loop harness'"


def rule_counts(project) -> list[int]:
    lines = (project / ".gitignore").read_text().splitlines()
    return [lines.count(rule) for rule in RULES]


def test_bootstrap_adds_the_rules_once(tmp_path):
    project = existing_repo(tmp_path)
    run_bootstrap(tmp_path, project)
    assert rule_counts(project) == [1, 1, 1]
    run_bootstrap(tmp_path, project)
    assert rule_counts(project) == [1, 1, 1]


def test_bootstrap_rules_ignore_all_but_project_md(tmp_path):
    project = tmp_path / "proj"
    run_bootstrap(tmp_path, project)
    untracked = git(project, "ls-files", "--others", "--exclude-standard")
    loop_files = [p for p in untracked.splitlines() if p.startswith(".loop/")]
    assert loop_files == [".loop/project.md"]


def test_update_adds_the_rules_and_untracks_the_harness(tmp_path):
    clone = make_clone(tmp_path)
    project = make_project(tmp_path, clone)
    head_before = git(project, "rev-parse", "HEAD")
    advance_clone(clone)

    result = run_update(tmp_path, clone, project)

    assert result.returncode == 0, result.stdout + result.stderr
    assert rule_counts(project) == [1, 1, 1]
    assert git(project, "ls-files", ".loop") == ".loop/project.md"
    for f in (*IGNORED, "project.md"):
        assert (project / ".loop" / f).is_file(), f
    removed = sorted(
        git(project, "diff", "--cached", "--name-only", "--diff-filter=D").splitlines()
    )
    expected = sorted(f".loop/{f}" for f in IGNORED)
    assert removed == expected
    for path in expected:
        assert f"untracked {path} (the file stays on disk)" in result.stdout
    assert COMMIT_HINT in result.stdout
    # The installed files changed, and the diff still shows it.
    assert "A new coder rule." in result.stdout
    assert git(project, "rev-parse", "HEAD") == head_before


def test_after_update_git_status_tracks_only_project_md(tmp_path):
    clone = make_clone(tmp_path)
    project = make_project(tmp_path, clone)
    assert run_update(tmp_path, clone, project).returncode == 0
    commit_all(project, "chore: stop tracking the installed loop harness")

    assert git(project, "status", "--porcelain") == ""
    assert git(project, "ls-files", ".loop") == ".loop/project.md"
    ignored = git(
        project, "status", "--porcelain", "--ignored", "--", ".loop"
    ).splitlines()
    # Git folds the ignored package files into one line for their folder.
    expected = {f"!! .loop/{f}" for f in IGNORED if "/" not in f}
    expected.add("!! .loop/watcher/")
    assert set(ignored) == expected


def test_a_second_update_prints_nothing_about_git(tmp_path):
    clone = make_clone(tmp_path)
    project = make_project(tmp_path, clone)
    assert run_update(tmp_path, clone, project).returncode == 0
    commit_all(project, "chore: stop tracking the installed loop harness")
    # A change to an installed file only: CLAUDE.md and AGENTS.md stay the same.
    coder = clone / "loop/CODER.md"
    coder.write_text(coder.read_text() + "\nA new coder rule.\n")
    commit_all(clone, "newer CODER.md")

    result = run_update(tmp_path, clone, project)

    assert result.returncode == 0, result.stdout + result.stderr
    for text in (
        "==> stop tracking",
        "untracked .loop/",
        ".gitignore",
        "git commit",
        "committed nothing",
        "reset --hard",
        "pull main",
    ):
        assert text not in result.stdout, text
    assert "A new coder rule." in result.stdout
    assert "Restart the loops and the watchers." in result.stdout
    assert git(project, "status", "--porcelain") == ""


def test_update_keeps_an_existing_gitignore(tmp_path):
    clone = make_clone(tmp_path)
    project = make_project(tmp_path, clone)
    (project / ".gitignore").write_text("__pycache__/\n")
    commit_all(project, "gitignore")
    assert run_update(tmp_path, clone, project).returncode == 0
    text = (project / ".gitignore").read_text()
    assert text.startswith("__pycache__/\n\n")
    assert rule_counts(project) == [1, 1, 1]


def test_no_script_reads_dot_loop_in_a_worktree():
    """The loops and the watchers read the primary's .loop/, never a worktree's."""
    scripts = [*ROOT.glob("loop/*.sh"), *ROOT.glob("loop/*.py")]
    scripts += ROOT.glob("skills/dev-env-setup/scripts/*.sh")
    for script in scripts:
        for n, line in enumerate(script.read_text().splitlines(), 1):
            assert not re.search(r"WORKTREE\W*/\.loop", line, re.IGNORECASE), (
                f"{script.name}:{n}: {line}"
            )
    # test_layout_queue_panes.py checks that the loops run the primary's run.sh.
