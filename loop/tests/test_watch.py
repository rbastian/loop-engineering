""".loop/watch.py: the header must name the right agent, bead and model.

Alice's watcher showed `Ralph · no bead yet · model ?` through her whole review
of agents-ype on 2026-10-02. Every one of the three values was wrong, for three
unrelated reasons, so this file is organised by cause:

* the agent was a string literal, and one watcher now serves two loops;
* the bead was read only from a claim or a commit tag, and Alice neither claims
  nor commits — she names her bead in a `Review round <n> started` note;
* following seeks to the end of the log, so the init event carrying the model
  and the claim carrying the bead were already far above the live edge.

watch.py is a script rather than part of the package, so it is loaded by path.
The session lives in module globals, which is why every test here gets a fresh
one.
"""

import importlib.util
import json
import re
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]

_spec = importlib.util.spec_from_file_location("ralph_watch", ROOT / "watch.py")
watch = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(watch)

STARTED = "2026-10-02T16:43:18.793Z"
# The next iteration's log, for the `current.jsonl` rollover.
RESTARTED = "2026-10-02T18:15:00.000Z"
MODEL = "claude-opus-5"
NEXT_MODEL = "claude-opus-5-5"


def local(stamp: str, fmt: str = "%H:%M:%S") -> str:
    """What the watcher says about a timestamp: it prints local time.

    The header prints seconds and the footer's finish time does not, so the
    format is the caller's.
    """
    return datetime.fromisoformat(stamp).astimezone().strftime(fmt)


BEGAN = local(STARTED)


def ended(at: str = STARTED, after: int = 7) -> str:
    """The HH:MM a `session_log` started at `at` reports as its finish time.

    The result event carries no clock of its own, so the finish falls back to
    the log's last timestamped event, `after` minutes in: seven for a plain
    `session_log`, more where the caller appended later events.
    """
    moment = datetime.fromisoformat(at) + timedelta(minutes=after)
    return local(moment.isoformat(), "%H:%M")


# The commands that may name a bead, quoted from real sessions. The claim is
# Ralph's first write of a bead, the tag his last, the note Alice's only one.
CLAIM = "bd update agents-ype --claim && git checkout -b feat/x-ype main"
COMMIT = 'git commit -m "feat: name the agent [agents-ype]"'
REVIEW = (
    'bd note agents-ype "Review round 1 started: feat/x-ype'
    ' @ $(git rev-parse --short HEAD)" && git checkout --detach feat/x-ype'
)
PLAIN_NOTE = 'bd note agents-ype "Non-blocking review findings: see agents-3hd"'
# The commit that made the header read `Ralph · mid-log` (agents-8vr): an
# ordinary hyphenated word stands between the subject and the tag, and it is
# bead-shaped.
HYPHENATED_COMMIT = (
    'git commit -m "feat: a result event mid-log does not finish the session'
    ' [agents-716]"'
)


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    """Cut every tie this module has to its environment.

    watch.py keeps the session, the agent and the repeat-collapsing buffer in
    module globals — the session because `follow` rebinds it per log, the agent
    because `main` resolves it once — so each test needs its own. LOG_DIR is
    the one global read from the environment, and it is read at import, so it
    is pinned here rather than deleted from os.environ: without it a suite run
    from Alice's shell, which exports LOOP_LOG_DIR, renames the agent under
    every test that goes through `main`. `bd show` is stubbed rather than
    `lookup_title` patched out, so the header tests still run the real method
    without the suite depending on the issue database. POLL_SECONDS is the
    0.4 s `follow` would otherwise sleep between polls.
    """
    monkeypatch.setattr(watch, "SESSION", watch.Session())
    monkeypatch.setattr(watch, "AGENT", "Ralph")
    monkeypatch.setattr(watch, "LOG_DIR", Path("/tmp/loop-sessions"))
    monkeypatch.setattr(watch, "_last", [None, 0, ""])
    monkeypatch.setattr(watch, "COSTS", {})
    monkeypatch.setattr(watch, "UNPRICED_SESSIONS", {})
    monkeypatch.setattr(watch, "PRICES", None)
    monkeypatch.setattr(watch, "REPLAYING", False)
    monkeypatch.setattr(watch, "POLL_SECONDS", 0)
    monkeypatch.setattr(
        watch.subprocess, "run", lambda *a, **k: SimpleNamespace(stdout="")
    )
    yield
    # main rebinds the bead patterns from --prefix, and a test may too.
    watch.use_prefix(None)


def init_line(model: str = MODEL, cwd: str | None = None) -> str:
    """The session-start event. It carries the model and, as the live logs
    confirm, no timestamp — the start time comes from the first assistant
    event instead. A live one also carries the working directory."""
    event = {"type": "system", "subtype": "init", "model": model}
    if cwd is not None:
        event["cwd"] = cwd
    return json.dumps(event)


# The 2026-10-05 input: an edit of this file whose text quotes a commit.
HEREDOC_TEST_EDIT = """python - <<'EOF'
case = ('git commit -m "wip: x [agents-bqz.3]"', "agents-bqz.3")
EOF"""


def bash_line(command: str, at: str = STARTED) -> str:
    return json.dumps(
        {
            "type": "assistant",
            "timestamp": at,
            "message": {
                "usage": {"output_tokens": 10, "input_tokens": 2},
                "content": [
                    {"type": "tool_use", "name": "Bash", "input": {"command": command}}
                ],
            },
        }
    )


def session_log(
    path: Path,
    *results: str,
    model: str = MODEL,
    at: str = STARTED,
    bead_command: str = CLAIM,
    first: tuple[str, ...] = (),
) -> Path:
    """A log whose model, bead and start time all sit above the live edge.

    Three tool calls spread over seven minutes, so `elapsed` has a real span
    to report, then whatever closing result events the caller asked for. The
    middle call is `bead_command`, the one that names the bead: a claim by
    default, since that is how Ralph opens one. `first` goes above it all,
    where run.sh writes its session line.
    """
    began = datetime.fromisoformat(at)
    path.write_text(
        "\n".join(
            [
                *first,
                init_line(model),
                bash_line("bd ready --assignee=Ralph", at=at),
                bash_line(bead_command, at=(began + timedelta(minutes=2)).isoformat()),
                bash_line(
                    "uv run pytest -q", at=(began + timedelta(minutes=7)).isoformat()
                ),
                *results,
            ]
        )
        + "\n"
    )
    return path


class Stop(Exception):
    """How a test gets out of `follow`, which loops forever by design."""


def paths(*targets: Path):
    """A `path_of` for `follow` that gives it each target in turn, then `Stop`.

    `follow` asks twice per log — once to choose it, once to stay on it for a
    pass of the tail loop — and leaves that loop as soon as the answer changes,
    so two targets drive a `current.jsonl` rollover and one is a plain tail.
    The doubling lives here so a caller counts logs, not polls.
    """
    remaining = [target for target in targets for _ in range(2)]

    def path_of():
        if not remaining:
            raise Stop
        return remaining.pop(0)

    return path_of


# --- the agent name ---------------------------------------------------------


@pytest.mark.parametrize(
    "directory,expected",
    [
        ("/tmp/loop-sessions", "Ralph"),
        ("/tmp/ralph-sessions", "Ralph"),
        ("/tmp/alice-sessions", "Alice"),
        ("/tmp/sessions", "Ralph"),
        ("/var/log", "Ralph"),
        ("/tmp/-sessions", "Ralph"),
    ],
)
def test_agent_name_comes_from_the_log_directory(directory, expected):
    """run.sh gives each loop its own LOOP_LOG_DIR so their `current.jsonl`
    symlinks cannot collide, which makes the directory the one thing that
    already tells the two loops apart."""
    assert watch.agent_name(Path(directory)) == expected


@pytest.mark.parametrize("extra,expected", [([], "Alice"), (["--agent", "Bob"], "Bob")])
def test_the_header_names_the_agent(tmp_path, capsys, monkeypatch, extra, expected):
    """End to end through main: the directory names the agent, --agent wins."""
    log = tmp_path / "20261002-114315.jsonl"
    log.write_text(init_line() + "\n" + bash_line(CLAIM) + "\n")
    monkeypatch.setattr(watch, "LOG_DIR", Path("/tmp/alice-sessions"))

    assert watch.main(["--file", str(log), "--replay", *extra]) == 0
    assert f" {expected} · agents-ype" in capsys.readouterr().out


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
        # Alice's rebased, merge-wait and escalated sessions write `resumed`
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
def test_only_an_unambiguous_command_names_the_bead(command, expected):
    watch.track(json.loads(bash_line(command)), "assistant")
    assert watch.SESSION.bead == expected


def test_a_test_edit_that_quotes_a_commit_does_not_name_the_bead(tmp_path, capsys):
    """The 2026-10-05 log: a resumed session whose first bracketed command was
    a heredoc edit of this file, with a quoted commit in it. The header named
    that fixture's bead for the whole session (agents-ejc)."""
    log = session_log(
        tmp_path / "20261005-175038.jsonl", bead_command=HEREDOC_TEST_EDIT
    )
    with open(log, "a", encoding="utf-8") as fp:
        fp.write(bash_line('git add -A && git commit -m "wip: x [agents-716]"') + "\n")

    assert watch.main(["--file", str(log), "--replay"]) == 0
    assert " Ralph · agents-716" in capsys.readouterr().out


def test_the_first_bead_in_one_log_wins():
    """Within a single log the first bead wins: a session goes on to mention
    other beads after naming its own — Ralph files one, Alice quotes one in a
    finding — and the header must not follow them. The scope is the log, not
    the watcher: a new log gets a new session."""
    watch.track(json.loads(bash_line(CLAIM)), "assistant")
    watch.track(
        json.loads(bash_line('git commit -m "feat: x [agents-zzz]"')), "assistant"
    )
    assert watch.SESSION.bead == "agents-ype"


