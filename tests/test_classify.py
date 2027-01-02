"""watcher/classify.py: which bead a command names, and what a tool call did.

Alice's watcher showed `Ralph · no bead yet · model ?` through her whole review
of agents-ype on 2026-10-02. The bead was read only from a claim or a commit
tag, and Alice neither claims nor commits: she names her bead in a `Review
round <n> started` note. The file tools were all writes unless they were
Edit, and only the agents repository's worktree names were shortened.
"""

import json
import re

import pytest

from loop.watch import main
from loop.watcher.classify import bead_in, bead_patterns, classify

from ._watch_helpers import (
    CLAIM,
    COMMIT,
    HEREDOC_TEST_EDIT,
    HYPHENATED_COMMIT,
    PLAIN_NOTE,
    REVIEW,
    ROOT,
    WORKTREE,
    bash_line,
    file_tool,
    init_line,
    prefixed_commands,
    session_log,
)

pytestmark = pytest.mark.usefixtures("watch_env")


@pytest.fixture
def in_worktree(w, monkeypatch):
    """The session's working directory, as its init event gives it."""
    monkeypatch.setattr(w.session, "cwd", WORKTREE)


# --- the bead ---------------------------------------------------------------


@pytest.mark.parametrize(
    "command,expected",
    [
        (CLAIM, "agents-ype"),
        (COMMIT, "agents-ype"),
        (REVIEW, "agents-ype"),
        # The tag is the bead, not the first bead-shaped word in the subject.
        (HYPHENATED_COMMIT, "agents-716"),
        ('git commit -m "wip: set-up the add-on [agents-bqz.3]"', "agents-bqz.3"),
        # The claim outranks a tag later in the same command (agents-8vr).
        (CLAIM + ' && bd note agents-ype "Related [agents-bqz.3]"', "agents-ype"),
        # Only a git commit that starts a command carries the tag (agents-ejc).
        ("python - <<'EOF'\nassert x == '[agents-bqz.3]'\nEOF", None),
        (HEREDOC_TEST_EDIT, None),
        ('git add a.py && git commit -q -m "fix: x [agents-bbb]"', "agents-bbb"),
        ('bd note agents-ype "Finding: see [agents-bqz.3]"', None),
        (
            'echo "see [agents-aaa]" && git commit -m "fix: x [agents-bbb]"',
            "agents-bbb",
        ),
        # Brackets that hold no tag name no bead: the subject is prose.
        ('git commit -m "wip: pre-fix the set-up [no tag here]"', None),
        # A note without the marker may mention any bead at all, and `bd show`
        # is run on beads the agent is only reading.
        (PLAIN_NOTE, None),
        ("bd show agents-ype", None),
        ("bd ready --assignee=Ralph", None),
        # bd makes hashes longer as a database grows: 3 to 8 characters, and
        # child IDs nest to any depth (lpe-708).
        ("bd update agents-a1b2 --claim", "agents-a1b2"),
        ("bd update agents-a1b2c3d4 --claim", "agents-a1b2c3d4"),
        ("bd update agents-bqz.3.1 --claim", "agents-bqz.3.1"),
        ('git commit -m "feat: x [agents-a1b2]"', "agents-a1b2"),
        ('git commit -m "feat: x [agents-a1b2c3d4]"', "agents-a1b2c3d4"),
        ('git commit -m "feat: x [agents-bqz.3.1]"', "agents-bqz.3.1"),
        ('bd note agents-a1b2 "Review round 1 started"', "agents-a1b2"),
        ('bd note agents-a1b2c3d4 "Review round 1 started"', "agents-a1b2c3d4"),
        ('bd note agents-bqz.3.1 "Review round 2 started"', "agents-bqz.3.1"),
        ('bd note agents-a1b2 "Review round 1 restarted"', "agents-a1b2"),
        # Alice's rebased and escalated sessions write `resumed`
        # notes instead of a new round (lpe-kls).
        (
            'bd note agents-a1b2 "Review round 2 resumed after rebase: f @ abc1234"',
            "agents-a1b2",
        ),
        (
            'bd note agents-a1b2 "Review round 2 resumed for merge: f @ abc1234"',
            "agents-a1b2",
        ),
        (
            (
                'bd note agents-a1b2 "Review round 2 resumed after decision from '
                'Rob Bastian: f @ abc1234"'
            ),
            "agents-a1b2",
        ),
        # A note that quotes another bead's resumed note: the bead is not the
        # note's argument.
        (
            (
                'bd note agents-zzzz "Rebase done; see agents-a1b2 '
                "'Review round 2 resumed after rebase'\""
            ),
            None,
        ),
        # Nine characters is past bd's longest hash.
        ("bd update agents-a1b2c3d4e --claim", None),
        ('git commit -m "feat: x [agents-a1b2c3d4e]"', None),
        ('bd note agents-a1b2c3d4e "Review round 1 started"', None),
        # The claim is the ID argument of bd update, not the first bead-shaped
        # word in the command.
        ("echo 're-review read-only' && bd update agents-a1b2 --claim", "agents-a1b2"),
    ],
)
def test_only_an_unambiguous_command_names_the_bead(w, command, expected):
    w.read(json.loads(bash_line(command)))
    assert w.session.bead == expected