def test_a_resumed_session_names_the_bead_from_its_commit_tag(tmp_path, capsys):
    """A session that resumes a bead never runs `--claim`, so the commit tag is
    the first command naming the bead at all. The header read `mid-log` through
    the whole of the 2026-10-04 restart because the subject in front of that tag
    held a bead-shaped word (agents-8vr)."""
    log = session_log(
        tmp_path / "20261002-170939.jsonl", bead_command=HYPHENATED_COMMIT
    )

    assert watch.main(["--file", str(log), "--replay"]) == 0
    assert " Ralph \u00b7 agents-716" in capsys.readouterr().out


# --- attaching partway through a session ------------------------------------


def test_attaching_mid_session_catches_up_without_printing(tmp_path, capsys):
    log = session_log(tmp_path / "20261002-114315.jsonl")

    with open(log, encoding="utf-8") as fp:
        assert watch.catch_up(fp) == ""

    session = watch.SESSION
    assert session.model == MODEL
    assert session.bead == "agents-ype"
    assert session.first == datetime.fromisoformat(STARTED)
    assert (session.turns, session.tools) == (3, 3)
    assert capsys.readouterr().out == ""


def test_the_header_after_a_mid_session_attach(tmp_path, capsys):
    """The three values Alice's watcher got wrong, read back off the header."""
    log = session_log(tmp_path / "20261002-114315.jsonl")
    with open(log, encoding="utf-8") as fp:
        watch.catch_up(fp)
    watch.SESSION.name = log.name

    watch.SESSION.header()

    out = capsys.readouterr().out
    assert " Ralph · agents-ype" in out
    assert f"started {BEGAN}" in out, "the header still times the attach"
    assert f" · cc/{MODEL}" in out


def test_follow_catches_up_before_it_tails(tmp_path, capsys):
    """The header is painted from the catch-up, not from the next tool call:
    a quiet session would otherwise keep reporting the attach."""
    log = session_log(tmp_path / "20261002-114315.jsonl")

    with pytest.raises(Stop):
        watch.follow(paths(log))

    out = capsys.readouterr().out
    assert f"── watching {log.name} ──" in out
    assert f"session {log.name} · started {BEGAN} · cc/{MODEL}" in out
    assert "find work" not in out, "the catch-up printed the lines it only counted"


def test_from_start_still_prints_the_whole_log(tmp_path, capsys):
    """Catching up must not swallow the body for the reader who asked for it."""
    log = session_log(tmp_path / "20261002-114315.jsonl")

    with pytest.raises(Stop):
        watch.follow(paths(log), from_start=True)

    assert "find work" in capsys.readouterr().out


def test_a_new_log_replaces_the_header(tmp_path, capsys):
    """run.sh repoints `current.jsonl` every iteration, and the watcher that
    Robert leaves running must move with it. First-bead-wins is scoped to one
    log; carrying it across the hand-over pinned the header to the first bead
    the watcher ever saw, for every bead after it."""
    first = session_log(tmp_path / "20261002-114315.jsonl")
    second = tmp_path / "20261002-131500.jsonl"
    second.write_text(
        init_line(NEXT_MODEL)
        + "\n"
        + bash_line("bd update agents-zzz --claim", at=RESTARTED)
        + "\n"
    )

    with pytest.raises(Stop):
        watch.follow(paths(first, second))

    out = capsys.readouterr().out
    assert " Ralph · agents-zzz" in out, "the header kept the first log's bead"
    assert (
        f"session {second.name} · started {local(RESTARTED)} · cc/{NEXT_MODEL}" in out
    ), "the header still describes the session before this one"
    # The one thing the header does not print, so it needs its own assertion.
    session = watch.SESSION
    assert (session.turns, session.tools) == (1, 1), "totals outlived their log"


def test_catch_up_hands_back_an_unfinished_trailing_line(tmp_path):
    """The file is appended to while this reads it, so the partial last line is
    buffered for `drain`. Seeking to the end instead would skip whatever
    arrived during the catch-up."""
    log = tmp_path / "20261002-114315.jsonl"
    log.write_text(init_line() + "\n" + '{"type":"assis')

    with open(log, encoding="utf-8") as fp:
        tail = watch.catch_up(fp)

    assert tail == '{"type":"assis'
    assert watch.SESSION.model == MODEL


def test_a_malformed_line_in_the_catch_up_does_not_raise(tmp_path):
    """The catch-up needs feed's guard: the watcher runs as a pipeline stage in
    run.sh, where an exception breaks the pipe and kills the session it is only
    supposed to be watching. Not every bad line is a JSON error — a bare `[]`
    parses and then has no `.get`."""
    log = tmp_path / "20261002-114315.jsonl"
    log.write_text(
        "\n".join(["{not json at all}", "[]", "null", init_line(), bash_line(CLAIM)])
        + "\n"
    )

    with open(log, encoding="utf-8") as fp:
        watch.catch_up(fp)

    assert watch.SESSION.model == MODEL
    assert watch.SESSION.bead == "agents-ype"


@pytest.mark.parametrize(
    "marker",
    [
        "started",
        "restarted",
        "resumed after rebase",
        "resumed for merge",
        "resumed after decision from $HUMAN",
    ],
)
def test_the_review_marker_matches_the_one_alice_is_told_to_write(marker):
    """REVIEW_RE quotes prose out of .loop/REVIEWER.md, and nothing else binds the
    two: reword the marker there and the header silently loses Alice's bead.
    So build the command out of the document rather than out of a literal. A
    round that the human resumes after `Review not run` is `restarted`
    (lpe-cd2). A session after a rebase, a merge-wait or a decision writes a
    `resumed` note with the round and the branch sha (lpe-kls)."""
    alice = (ROOT / "REVIEWER.md").read_text()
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
    assert watch.bead_in(command) == "agents-ype"


def test_the_escalated_branch_check_names_only_started_and_restarted():
    """The escalated route compares the branch head with the sha of the newest
    started or restarted note. The resumed notes must not take part (lpe-kls)."""
    alice = (ROOT / "REVIEWER.md").read_text()
    (line,) = [x for x in alice.splitlines() if "**The branch changed**" in x]
    assert "Review round <n> started" in line
    assert "Review round <n> restarted" in line
    assert "resumed" not in line


# --- the bead prefix -------------------------------------------------------
# bd accepts prefixes such as my-app, my_app and app2. With --prefix the
# watcher matches that exact prefix. Without it, a greedy pattern takes the
# last hyphen as the one before the hash (lpe-7fn).


def prefixed_commands(bead: str) -> list[str]:
    return [
        f"bd update {bead} --claim && git checkout -b feat/x main",
        f'git commit -m "feat: x [{bead}]"',
        f'bd note {bead} "Review round 1 started: feat/x @ abc1234"',
    ]


@pytest.mark.parametrize("prefix", ["my-app", "my_app", "app2"])
@pytest.mark.parametrize("hash_", ["abc", "a1b2.3.1"])
def test_an_exact_prefix_names_the_whole_bead(prefix, hash_):
    watch.use_prefix(prefix)
    bead = f"{prefix}-{hash_}"
    for command in prefixed_commands(bead):
        assert watch.bead_in(command) == bead, command


def test_an_exact_prefix_skips_another_prefixs_tag():
    watch.use_prefix("lpe")
    command = 'git commit -m "fix: as in [other-abc] [lpe-abc]"'
    assert watch.bead_in(command) == "lpe-abc"
    assert watch.bead_in('git commit -m "fix: x [other-abc]"') is None


def test_without_a_prefix_the_greedy_pattern_names_a_hyphenated_bead():
    watch.use_prefix(None)
    for command in prefixed_commands("my-app-abc"):
        assert watch.bead_in(command) == "my-app-abc", command


def test_without_a_prefix_the_watcher_warns_once(tmp_path, capsys):
    log = session_log(tmp_path / "20261002-114315.jsonl")
    assert watch.main(["--file", str(log), "--replay"]) == 0
    out = capsys.readouterr().out
    assert out.count(watch.PREFIX_WARNING) == 1


def test_with_a_prefix_the_watcher_does_not_warn(tmp_path, capsys):
    log = session_log(tmp_path / "20261002-114315.jsonl")
    assert watch.main(["--file", str(log), "--replay", "--prefix", "agents"]) == 0
    captured = capsys.readouterr()
    assert watch.PREFIX_WARNING not in captured.out + captured.err
    assert " Ralph · agents-ype" in captured.out


def test_without_a_prefix_summary_warns_on_stderr_only(tmp_path, capsys):
    log = session_log(tmp_path / "20261002-114315.jsonl", result_line())
    assert watch.main(["--summary", str(log), "--agent", "Ralph"]) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out)["bead"] == "agents-ype"
    assert captured.err.count(watch.PREFIX_WARNING) == 1


def test_summary_with_a_prefix_names_a_hyphenated_bead(tmp_path, capsys):
    log = session_log(
        tmp_path / "20261002-114315.jsonl",
        result_line(),
        bead_command="bd update my-app-a1b2.3 --claim",
    )
    assert watch.main(["--summary", str(log), "--prefix", "my-app"]) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out)["bead"] == "my-app-a1b2.3"
    assert captured.err == ""


# --- the title lookup, now that it runs on attach ---------------------------


def test_a_failing_bd_show_cannot_take_the_watcher_down(tmp_path, monkeypatch, capsys):
    """`announce` calls lookup_title from outside feed's never-raise guard. An
    absent `bd` would otherwise crash the watcher on attach, before it printed
    anything — and the watcher must never take down the session it watches."""
    log = session_log(tmp_path / "20261002-114315.jsonl")
    calls = []

    def exploding_run(*args, **kwargs):
        calls.append(kwargs)
        raise FileNotFoundError("bd")

    monkeypatch.setattr(watch.subprocess, "run", exploding_run)

    with pytest.raises(Stop):
        watch.follow(paths(log))

    assert calls[0]["timeout"], "no timeout: a stuck bd would hang the attach"
    assert " Ralph · agents-ype" in capsys.readouterr().out, "header lost the bead"


def test_the_title_is_looked_up_once_per_bead(monkeypatch):
    """Once whether or not it worked. A failed lookup that retried would shell
    out on every repaint, and the pinned header repaints on every line."""
    calls = []

    def empty_run(*args, **kwargs):
        calls.append(kwargs)
        return SimpleNamespace(stdout="")

    monkeypatch.setattr(watch.subprocess, "run", empty_run)
    watch.SESSION.bead = "agents-ype"

    watch.SESSION.lookup_title()
    watch.SESSION.lookup_title()

    assert len(calls) == 1


# --- what a session cost, and that it has ended -----------------------------
#
# Every session log ends in a `result` event carrying total_cost_usd and a
# modelUsage block. Two things come off it: the cost, which no other event
# reports correctly, and the fact that the session is over, which nothing
# reported at all — Alice's watcher still said "working" two days after her
# October 2 review ended.


def result_line(cost=5.38, output=58914, at=None, turns=3):
    """A session's closing event, shaped like the real ones.

    The live logs carry no `timestamp` on this event, so `at` defaults to
    absent and the finish time falls back to the session's last event.
    """
    event = {
        "type": "result",
        "subtype": "success",
        "num_turns": turns,
    }
    if cost is not None:
        event["total_cost_usd"] = cost
    event["modelUsage"] = {
        MODEL: {
            "inputTokens": 146,
            "outputTokens": output,
            "cacheReadInputTokens": 4001019,
            "cacheCreationInputTokens": 249568,
            "costUSD": cost,
        }
    }
    if at:
        event["timestamp"] = at
    return json.dumps(event)


# What a mid-session result really looks like, quoted from
# /tmp/ralph-sessions/20261002-113222.jsonl: a background task posts a result
# carrying a running total, then the agent works on for another hundred lines.
# The session counts as finished from that result (lpe-cpr). Append it to a `session_log` to put a
# result in the middle of one.
RESUMED = (
    result_line(cost=1.20, output=100),
    bash_line(
        "uv run pytest -q",
        at=(datetime.fromisoformat(STARTED) + timedelta(minutes=12)).isoformat(),
    ),
)


# Claude Code 2.1.322 writes this bookkeeping event after the final result,
# shaped after /tmp/todo-open-0-ralph-sessions/20261112-141629.jsonl (lpe-cpr).
# It carries a clock well past the result, so a finish or an elapsed time read
# off it would be wrong.
COMMAND_LIFECYCLE = json.dumps(
    {
        "type": "command_lifecycle",
        "state": "completed",
        "timestamp": (
            datetime.fromisoformat(STARTED) + timedelta(minutes=20)
        ).isoformat(),
    }
)

# Two results, the shape of /tmp/combat-simulator-ralph-sessions/
# 20261128-145437.jsonl: a /simplify wakeup started a second turn. The cost is
# cumulative for the session; the turns are per result.
TWO_RESULTS = (
    result_line(cost=2.57, turns=42),
    RESUMED[1],
    result_line(cost=2.75, turns=6),
)


def feed_log(path: Path) -> None:
    """Read a whole log through the catch-up, which is what an attaching
    watcher does — and the only path that reaches an already-ended session."""
    watch.SESSION.name = path.name
    with open(path, encoding="utf-8") as fp:
        watch.catch_up(fp)


def test_the_footer_shows_the_session_cost_and_the_watcher_total(tmp_path):
    feed_log(session_log(tmp_path / "20261002-114315.jsonl", result_line()))

    totals = watch.SESSION.totals()
    assert "session $5.38 est." in totals
    assert "watcher $5.38 est. over 1 sessions" in totals


def test_before_any_result_the_cost_is_promised_not_shown(tmp_path):
    """A live session has no exact figure yet, and watch.py will not estimate
    one: the assistant events undercount output by roughly a quarter of the
    cost, and a price table here would drift against the API's."""
    feed_log(session_log(tmp_path / "20261002-114315.jsonl"))

    totals = watch.SESSION.totals()
    assert "session cost at end" in totals
    assert "watcher $0.00 est. over 0 sessions" in totals


def test_a_repeated_result_event_counts_once(tmp_path):
    """Background tasks re-report a running total, so one log can hold several
    result events. The last one replaces the session's cost; adding them would
    bill the watcher several times for one session."""
    feed_log(
        session_log(
            tmp_path / "20261002-114315.jsonl",
            result_line(cost=2.00),
            result_line(cost=5.38),
        )
    )

    totals = watch.SESSION.totals()
    assert "session $5.38 est." in totals
    assert "watcher $5.38 est. over 1 sessions" in totals


def test_two_logs_in_sequence_add_up(tmp_path):
    """The watcher total spans the rollover; the session figure does not.
    Session is recreated per log, so the total cannot live on it."""
    first = session_log(tmp_path / "20261002-114315.jsonl", result_line(cost=2.00))
    second = session_log(
        tmp_path / "20261002-131500.jsonl",
        result_line(cost=5.38),
        model=NEXT_MODEL,
        at=RESTARTED,
    )

    with pytest.raises(Stop):
        watch.follow(paths(first, second))

    totals = watch.SESSION.totals()
    assert "session $5.38 est." in totals, "the session figure outlived its log"
    assert "watcher $7.38 est. over 2 sessions" in totals


def test_the_output_counter_comes_from_the_result_event(tmp_path):
    """The assistant events report output tokens that are hundreds against the
    result's tens of thousands, so the footer's `k out` was wrong all along.
    Until the result arrives the assistant-event sum is all there is."""
    log = session_log(tmp_path / "20261002-114315.jsonl", result_line(output=58914))

    feed_log(session_log(tmp_path / "20261002-110000.jsonl"))
    assert watch.SESSION.output == 30, "three assistant events at 10 output each"

    watch.SESSION = watch.Session(log.name)
    feed_log(log)
    assert watch.SESSION.output == 58914


def test_a_result_without_a_cost_adds_nothing(tmp_path):
    """An older CLI reports no total_cost_usd. The watcher must not raise, and
    must not count the session at a cost it does not know."""
    feed_log(session_log(tmp_path / "20261002-114315.jsonl", result_line(cost=None)))

    assert "watcher $0.00 est. over 0 sessions" in watch.SESSION.totals()


# --- a finished session says so ---------------------------------------------


def test_the_phase_line_says_working_until_the_result_arrives(tmp_path):
    """The phase where the session has reached one, `working` where it has
    not — a watcher that attached mid-session has counted the log without
    classifying any of it."""
    feed_log(session_log(tmp_path / "20261002-114315.jsonl"))
    assert watch.SESSION.phase_line() == "working"

    watch.SESSION.phase = "PHASE 2 run tests"
    assert watch.SESSION.phase_line() == "PHASE 2 run tests"


def test_the_phase_line_says_finished_after_the_result(tmp_path):
    """Alice's watcher read `working` for two days after her session ended,
    because nothing in the stream was marking a session as over."""
    feed_log(session_log(tmp_path / "20261002-114315.jsonl", result_line()))

    line = watch.SESSION.phase_line()
    assert line.startswith(f"finished {ended()}")
    assert line.endswith("ago · waiting for the next session")


@pytest.mark.parametrize(
    "seconds,expected",
    [
        (0, "0m"),
        (59, "0m"),
        (90, "1m"),
        (59 * 60, "59m"),
        (60 * 60, "1h 0m"),
        (64 * 60, "1h 4m"),
        (23 * 3600 + 59 * 60, "23h 59m"),
        (24 * 3600, "1d 0h"),
        (2 * 86400 + 3 * 3600, "2d 3h"),
        (-30, "0m"),
    ],
)
def test_the_age_renders_in_each_unit_range(seconds, expected):
    """Whole minutes under an hour, then hours and minutes, then days and
    hours. A clock that has gone backwards reads 0m rather than negative."""
    since = datetime.fromisoformat(STARTED)
    assert watch.age_since(since, since + timedelta(seconds=seconds)) == expected


def test_the_age_keeps_counting_while_the_watcher_waits(tmp_path):
    """The age is read from the clock each time the line is built, not frozen
    when the result arrived, so a repaint alone keeps it current. Back-date
    the finish rather than patch the clock: the real clock is the point."""
    feed_log(session_log(tmp_path / "20261002-114315.jsonl", result_line()))

    watch.SESSION.result_at = datetime.now().astimezone() - timedelta(
        hours=2, minutes=5
    )

    assert "2h 5m ago" in watch.SESSION.phase_line()


def test_the_elapsed_time_stops_at_the_last_event(tmp_path):
    """Elapsed means the session's own length. It must not keep growing into
    the wait for the next session."""
    feed_log(session_log(tmp_path / "20261002-114315.jsonl", result_line()))
    assert watch.SESSION.elapsed() == "7m00s", "the log's own span"

    watch.track(json.loads(result_line()), "result")

    assert watch.SESSION.elapsed() == "7m00s"


def test_a_session_is_finished_from_its_first_result_whatever_follows(tmp_path):
    """Any result closes the session, at the time of the last one read. A rule
    that needed the result to be the last event missed every session whose CLI
    wrote bookkeeping after it (lpe-cpr), and the TUI and --summary must agree."""
    feed_log(session_log(tmp_path / "20261002-113222.jsonl", *RESUMED))

    assert watch.SESSION.phase_line().startswith(f"finished {ended()}")


def test_a_command_lifecycle_event_after_the_result_keeps_it_finished(tmp_path):
    feed_log(
        session_log(
            tmp_path / "20261002-114315.jsonl", result_line(), COMMAND_LIFECYCLE
        )
    )

    assert watch.SESSION.phase_line().startswith(f"finished {ended()}")
    assert watch.SESSION.elapsed() == "7m00s", "the time runs to the result"


def test_the_finish_time_comes_from_the_last_event_not_the_first_result(tmp_path):
    """The finish is the last result's, which reads the time off the work
    that came before it, and the cost is still the last result's rather than
    the sum."""
    feed_log(session_log(tmp_path / "20261002-113222.jsonl", *RESUMED, result_line()))

    assert watch.SESSION.phase_line().startswith(f"finished {ended(after=12)}")
    assert "session $5.38 est." in watch.SESSION.totals()


def test_several_result_events_use_the_last_ones_timestamp(tmp_path):
    feed_log(
        session_log(
            tmp_path / "20261002-114315.jsonl",
            result_line(at=STARTED),
            result_line(at=RESTARTED),
        )
    )

    assert watch.SESSION.phase_line().startswith(
        f"finished {local(RESTARTED, '%H:%M')}"
    )