def test_a_test_edit_that_quotes_a_commit_does_not_name_the_bead(tmp_path, capsys):
    """The 2026-10-05 log: a resumed session whose first bracketed command was
    a heredoc edit of this file, with a quoted commit in it. The header named
    that fixture's bead for the whole session (agents-ejc)."""
    log = session_log(
        tmp_path / "20261005-175038.jsonl", bead_command=HEREDOC_TEST_EDIT
    )
    with open(log, "a", encoding="utf-8") as fp:
        fp.write(bash_line('git add -A && git commit -m "wip: x [agents-716]"') + "\n")

    assert main(["--file", str(log), "--replay"]) == 0
    assert " Ralph · agents-716" in capsys.readouterr().out


def test_the_first_bead_in_one_log_wins(w):
    """Within a single log the first bead wins: a session goes on to mention
    other beads after naming its own — Ralph files one, Alice quotes one in a
    finding — and the header must not follow them. The scope is the log, not
    the watcher: a new log gets a new session."""
    w.read(json.loads(bash_line(CLAIM)))
    w.read(json.loads(bash_line('git commit -m "feat: x [agents-zzz]"')))
    assert w.session.bead == "agents-ype"


def test_a_resumed_session_names_the_bead_from_its_commit_tag(tmp_path, capsys):
    """A session that resumes a bead never runs `--claim`, so the commit tag is
    the first command naming the bead at all. The header read `mid-log` through
    the whole of the 2026-10-04 restart because the subject in front of that tag
    held a bead-shaped word (agents-8vr)."""
    log = session_log(
        tmp_path / "20261002-170939.jsonl", bead_command=HYPHENATED_COMMIT
    )

    assert main(["--file", str(log), "--replay"]) == 0
    assert " Ralph \u00b7 agents-716" in capsys.readouterr().out


@pytest.mark.parametrize(
    "marker",
    [
        "started",
        "restarted",
        "resumed after rebase",
        "resumed after decision from $HUMAN",
    ],
)
def test_the_review_marker_matches_the_one_alice_is_told_to_write(marker):
    """REVIEW_RE quotes prose out of .loop/REVIEWER.md, and nothing else binds the
    two: reword the marker there and the header silently loses Alice's bead.
    So build the command out of the document rather than out of a literal. A
    round that the human resumes after `Review not run` is `restarted`
    (lpe-cd2). A session after a rebase or a decision writes a
    `resumed` note with the round and the branch sha (lpe-kls)."""
    alice = (ROOT / "src" / "loop" / "data" / "REVIEWER.md").read_text()
    (quoted,) = [
        found[1]
        for line in alice.splitlines()
        if (
            found := re.search(
                rf'(bd note <id> "Review round <n> {re.escape(marker)}: '
                rf'<branch> @ \$\(git rev-parse --short <branch>\)")',
                line,
            )
        )
    ]
    command = (
        quoted.replace("<id>", "agents-ype")
        .replace("<n>", "1")
        .replace("<branch>", "f")
        .replace("$HUMAN", "Rob Bastian")
    )
    assert bead_in(command, bead_patterns(None)) == "agents-ype"