def test_replay_prints_the_finish_time_without_an_age(tmp_path, capsys):
    """--replay reads a log that ended long ago; `3d 4h ago · waiting for the
    next session` would describe the watcher, which has already exited."""
    log = session_log(tmp_path / "20261002-114315.jsonl", result_line())

    assert watch.main(["--file", str(log), "--replay"]) == 0

    out = capsys.readouterr().out
    assert f" finished {ended()}" in out
    assert "ago" not in out
    assert "session $5.38 est." in out, "the plain footer must print the cost too"


# --- the session line and the Codex engine (agents-b86) ---------------------
#
# Alice can review on Codex instead of Claude, so one watcher now reads two
# event vocabularies. Codex's JSON names no model and carries no timestamps at
# all, so run.sh writes both into a `loop.session` line at the top of every
# log — for both engines, because the start time is worth having either way.

CODEX_MODEL = "gpt-5.1-codex"
# The exact shape run.sh writes: `date +%Y-%m-%dT%H:%M:%S%z`, offset without a
# colon. Python 3.13's fromisoformat reads it; an older one would not.
CODEX_STARTED = "2026-10-05T14:30:12-0500"
# Earlier than the first assistant event of a `session_log`, so a test can tell
# a start time read off the session line from one read off the stream.
EARLY = (datetime.fromisoformat(STARTED) - timedelta(minutes=5)).isoformat()
# The same note as Codex reports it: one command, no shell chaining. Derived
# from REVIEW rather than retyped, so the marker stays tied to the REVIEWER.md
# prose that `test_the_review_marker_matches_the_one_alice_is_told_to_write`
# pins — reword it there and the Codex half of the watcher fails too.
CODEX_REVIEW = REVIEW.split(" && ")[0]


def session_line(
    engine: str = "codex",
    model: str = "",
    started: str = CODEX_STARTED,
    kind: str = "loop.session",
):
    """run.sh's first line: which engine wrote the log, its model, its start."""
    return json.dumps(
        {
            "type": kind,
            "engine": engine,
            "model": model,
            "started": started,
        }
    )


def codex_command(command: str, *, kind: str = "item.started", exit_code=None) -> str:
    """A `command_execution` item, as `codex exec --json` reports it."""
    return json.dumps(
        {
            "type": kind,
            "item": {
                "id": "item_0",
                "type": "command_execution",
                "command": command,
                "aggregated_output": "",
                "exit_code": exit_code,
                "status": "in_progress" if kind == "item.started" else "completed",
            },
        }
    )


def codex_message(text: str) -> str:
    return json.dumps(
        {
            "type": "item.completed",
            "item": {"id": "item_1", "type": "agent_message", "text": text},
        }
    )


def codex_usage(inputs=32697, cached=24576, output=47, reasoning=0) -> str:
    """`turn.completed`, which closes a Codex session and fills its footer."""
    return json.dumps(
        {
            "type": "turn.completed",
            "usage": {
                "input_tokens": inputs,
                "cached_input_tokens": cached,
                "cache_write_input_tokens": 0,
                "output_tokens": output,
                "reasoning_output_tokens": reasoning,
            },
        }
    )


CODEX_SAYS = "The gate passes on the branch HEAD."


def codex_log(path: Path, *extra: str, model: str = "") -> Path:
    """A Codex session log: the session line, a thread, Alice's note, a message."""
    path.write_text(
        "\n".join(
            [
                session_line(model=model),
                json.dumps({"type": "thread.started", "thread_id": "th_1"}),
                json.dumps({"type": "turn.started"}),
                codex_command(CODEX_REVIEW),
                codex_command(CODEX_REVIEW, kind="item.completed", exit_code=0),
                codex_message(CODEX_SAYS),
                *extra,
            ]
        )
        + "\n"
    )
    return path


def replay_codex(tmp_path: Path) -> None:
    """Replay a finished Codex log through main, the way --replay reads one.

    Four tests ask what a replay does and only differ in what they then read
    back, so the log and the invocation live here rather than in each of them.
    """
    log = codex_log(tmp_path / "20261005-143012.jsonl", codex_usage())

    assert watch.main(["--file", str(log), "--replay"]) == 0


def test_the_session_line_gives_the_header_its_model_and_start(tmp_path, capsys):
    """The two values a Codex stream never reports, read back off the header —
    including for a watcher that attached after the line scrolled past."""
    feed_log(codex_log(tmp_path / "20261005-143012.jsonl", model=CODEX_MODEL))

    watch.SESSION.header()

    out = capsys.readouterr().out
    assert " Ralph · agents-ype" in out
    assert f"started {local(CODEX_STARTED)}" in out
    assert f" · codex/{CODEX_MODEL}" in out


@pytest.mark.parametrize("kind", ["loop.session", "ralph.session"])
def test_both_session_line_types_are_read(tmp_path, kind):
    """run.sh writes `loop.session` (lpe-wh5). A log written before the rename
    starts with `ralph.session`, and still shows its engine, model and start."""
    log = tmp_path / "20261005-143012.jsonl"
    log.write_text(session_line(model=CODEX_MODEL, kind=kind) + "\n")

    feed_log(log)

    assert watch.SESSION.engine == "codex"
    assert watch.SESSION.model == CODEX_MODEL
    assert watch.SESSION.first == datetime.fromisoformat(CODEX_STARTED)


def test_a_codex_session_with_no_model_says_so(tmp_path, capsys):
    """run.sh passes no -m unless LOOP_MODEL is set, so the model really is
    unknown here — and `model ?` would read as a watcher that lost it."""
    feed_log(codex_log(tmp_path / "20261005-143012.jsonl"))

    watch.SESSION.header()

    assert " · codex/codex default" in capsys.readouterr().out


def test_a_claude_log_takes_its_start_from_the_session_line_too(tmp_path):
    """run.sh writes the line for both engines. The init event still names the
    model on a Claude log, and the start now predates the first tool call."""
    log = tmp_path / "20261005-143012.jsonl"
    log.write_text(
        "\n".join(
            [session_line(engine="claude", model=MODEL, started=EARLY), init_line()]
        )
        + "\n"
        + bash_line(CLAIM)
        + "\n"
    )

    feed_log(log)

    assert watch.SESSION.engine == "claude"
    assert watch.SESSION.model == MODEL
    assert watch.SESSION.first == datetime.fromisoformat(EARLY)


def test_a_log_without_a_session_line_is_read_as_claude(tmp_path):
    """Every log written before this change, and any log from an older run.sh."""
    feed_log(session_log(tmp_path / "20261002-114315.jsonl", result_line()))

    assert watch.SESSION.engine == "claude"
    assert "session $5.38 est." in watch.SESSION.totals()


def test_a_codex_log_renders_its_bead_commands_and_messages(tmp_path, capsys):
    """The header's bead comes from the same `Review round <n> started` note on
    either engine: Codex reports it as a command, so it goes through bead_in."""
    replay_codex(tmp_path)

    out = capsys.readouterr().out
    assert " Ralph · agents-ype" in out
    assert "Review round 1 started" in out, "the command line never printed"
    assert CODEX_SAYS in out, "Alice's own narration never printed"


def test_the_codex_footer_shows_tokens_and_no_cost(tmp_path):
    """A ChatGPT plan bills no per-session figure, so the footer says so rather
    than promising one that never arrives."""
    feed_log(
        codex_log(
            tmp_path / "20261005-143012.jsonl",
            codex_usage(output=58914, reasoning=4096),
        )
    )

    totals = watch.SESSION.totals()
    assert "58.9k out" in totals
    assert "4.1k think" in totals
    assert "33k ctx (25k cached)" in totals
    assert "no cost (ChatGPT plan)" in totals
    assert "session $" not in totals, "a Codex session was given a dollar figure"


def test_turn_completed_marks_a_codex_session_finished(tmp_path):
    feed_log(codex_log(tmp_path / "20261005-143012.jsonl", codex_usage()))

    line = watch.SESSION.phase_line()
    assert line.startswith("finished ")
    assert line.endswith("ago · waiting for the next session")


def test_a_codex_session_that_works_on_past_a_turn_is_finished(tmp_path):
    """The same rule the Claude result event follows: any closing event closes
    the log, whatever follows it."""
    feed_log(
        codex_log(
            tmp_path / "20261005-143012.jsonl",
            codex_usage(),
            codex_command("uv run pytest -q"),
        )
    )

    assert watch.SESSION.phase_line().startswith("finished ")


def test_the_totals_count_codex_sessions_apart_from_the_dollar_total(tmp_path):
    """COSTS holds dollar figures only: a 0 for a Codex session would dilute
    `over N sessions`, which is what the dollar total is averaged over."""
    claude = session_log(tmp_path / "20261002-114315.jsonl", result_line(cost=1.20))
    codex = codex_log(tmp_path / "20261005-143012.jsonl", codex_usage())

    with pytest.raises(Stop):
        watch.follow(paths(claude, codex))

    totals = watch.SESSION.totals()
    assert "watcher $1.20 est. over 1 sessions" in totals
    assert "1 Codex sessions (no cost)" in totals


def test_a_failing_codex_command_is_called_out(tmp_path, capsys):
    """`item.started` prints every command; only a non-zero exit prints twice."""
    log = codex_log(
        tmp_path / "20261005-143012.jsonl",
        codex_command("uv run pytest -q", kind="item.completed", exit_code=1),
        codex_usage(),
    )

    assert watch.main(["--file", str(log), "--replay"]) == 0

    out = capsys.readouterr().out
    assert "FAILED" in out
    assert "exit 1" in out


def test_an_unrecorded_codex_event_is_ignored(tmp_path):
    """The design lists the event shapes it recorded; anything else is a guess,
    and a later codex-cli will add shapes this watcher has never seen."""
    feed_log(
        codex_log(
            tmp_path / "20261005-143012.jsonl",
            json.dumps(
                {"type": "item.completed", "item": {"type": "reasoning", "text": "x"}}
            ),
            json.dumps({"type": "nonsense.event"}),
            codex_usage(),
        )
    )

    assert watch.SESSION.bead == "agents-ype"
    assert watch.SESSION.engine == "codex"


def test_replaying_a_codex_log_invents_no_clock_times(tmp_path, capsys):
    """Codex events carry no clock, so the live view stamps them as they
    arrive. A replay's arrival time is the replay's, not the session's, and a
    plausible wrong time is worse than none."""
    replay_codex(tmp_path)

    body = [
        line
        for line in capsys.readouterr().out.splitlines()
        if "note " in line or "says " in line
    ]
    assert body, "the replay printed no body lines at all"
    for line in body:
        assert not re.match(r"\s*\d\d:\d\d", line), f"invented a clock time: {line!r}"


def test_a_live_codex_session_reports_how_long_it_has_been_running(tmp_path):
    """No Codex event carries a clock, so nothing advances the session's last
    seen moment and the footer's elapsed time would read `?` for the whole
    run. The live view already stamps Codex body lines as they arrive, and the
    footer reads the same clock."""
    feed_log(codex_log(tmp_path / "20261005-143012.jsonl"))

    assert watch.SESSION.last is not None
    assert not watch.SESSION.totals().startswith("?")


def test_replaying_a_codex_log_claims_no_elapsed_time(tmp_path):
    """The other half of the same rule: a replay's clock is its own, not the
    session's, so it reports the duration it does not know as `?`."""
    replay_codex(tmp_path)

    assert watch.SESSION.totals().startswith("? · ")


def test_replaying_a_codex_log_prints_no_finish_time(tmp_path, capsys):
    """The same rule again, in the footer. `turn.completed` carries no clock,
    so a replay that fell back to its own printed a finish an hour before the
    start the session line gave, next to an elapsed time of `?`."""
    replay_codex(tmp_path)

    assert watch.SESSION.finished is None
    assert "finished " not in capsys.readouterr().out


# --- the cost note run.sh writes ----------------------------------------------
# An agent cannot record its own cost: the figure arrives in the closing event,
# after the agent has exited. run.sh reads it back with --summary once the
# session is over and appends the note to the bead (lpe-q5k).


def summary_of(log: Path, *, agent: str = "Ralph", capsys) -> dict:
    """Run --summary through main, the way run.sh calls it, and parse its JSON."""
    assert watch.main(["--summary", str(log), "--agent", agent]) == 0
    return json.loads(capsys.readouterr().out)


def test_a_finished_claude_session_gets_a_cost_note(tmp_path, capsys):
    summary = summary_of(
        session_log(tmp_path / "20261002-114315.jsonl", result_line()), capsys=capsys
    )

    assert summary["bead"] == "agents-ype"
    assert summary["cost"] == 5.38
    assert summary["closed"] is True
    assert summary["note"] == (
        f"Session cost: Ralph, cc/{MODEL}, $5.38 est., 7m00s wall, 3 turns,"
        " 58.9k out, 0.0k think, 0k ctx"
    )


def test_a_reviewer_session_names_its_bead_from_the_review_note(tmp_path, capsys):
    log = session_log(
        tmp_path / "20261002-114315.jsonl", result_line(), bead_command=REVIEW
    )

    summary = summary_of(log, agent="Alice", capsys=capsys)

    assert summary["bead"] == "agents-ype"
    assert summary["note"].startswith("Session cost: Alice, ")


def test_a_session_that_never_closed_gets_no_note(tmp_path, capsys):
    """A crash or a timeout leaves no closing event, and a partial figure on
    the bead would read as the whole session's."""
    summary = summary_of(session_log(tmp_path / "20261002-114315.jsonl"), capsys=capsys)

    assert summary["closed"] is False
    assert summary["note"] is None


def test_a_result_followed_by_a_command_lifecycle_event_gets_a_note(tmp_path, capsys):
    """Claude Code 2.1.322 writes a command_lifecycle event after the final
    result, and the coder's cost note went missing (lpe-cpr)."""
    log = session_log(
        tmp_path / "20261002-114315.jsonl", result_line(), COMMAND_LIFECYCLE
    )

    summary = summary_of(log, capsys=capsys)

    assert summary["closed"] is True
    assert (
        summary["note"]
        == summary_of(
            session_log(tmp_path / "20261002-120000.jsonl", result_line()),
            capsys=capsys,
        )["note"]
    ), "the trailing event changed the note"


def test_bookkeeping_without_a_result_gets_no_note(tmp_path, capsys):
    log = session_log(tmp_path / "20261002-114315.jsonl", COMMAND_LIFECYCLE)

    summary = summary_of(log, capsys=capsys)

    assert summary["closed"] is False
    assert summary["note"] is None


def test_two_results_give_the_last_cost_the_summed_turns_and_the_last_time(
    tmp_path, capsys
):
    log = session_log(tmp_path / "20261002-114315.jsonl", *TWO_RESULTS)

    summary = summary_of(log, capsys=capsys)

    assert summary["closed"] is True
    assert summary["cost"] == 2.75
    assert summary["turns"] == 48
    assert summary["elapsed"] == "12m00s"
    assert "$2.75 est., 12m00s wall, 48 turns" in summary["note"]


def test_the_last_result_sets_the_cost(tmp_path, capsys):
    log = session_log(
        tmp_path / "20261002-114315.jsonl", *RESUMED, result_line(cost=7.10)
    )

    summary = summary_of(log, capsys=capsys)

    assert summary["cost"] == 7.10
    assert "$7.10 est." in summary["note"]


def test_a_session_without_a_bead_still_gets_its_note(tmp_path, capsys):
    """A resumed session can finish without claiming, tagging or reviewing.
    The note is still written; run.sh supplies the bead it knows the agent held."""
    log = session_log(
        tmp_path / "20261002-114315.jsonl", result_line(), bead_command="git status"
    )

    summary = summary_of(log, capsys=capsys)

    assert summary["bead"] is None
    assert summary["note"].startswith("Session cost: Ralph, ")


def test_a_codex_session_reports_tokens_and_no_cost(tmp_path, capsys):
    log = codex_log(
        tmp_path / "20261005-143012.jsonl",
        codex_usage(output=4200, reasoning=1300),
        model=CODEX_MODEL,
    )

    summary = summary_of(log, agent="Alice", capsys=capsys)

    assert summary["bead"] == "agents-ype"
    assert summary["cost"] is None
    assert summary["note"] == (
        f"Session cost: Alice, codex/{CODEX_MODEL}, no cost reported (ChatGPT plan),"
        " 1 turns, 4.2k out, 1.3k think, 33k ctx (25k cached)"
    )


# --- the fw engine (lpe-6v6.1) -------------------------------------------------
# fw runs Claude Code against a Fireworks model, so its log is a Claude log
# after the session line. Claude Code has no price for a Fireworks model, so
# its dollar figure is wrong, and the watcher must not report or total it.

FW_MODEL = "deepseek-flash-latest[1m]"


def fw_log(path: Path, *results: str) -> Path:
    """A Claude stream-json log that run.sh started with an fw session line."""
    return session_log(
        path,
        *results,
        model=FW_MODEL,
        first=(session_line(engine="fw", model=FW_MODEL, started=EARLY),),
    )


def test_an_fw_log_replays_as_a_claude_log(tmp_path, capsys):
    log = fw_log(tmp_path / "20261105-101500.jsonl", result_line(cost=3.10))

    assert watch.main(["--file", str(log), "--replay"]) == 0

    out = capsys.readouterr().out
    assert " Ralph · agents-ype" in out
    assert f" · cc@fw/{FW_MODEL}" in out
    assert "bd ready --assignee=Ralph" in out, "the Claude events never printed"
    assert watch.SESSION.engine == "fw"
    assert watch.SESSION.turns == 3


def test_an_fw_session_note_says_cost_unknown_and_keeps_the_tokens(tmp_path, capsys):
    log = fw_log(tmp_path / "20261105-101500.jsonl", result_line(cost=3.10))

    summary = summary_of(log, capsys=capsys)

    assert summary["bead"] == "agents-ype"
    assert summary["cost"] is None
    assert summary["note"] == (
        f"Session cost: Ralph, cc@fw/{FW_MODEL}, cost unknown (fw),"
        " model not in prices.json, 12m00s wall,"
        " 3 turns, 58.9k out, 0.0k think, 0k ctx"
    )


def test_the_fw_footer_shows_no_dollar_figure(tmp_path):
    feed_log(fw_log(tmp_path / "20261105-101500.jsonl", result_line(cost=3.10)))

    totals = watch.SESSION.totals()
    assert "cost unknown (fw)" in totals
    assert "session $" not in totals, "an fw session was given a dollar figure"


def test_the_totals_count_fw_sessions_apart_from_the_dollar_total(tmp_path):
    claude = session_log(tmp_path / "20261002-114315.jsonl", result_line(cost=1.20))
    fw = fw_log(tmp_path / "20261105-101500.jsonl", result_line(cost=3.10))

    with pytest.raises(Stop):
        watch.follow(paths(claude, fw))

    totals = watch.SESSION.totals()
    assert "watcher $1.20 est. over 1 sessions" in totals
    assert "1 fw sessions (cost unknown)" in totals


# --- the fw cost estimate (lpe-6v6.2) -----------------------------------------
# Claude Code has no price for a Fireworks model, so watch.py prices an fw
# session itself: the result event's modelUsage token counts times the rates in
# loop/prices.json. Fireworks' Anthropic endpoint reports input_tokens without
# the cache reads, so each count is billed once at its own rate.

FW_PRICES = {
    "deepseek-flash-latest": {
        "provider": "fireworks",
        "input": 1.00,
        "cached_input": 0.10,
        "output": 2.00,
        "checked": "2026-11-05",
    },
    "priced-with-writes": {
        "provider": "fireworks",
        "input": 1.00,
        "cached_input": 0.10,
        "cache_write": 1.50,
        "output": 2.00,
        "checked": "2026-11-01",
    },
    "gpt-5": {
        "provider": "openai",
        "input": 1.00,
        "cached_input": 0.10,
        "output": 2.00,
        "checked": "2026-11-05",
    },
}