def test_the_escalated_branch_check_names_only_started_and_restarted():
    """The escalated route compares the branch head with the sha of the newest
    started or restarted note. The resumed notes must not take part (lpe-kls)."""
    alice = (ROOT / "src" / "loop" / "data" / "REVIEWER.md").read_text()
    (line,) = [x for x in alice.splitlines() if "**The branch changed**" in x]
    assert "Review round <n> started" in line
    assert "Review round <n> restarted" in line
    assert "resumed" not in line


# --- the bead prefix -------------------------------------------------------
# bd accepts prefixes such as my-app, my_app and app2. With --prefix the
# watcher matches that exact prefix. Without it, a greedy pattern takes the
# last hyphen as the one before the hash (lpe-7fn).


@pytest.mark.parametrize("prefix", ["my-app", "my_app", "app2"])
@pytest.mark.parametrize("hash_", ["abc", "a1b2.3.1"])
def test_an_exact_prefix_names_the_whole_bead(prefix, hash_):
    beads = bead_patterns(prefix)
    bead = f"{prefix}-{hash_}"
    for command in prefixed_commands(bead):
        assert bead_in(command, beads) == bead, command


def test_an_exact_prefix_skips_another_prefixs_tag():
    beads = bead_patterns("lpe")
    command = 'git commit -m "fix: as in [other-abc] [lpe-abc]"'
    assert bead_in(command, beads) == "lpe-abc"
    assert bead_in('git commit -m "fix: x [other-abc]"', beads) is None


def test_without_a_prefix_the_greedy_pattern_names_a_hyphenated_bead():
    beads = bead_patterns(None)
    for command in prefixed_commands("my-app-abc"):
        assert bead_in(command, beads) == "my-app-abc", command


# --- a file tool says what it did to the file -------------------------------


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("src/app.py", ("-", "read code", "src/app.py")),
        ("tests/test_app.py", ("-", "read tests", "tests/test_app.py")),
        ("Todo-CLI-Spec-v0.1.md", ("-", "read file", "Todo-CLI-Spec-v0.1.md")),
    ],
)
def test_a_read_is_a_read_and_moves_no_phase(w, in_worktree, path, expected):
    assert classify(file_tool("Read", f"{WORKTREE}/{path}"), w.session.cwd) == expected


@pytest.mark.parametrize(
    ("name", "verb"),
    [
        ("Edit", "edit"),
        ("MultiEdit", "edit"),
        ("Write", "write"),
        ("NotebookEdit", "write"),
    ],
)
@pytest.mark.parametrize(
    ("path", "phase", "kind"),
    [
        ("src/app.py", "1", "code"),
        ("scripts/setup.sh", "1", "code"),
        ("tests/test_app.py", "1", "tests"),
        ("README.md", "-", "file"),
    ],
)
def test_a_change_keeps_its_phase(w, in_worktree, name, verb, path, phase, kind):
    assert classify(file_tool(name, f"{WORKTREE}/{path}"), w.session.cwd) == (
        phase,
        f"{verb} {kind}",
        path,
    )


def test_an_unknown_file_tool_shows_its_own_name(w, in_worktree):
    block = file_tool("LSP", f"{WORKTREE}/src/app.py")
    assert classify(block, w.session.cwd) == ("-", "lsp code", "src/app.py")


def test_a_path_outside_the_worktree_stays_absolute(w, in_worktree):
    block = file_tool("Read", "/Users/rob/.claude/CLAUDE.md")
    assert classify(block, w.session.cwd) == (
        "-",
        "read file",
        "/Users/rob/.claude/CLAUDE.md",
    )


def test_a_sibling_directory_with_the_same_prefix_stays_absolute(w, in_worktree):
    path = f"{WORKTREE}-old/src/app.py"
    assert classify(file_tool("Read", path), w.session.cwd) == ("-", "read file", path)


def test_the_working_directory_comes_from_the_init_event(w):
    w.read(json.loads(init_line(cwd=WORKTREE)))
    block = file_tool("Edit", f"{WORKTREE}/src/app.py")
    assert classify(block, w.session.cwd) == ("1", "edit code", "src/app.py")