@pytest.fixture
def fw_prices(tmp_path, monkeypatch):
    """A prices.json with round rates, so each test can state its exact figure."""
    path = tmp_path / "prices.json"
    path.write_text(json.dumps(FW_PRICES))
    monkeypatch.setattr(watch, "PRICES_PATH", path)
    return path


def usage(inputs=0, cached=0, written=0, output=0) -> dict:
    """One modelUsage entry, as Claude Code writes it in the result event."""
    return {
        "inputTokens": inputs,
        "outputTokens": output,
        "cacheReadInputTokens": cached,
        "cacheCreationInputTokens": written,
    }


def fw_result(**models: dict) -> str:
    """A closing result event whose modelUsage holds the given models.

    Claude Code's own total_cost_usd is there and wrong, as on a real fw log.
    """
    return json.dumps(
        {
            "type": "result",
            "subtype": "success",
            "total_cost_usd": 99.0,
            "modelUsage": models,
        }
    )


def test_prices_json_has_the_default_fw_model():
    prices = json.loads((ROOT / "prices.json").read_text())

    entry = prices["deepseek-flash-latest"]
    assert entry["provider"] == "fireworks"
    for key in ("input", "cached_input", "output"):
        assert isinstance(entry[key], (int, float)), key
    assert datetime.strptime(entry["checked"], "%Y-%m-%d")


def test_every_price_entry_is_complete():
    prices = json.loads((ROOT / "prices.json").read_text())

    for model, entry in prices.items():
        assert entry["provider"] in ("fireworks", "openai", "google"), model
        for key in ("input", "cached_input", "output"):
            assert entry[key] >= 0, (model, key)
        assert datetime.strptime(entry["checked"], "%Y-%m-%d"), model


def test_the_real_table_prices_the_default_fw_model():
    assert watch.estimate("fireworks", FW_MODEL, inputs=1) is not None


def test_an_fw_note_estimates_from_the_token_counts(tmp_path, capsys, fw_prices):
    # 1M input at $1 + 4M cache reads at $0.10 + 0.5M output at $2 = $2.40.
    # Counting the cache reads as input too would give $6.40.
    result = fw_result(
        **{FW_MODEL: usage(inputs=1_000_000, cached=4_000_000, output=500_000)}
    )
    log = fw_log(tmp_path / "20261105-101500.jsonl", result)

    summary = summary_of(log, capsys=capsys)

    assert summary["cost"] == pytest.approx(2.40)
    assert summary["note"] == (
        f"Session cost: Ralph, cc@fw/{FW_MODEL}, $2.40 est."
        " (Fireworks prices of 2026-11-05), 12m00s wall,"
        " 3 turns, 500.0k out, 0.0k think, 0k ctx"
    )


def test_cache_writes_bill_at_their_own_rate_or_as_input(fw_prices):
    # The second model has a cache_write rate: 1M writes at $1.50.
    # The first has none, so its 1M writes bill as input at $1.00.
    tokens = {"inputs": 1_000_000, "written": 1_000_000}

    assert watch.estimate("fireworks", "deepseek-flash-latest", **tokens) == (
        pytest.approx(2.00),
        "2026-11-05",
    )
    assert watch.estimate("fireworks", "priced-with-writes", **tokens) == (
        pytest.approx(2.50),
        "2026-11-01",
    )


def test_a_subagent_model_adds_to_the_session_estimate(tmp_path, fw_prices):
    result = fw_result(
        **{
            FW_MODEL: usage(inputs=1_000_000),
            "priced-with-writes": usage(output=1_000_000),
        }
    )
    feed_log(fw_log(tmp_path / "20261105-101500.jsonl", result))

    assert watch.SESSION.cost == pytest.approx(3.00)
    # Two price dates: the note gives the older one.
    assert watch.SESSION.prices_of == "2026-11-01"


def test_a_bracketed_suffix_finds_the_base_entry(fw_prices):
    assert watch.estimate("fireworks", "deepseek-flash-latest[1m]", output=1) == (
        pytest.approx(2.00 / 1_000_000),
        "2026-11-05",
    )
    assert watch.estimate("fireworks", "deepseek-flash-latest[1m][x]", output=1) is None


def test_another_providers_entry_does_not_price_the_model(fw_prices):
    assert watch.estimate("fireworks", "gpt-5", inputs=1) is None


def test_a_model_missing_from_the_table_leaves_the_cost_unknown(
    tmp_path, capsys, fw_prices
):
    result = fw_result(**{"kimi-fast-latest": usage(inputs=1_000_000)})
    log = fw_log(tmp_path / "20261105-101500.jsonl", result)

    summary = summary_of(log, capsys=capsys)

    assert summary["cost"] is None
    assert summary["note"].startswith(
        f"Session cost: Ralph, cc@fw/{FW_MODEL}, cost unknown (fw),"
        " model not in prices.json, 12m00s wall,"
    )


def test_one_unpriced_model_leaves_the_whole_session_unknown(tmp_path, fw_prices):
    result = fw_result(
        **{FW_MODEL: usage(inputs=1_000_000), "kimi-fast-latest": usage(inputs=1)}
    )
    feed_log(fw_log(tmp_path / "20261105-101500.jsonl", result))

    assert watch.SESSION.cost is None
    assert "cost unknown (fw)" in watch.SESSION.totals()


def test_without_prices_json_the_note_still_writes(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(watch, "PRICES_PATH", tmp_path / "missing.json")
    result = fw_result(**{FW_MODEL: usage(inputs=1_000_000)})
    log = fw_log(tmp_path / "20261105-101500.jsonl", result)

    assert watch.main(["--summary", str(log), "--agent", "Ralph"]) == 0

    captured = capsys.readouterr()
    summary = json.loads(captured.out)
    assert summary["cost"] is None
    assert "cost unknown (fw), model not in prices.json" in summary["note"]
    assert captured.err.count("every estimated cost is unknown") == 1, captured.err


def test_an_unreadable_prices_json_warns_once(tmp_path, capsys, monkeypatch):
    bad = tmp_path / "prices.json"
    bad.write_text("{ not json")
    monkeypatch.setattr(watch, "PRICES_PATH", bad)

    assert watch.estimate("fireworks", FW_MODEL, inputs=1) is None
    assert watch.estimate("fireworks", FW_MODEL, inputs=1) is None

    assert capsys.readouterr().err.count("every estimated cost is unknown") == 1


def test_a_malformed_entry_is_no_price(tmp_path, monkeypatch):
    bad = tmp_path / "prices.json"
    bad.write_text(json.dumps({FW_MODEL: {"provider": "fireworks", "input": "x"}}))
    monkeypatch.setattr(watch, "PRICES_PATH", bad)

    assert watch.estimate("fireworks", FW_MODEL, inputs=1) is None


def test_the_watcher_total_includes_a_priced_fw_session(tmp_path, fw_prices):
    claude = session_log(tmp_path / "20261002-114315.jsonl", result_line(cost=1.20))
    fw = fw_log(
        tmp_path / "20261105-101500.jsonl",
        fw_result(**{FW_MODEL: usage(output=1_000_000)}),
    )

    with pytest.raises(Stop):
        watch.follow(paths(claude, fw))

    totals = watch.SESSION.totals()
    assert "session $2.00 est." in totals
    assert "watcher $3.20 est. over 2 sessions" in totals
    assert "fw sessions" not in totals, "a priced fw session was counted apart"


def test_the_cost_note_is_not_a_status_marker():
    """CODER.md and REVIEWER.md route on the last status marker in a bead's
    notes, and the cost note always lands after the agent's own. None of the
    markers the prompts route on may start the way the note does."""
    prompts = (ROOT / "CODER.md").read_text() + (ROOT / "REVIEWER.md").read_text()
    markers = set(re.findall(r'bd note <id> "([A-Z][a-z]+(?: [a-z]+)?)', prompts))

    assert markers, "found no markers to compare against"
    assert not any("Session cost:".startswith(marker) for marker in markers)
    assert "Session cost" not in markers


# --- the harness label (lpe-6v6.6) -------------------------------------------
# One label, <harness>[@<provider>]/<model>, names where a session runs: the
# agent CLI, the provider when it is not the CLI's own, and the model. It shows
# in the header, on the ── session ── body line and in the cost note.

AGY_MODEL = "gemini-4-neon-high"


def agy_log(
    path: Path,
    *extra: str,
    model: str = "",
    bead_command: str = REVIEW,
    cwd: str = "/work/proj-alice",
    duration: float = 42.0,
    tokens: dict | None = None,
) -> Path:
    tokens = tokens or {
        "input_tokens": 10_000,
        "output_tokens": 500,
        "thinking_tokens": 200,
        "cache_read_tokens": 4_000,
    }
    lines = [
        session_line(engine="agy", model=model, started=EARLY),
        json.dumps({"event": "init", "init": {"cwd": cwd}}),
        json.dumps(
            {
                "event": "step_update",
                "step_update": {
                    "step_index": 1,
                    "state": "ACTIVE",
                    "step_type": "tool",
                    "tool_name": "run_command",
                    "tool_info": {
                        "name": "run_command",
                        "parameters": {"CommandLine": bead_command},
                    },
                },
            }
        ),
        json.dumps(
            {
                "event": "step_update",
                "step_update": {
                    "step_index": 2,
                    "state": "DONE",
                    "step_type": "agent_response",
                    "usage": tokens,
                },
            }
        ),
        *extra,
        json.dumps(
            {
                "event": "result",
                "result": {
                    "status": "SUCCESS",
                    "duration_seconds": duration,
                    "num_turns": 1,
                    "usage": tokens,
                },
            }
        ),
    ]
    path.write_text("\n".join(lines) + "\n")
    return path


# The model of a freehand log (fh_log, below).
FH_MODEL = "claude-opus-5-5"

LABELLED_LOGS = {
    "claude": (
        lambda path: session_log(
            path,
            result_line(),
            first=(session_line(engine="claude", model=MODEL, started=EARLY),),
        ),
        f"cc/{MODEL}",
    ),
    "codex": (
        lambda path: codex_log(path, codex_usage(), model=CODEX_MODEL),
        f"codex/{CODEX_MODEL}",
    ),
    "codex default": (
        lambda path: codex_log(path, codex_usage()),
        "codex/codex default",
    ),
    "agy": (
        lambda path: agy_log(path, model=AGY_MODEL),
        f"agy/{AGY_MODEL}",
    ),
    "agy default": (
        lambda path: agy_log(path),
        "agy/agy default",
    ),
    "fw": (lambda path: fw_log(path, result_line(cost=3.10)), f"cc@fw/{FW_MODEL}"),
    "freehand": (lambda path: fh_log(path, fh_result()), f"fh/{FH_MODEL}"),
}


@pytest.mark.parametrize("engine", LABELLED_LOGS)
def test_the_header_shows_the_harness_label(tmp_path, capsys, engine):
    make, label = LABELLED_LOGS[engine]
    feed_log(make(tmp_path / "20261105-101500.jsonl"))

    watch.SESSION.header()

    out = capsys.readouterr().out
    assert "session 20261105-101500.jsonl · started " in out
    assert out.count(f" · {label}\n") == 1, out
    assert " · model " not in out


@pytest.mark.parametrize("engine", LABELLED_LOGS)
def test_the_session_body_line_shows_the_harness_label(tmp_path, capsys, engine):
    make, label = LABELLED_LOGS[engine]
    log = make(tmp_path / "20261105-101500.jsonl")

    assert watch.main(["--file", str(log), "--replay"]) == 0

    lines = capsys.readouterr().out.splitlines()
    marks = [line for line in lines if watch.SESSION_MARK in line]
    assert marks, "no ── session ── line"
    assert [line.split(watch.SESSION_MARK, 1)[1].strip() for line in marks] == [
        label
    ] * len(marks)


@pytest.mark.parametrize("engine", LABELLED_LOGS)
def test_the_cost_note_shows_the_harness_label(tmp_path, capsys, engine):
    make, label = LABELLED_LOGS[engine]
    log = make(tmp_path / "20261105-101500.jsonl")

    summary = summary_of(log, capsys=capsys)

    assert summary["label"] == label
    assert summary["note"].startswith(f"Session cost: Ralph, {label}, ")


def test_a_log_without_a_session_line_is_labelled_claude_code(tmp_path, capsys):
    log = session_log(tmp_path / "20261002-114315.jsonl", result_line())

    feed_log(log)
    assert watch.SESSION.label == f"cc/{MODEL}"
    watch.SESSION.header()
    assert f" · cc/{MODEL}\n" in capsys.readouterr().out
    assert summary_of(log, capsys=capsys)["note"].startswith(
        f"Session cost: Ralph, cc/{MODEL}, "
    )


def test_a_claude_session_with_no_model_yet_is_labelled_with_a_question_mark():
    assert watch.Session().label == "cc/?"


def test_an_engine_missing_from_the_map_is_labelled_by_its_own_name():
    """A later engine still shows where it runs before it gets its entry."""
    session = watch.Session()
    session.engine, session.model = "pi", "deepseek-v4"

    assert session.label == "pi/deepseek-v4"


def test_a_narrow_header_shortens_the_session_name_and_keeps_the_label():
    session = watch.Session("20261105-101500.jsonl")
    session.engine, session.model = "fw", FW_MODEL
    wide = session.header_lines()[1]
    width = len(wide) - 8

    narrow = session.header_lines(width)[1]

    assert len(narrow) <= width
    assert narrow.endswith(f" · cc@fw/{FW_MODEL}")
    assert "20261105-101500.jsonl" not in narrow
    assert " session 2026" in narrow and "…" in narrow


def test_a_wide_header_keeps_the_whole_session_name():
    session = watch.Session("20261105-101500.jsonl")
    row = session.header_lines(200)[1]

    assert row == session.header_lines()[1]
    assert "20261105-101500.jsonl" in row


# --- a file tool says what it did to the file -------------------------------
#
# The todo-open-1 watcher showed `write file .../Todo-CLI-Spec-v0.1.md` on
# 2026-11-13 for a Read: every tool with a file_path was a write unless it was
# Edit, and only the agents repository's worktree names were shortened.

WORKTREE = "/Users/rob/github.com/todo-open-1-ralph"


def file_tool(name: str, path: str) -> dict:
    return {"type": "tool_use", "name": name, "input": {"file_path": path}}


@pytest.fixture
def in_worktree(monkeypatch):
    """The session's working directory, as its init event gives it."""
    monkeypatch.setattr(watch.SESSION, "cwd", WORKTREE)


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("src/app.py", ("-", "read code", "src/app.py")),
        ("tests/test_app.py", ("-", "read tests", "tests/test_app.py")),
        ("Todo-CLI-Spec-v0.1.md", ("-", "read file", "Todo-CLI-Spec-v0.1.md")),
    ],
)
def test_a_read_is_a_read_and_moves_no_phase(in_worktree, path, expected):
    assert watch.classify(file_tool("Read", f"{WORKTREE}/{path}")) == expected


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
def test_a_change_keeps_its_phase(in_worktree, name, verb, path, phase, kind):
    assert watch.classify(file_tool(name, f"{WORKTREE}/{path}")) == (
        phase,
        f"{verb} {kind}",
        path,
    )


def test_an_unknown_file_tool_shows_its_own_name(in_worktree):
    block = file_tool("LSP", f"{WORKTREE}/src/app.py")
    assert watch.classify(block) == ("-", "lsp code", "src/app.py")


def test_a_path_outside_the_worktree_stays_absolute(in_worktree):
    block = file_tool("Read", "/Users/rob/.claude/CLAUDE.md")
    assert watch.classify(block) == ("-", "read file", "/Users/rob/.claude/CLAUDE.md")


def test_a_sibling_directory_with_the_same_prefix_stays_absolute(in_worktree):
    path = f"{WORKTREE}-old/src/app.py"
    assert watch.classify(file_tool("Read", path)) == ("-", "read file", path)


def test_the_working_directory_comes_from_the_init_event():
    watch.track(json.loads(init_line(cwd=WORKTREE)), "system")
    block = file_tool("Edit", f"{WORKTREE}/src/app.py")
    assert watch.classify(block) == ("1", "edit code", "src/app.py")


# --- Antigravity (agy) stream-json events ------------------------------------


def test_agy_session_tracks_bead_tools_usage_and_cost_note(tmp_path, capsys):
    log = agy_log(
        tmp_path / "20261127-003000.jsonl",
        json.dumps(
            {
                "event": "step_update",
                "step_update": {
                    "step_index": 3,
                    "state": "ACTIVE",
                    "step_type": "tool",
                    "tool_name": "edit_file",
                    "tool_info": {
                        "name": "edit_file",
                        "parameters": {"Path": "/work/proj-alice/src/app.py"},
                    },
                },
            }
        ),
        json.dumps(
            {
                "event": "step_update",
                "step_update": {
                    "step_index": 4,
                    "state": "DONE",
                    "step_type": "tool",
                    "tool_name": "run_command",
                    "tool_info": {
                        "name": "run_command",
                        "parameters": {"CommandLine": "uv run pytest -q"},
                        "output": "Command exited with code 1.\n",
                    },
                },
            }
        ),
        model=AGY_MODEL,
        duration=125.0,
    )

    assert watch.main(["--file", str(log), "--replay", "--agent", "Alice"]) == 0
    out = capsys.readouterr().out
    assert "PHASE 1   edit code        src/app.py" in out
    assert "FAILED           exit 1  uv run pytest -q" in out

    summary = summary_of(log, capsys=capsys)
    assert summary["bead"] == "agents-ype"
    assert summary["engine"] == "agy"
    assert summary["turns"] == 1
    assert summary["output"] == 500
    assert summary["thinking"] == 200
    assert summary["context"] == 14_000
    assert summary["cached"] == 4_000
    assert summary["elapsed"] == "2m05s"
    assert summary["closed"] is True
    assert summary["note"] == (
        f"Session cost: Ralph, agy/{AGY_MODEL}, no cost reported (Antigravity),"
        " model not in prices.json,"
        " 2m05s wall, 1 turns, 0.5k out, 0.2k think, 14k ctx (4k cached)"
    )


# --- the agy cost estimate (lpe-43r) ------------------------------------------
# Antigravity reports tokens and no dollar figure, so watch.py prices an agy
# session itself from the result event's usage and the google entries in
# loop/prices.json. agy reports uncached input in input_tokens and the cache
# reads apart in cache_read_tokens (a real agy log: input_tokens=2459,
# cache_read_tokens=19616, total_tokens=2629), so the estimate bills
# input_tokens at the input rate and the cache reads at cached_input.
# Thinking tokens bill at the output rate.

HYDROGEN = "gemini-4-hydrogen-medium"
# 600k uncached input, 400k cached, 100k output, 100k thinking, at the real
# gemini-4-hydrogen prices: 600k x $1.50 + 400k x $0.075 + 200k x $7.50 = $2.43.
HYDROGEN_TOKENS = {
    "input_tokens": 600_000,
    "output_tokens": 100_000,
    "thinking_tokens": 100_000,
    "cache_read_tokens": 400_000,
}


def test_prices_json_has_the_gemini_4_hydrogen_entry():
    prices = json.loads((ROOT / "prices.json").read_text())

    assert prices["gemini-4-hydrogen"] == {
        "provider": "google",
        "input": 1.50,
        "cached_input": 0.075,
        "output": 7.50,
        "checked": "2026-11-29",
    }


def test_an_agy_session_is_estimated_at_google_prices(tmp_path, capsys):
    log = agy_log(
        tmp_path / "20261129-160000.jsonl",
        model=HYDROGEN,
        tokens=HYDROGEN_TOKENS,
        duration=125.0,
    )

    summary = summary_of(log, capsys=capsys)

    assert summary["cost"] == pytest.approx(2.43)
    assert summary["note"] == (
        f"Session cost: Ralph, agy/{HYDROGEN}, $2.43 est."
        " (Google prices of 2026-11-29), 2m05s wall, 1 turns,"
        " 100.0k out, 100.0k think, 1000k ctx (400k cached)"
    )


def test_the_agy_footer_and_watcher_total_show_the_estimate(tmp_path):
    log = agy_log(
        tmp_path / "20261129-160000.jsonl", model=HYDROGEN, tokens=HYDROGEN_TOKENS
    )

    feed_log(log)

    totals = watch.SESSION.totals()
    assert "session $2.43 est." in totals
    assert "watcher $2.43 est. over 1 sessions" in totals
    assert "Antigravity" not in totals, "a priced agy session was counted apart"


@pytest.mark.parametrize("effort", ["", "-low", "-medium", "-high", "-xhigh"])
def test_every_agy_effort_suffix_finds_the_gemini_4_hydrogen_entry(tmp_path, effort):
    feed_log(
        agy_log(
            tmp_path / "20261129-160000.jsonl",
            model=f"gemini-4-hydrogen{effort}",
            tokens=HYDROGEN_TOKENS,
        )
    )

    assert watch.SESSION.cost == pytest.approx(2.43)


def test_an_agy_session_on_an_unpriced_model_keeps_the_antigravity_wording(
    tmp_path, capsys
):
    log = agy_log(tmp_path / "20261129-160000.jsonl", model=AGY_MODEL)

    summary = summary_of(log, capsys=capsys)

    assert summary["cost"] is None
    assert "no cost reported (Antigravity)" in summary["note"]
    feed_log(log)
    totals = watch.SESSION.totals()
    assert "no cost (Antigravity)" in totals
    assert "1 Antigravity sessions (no cost)" in totals


def test_agy_bills_and_counts_cached_tokens_once(tmp_path, capsys):
    """agy's input_tokens holds no cache reads: input_tokens bills at input,
    cache_read_tokens at cached_input, and the context figure is their sum."""
    tokens = {"input_tokens": 1_000_000, "cache_read_tokens": 1_000_000}
    log = agy_log(tmp_path / "20261129-160000.jsonl", model=HYDROGEN, tokens=tokens)

    summary = summary_of(log, capsys=capsys)

    # 1M uncached x $1.50 + 1M cached x $0.075, each token billed once.
    assert summary["cost"] == pytest.approx(1.575)
    assert summary["context"] == 2_000_000
    assert summary["cached"] == 1_000_000


# --- the freehand engine (lpe-v10.2) ------------------------------------------
# A freehand log is run.sh's session line, then the stdout of `freehand -p
# --json`: one JSON object per line, each with a "type" and no clock. The
# result event comes last, and its usage holds the session's totals and
# Freehand's own cost_usd, which is 0 when Freehand does not know the price.

FH_SAYS = ["The gate ", "passes on ", "the branch."]


def fh(kind: str, **fields) -> str:
    return json.dumps({"type": kind, **fields})


def fh_result(cost=1.234, output=3_400, status="ok", **extra) -> str:
    usage = {
        "model_calls": 7,
        "tool_calls": 12,
        "input_tokens": 120_000,
        "cached_tokens": 80_000,
        "cache_write_tokens": 5_000,
        "output_tokens": output,
        "cost_usd": cost,
        **extra,
    }
    return fh("result", status=status, summary="done", session="s1", usage=usage)


def fh_log(path: Path, *tail: str) -> Path:
    """A freehand session: a claim, a tool result, three text deltas, a turn."""
    lines = [
        session_line(engine="freehand", model=FH_MODEL),
        fh("session", schema=1, id="s1", path="/tmp/s1", version="0.4", resumed=False),
        fh("model_call", turn=1),
        fh("tool_start", name="bash", args={"command": CLAIM, "timeout_s": 120}),
        fh("tool_end", name="bash", result="ok"),
        *(fh("text", delta=delta) for delta in FH_SAYS),
        fh("model_call", turn=2),
        *tail,
    ]
    path.write_text("\n".join(lines) + "\n")
    return path


def test_a_freehand_log_shows_its_tool_line_and_its_joined_text(tmp_path, capsys):
    log = fh_log(tmp_path / "20261208-100000.jsonl", fh_result())

    assert watch.main(["--file", str(log), "--replay"]) == 0
    out = capsys.readouterr().out
    assert "PHASE 1   claim + branch   bd update agents-ype --claim" in out
    lines = out.splitlines()
    says = [
        i for i, line in enumerate(lines) if "The gate passes on the branch." in line
    ]
    assert len(says) == 1, "the text deltas were not joined into one line"
    assert "says" in lines[says[0]]
    assert f"fh/{FH_MODEL}" in out


def test_freehand_text_is_printed_before_the_next_model_call(tmp_path, capsys):
    log = fh_log(tmp_path / "20261208-100000.jsonl")
    watch.SESSION.name = log.name
    events = log.read_text().splitlines()

    for line in events[:-1]:
        watch.feed(line)
    watch.flush_pending()
    assert "The gate passes" not in capsys.readouterr().out

    watch.feed(events[-1])
    watch.flush_pending()
    assert "The gate passes on the branch." in capsys.readouterr().out


def test_a_freehand_session_note_uses_its_cost_and_usage(tmp_path, capsys):
    log = fh_log(tmp_path / "20261208-100000.jsonl", fh_result())

    summary = summary_of(log, capsys=capsys)

    assert summary["bead"] == "agents-ype"
    assert summary["engine"] == "freehand"
    assert summary["cost"] == pytest.approx(1.234)
    assert summary["turns"] == 7
    assert summary["tools"] == 12
    assert summary["output"] == 3_400
    assert summary["cached"] == 80_000
    assert summary["inputs"] == 120_000
    assert summary["closed"] is True
    assert summary["note"] == (
        f"Session cost: Ralph, fh/{FH_MODEL}, $1.23 est., 7 turns, 12 tools,"
        " 3.4k out, 0.0k think, 120k in (80k cached), ? ctx"
    )


@pytest.mark.parametrize("cost", [0, None, "1.5"])
def test_a_freehand_session_without_a_known_price_says_cost_unknown(
    tmp_path, capsys, cost
):
    log = fh_log(tmp_path / "20261208-100000.jsonl", fh_result(cost=cost))

    summary = summary_of(log, capsys=capsys)

    assert summary["cost"] is None
    assert "fh/claude-opus-5-5, cost unknown (freehand), 7 turns" in summary["note"]


def test_a_freehand_session_with_no_output_and_no_cost_costs_nothing(tmp_path, capsys):
    log = fh_log(tmp_path / "20261208-100000.jsonl", fh_result(cost=0, output=0))

    assert summary_of(log, capsys=capsys)["cost"] == 0


def test_unknown_freehand_events_and_fields_are_ignored(tmp_path, capsys):
    log = fh_log(
        tmp_path / "20261208-100000.jsonl",
        fh("telemetry", payload={"x": 1}),
        fh("model_call", turn=3, extra_field=True),
        fh_result(new_counter=9),
    )

    summary = summary_of(log, capsys=capsys)

    assert summary["cost"] == pytest.approx(1.234)
    assert summary["note"].startswith(f"Session cost: Ralph, fh/{FH_MODEL}, $1.23 est.")


def test_the_footer_total_adds_only_a_known_freehand_cost(tmp_path):
    feed_log(fh_log(tmp_path / "20261208-100000.jsonl", fh_result(cost=2.5)))
    assert "session $2.50 est." in watch.SESSION.totals()

    watch.SESSION = watch.Session()
    feed_log(fh_log(tmp_path / "20261208-110000.jsonl", fh_result(cost=0)))

    totals = watch.SESSION.totals()
    assert "cost unknown (freehand)" in totals
    assert "watcher $2.50 est. over 1 sessions" in totals
    assert "1 freehand sessions (cost unknown)" in totals


def test_a_running_freehand_session_promises_its_cost(tmp_path):
    feed_log(fh_log(tmp_path / "20261208-100000.jsonl"))

    assert "session cost at end" in watch.SESSION.totals()


def test_a_failed_freehand_result_still_closes_and_records_its_cost(tmp_path):
    feed_log(fh_log(tmp_path / "20261208-100000.jsonl", fh_result(status="error")))

    assert watch.SESSION.closed is True
    assert watch.SESSION.cost == pytest.approx(1.234)


def test_a_freehand_result_reaches_neither_claude_nor_agy_closing(
    tmp_path, capsys, monkeypatch
):
    def refuse(event):
        raise AssertionError("a freehand result reached another engine's close")

    monkeypatch.setattr(watch, "close", refuse)
    monkeypatch.setattr(watch, "close_agy", refuse)
    log = fh_log(tmp_path / "20261208-100000.jsonl", fh_result())

    assert watch.main(["--file", str(log), "--replay"]) == 0
    capsys.readouterr()
    assert summary_of(log, capsys=capsys)["cost"] == pytest.approx(1.234)


def test_buffered_freehand_text_is_printed_when_the_log_ends(tmp_path, capsys):
    log = tmp_path / "20261208-100000.jsonl"
    log.write_text(
        "\n".join(
            [
                session_line(engine="freehand", model=FH_MODEL),
                fh("model_call", turn=1),
                fh("text", delta="Stopped "),
                fh("text", delta="mid-thought."),
            ]
        )
        + "\n"
    )

    assert watch.main(["--file", str(log), "--replay"]) == 0
    assert "Stopped mid-thought." in capsys.readouterr().out


def test_a_freehand_retry_and_a_commandless_tool_are_shown(tmp_path, capsys):
    log = fh_log(
        tmp_path / "20261208-100000.jsonl",
        fh("retry", reason="rate limited", status=429, wait_s=4.6, attempt=2),
        fh("tool_start", name="bash", args={}),
        fh("reasoning", delta="secret thoughts"),
    )

    assert watch.main(["--file", str(log), "--replay"]) == 0
    out = capsys.readouterr().out
    assert re.search(r"retry\s+rate limited, waiting 5s \(attempt 2\)", out)
    assert re.search(r"\bbash\s*$", out, re.MULTILINE)
    assert "secret thoughts" not in out


def test_a_replayed_freehand_log_invents_no_clock_times(tmp_path, capsys):
    log = fh_log(tmp_path / "20261208-100000.jsonl", fh_result())

    assert watch.main(["--file", str(log), "--replay"]) == 0
    out = capsys.readouterr().out
    body = [line for line in out.splitlines() if "claim + branch" in line]
    assert body and body[0].startswith(" " * 8)
