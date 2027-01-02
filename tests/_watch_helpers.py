"""What the watcher tests share: session logs of each engine, and helpers.

Each watcher test file tests one part of the watcher. The logs they build
and the commands that name a bead are here, so that every file reads the
same session the same way. The
fixtures (a Watcher, its Renderer, a --tui screen, the environment of
watch.main) are in conftest.py.
"""

import ast
import io
import json
from datetime import datetime, timedelta
from pathlib import Path

from loop.watch import main
from loop.watcher import core, summary
from loop.watcher.core import Session, Watcher
from loop.watcher.render import Renderer

ROOT = Path(__file__).resolve().parents[1]


def display_imports(path: Path) -> set[str]:
    """The imports in PATH of rich or loop.watch, or of a module under them.

    `from loop import watch` counts as an import of loop.watch, so the check
    is not vacuous under the loop package.
    """
    names = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            names |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
            names |= {f"{node.module}.{alias.name}" for alias in node.names}
    banned = ("rich", "loop.watch")
    return {n for n in names if any(n == b or n.startswith(b + ".") for b in banned)}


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


def feed_log(w, path: Path) -> None:
    """Read a whole log through the catch-up, which is what an attaching
    watcher does — and the only path that reaches an already-ended session."""
    w.session.name = path.name
    with open(path, encoding="utf-8") as fp:
        core.catch_up(fp, lambda line: w.feed(line, show=False))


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


def replay_codex(w, renderer, tmp_path: Path) -> None:
    """Replay a finished Codex log into `w`, the way --replay reads one.

    Four tests ask what a replay does and only differ in what they then read
    back, so the log and the invocation live here rather than in each of them.
    """
    log = codex_log(tmp_path / "20261005-143012.jsonl", codex_usage())

    core.replay(log, w, renderer)


# --- the cost note run.sh writes ----------------------------------------------
# An agent cannot record its own cost: the figure arrives in the closing event,
# after the agent has exited. run.sh reads it back with --summary once the
# session is over and appends the note to the bead (lpe-q5k).


def summary_of(log: Path, *, agent: str = "Ralph", capsys) -> dict:
    """Run --summary through main, the way run.sh calls it, and parse its JSON."""
    assert main(["--summary", str(log), "--agent", agent]) == 0
    return json.loads(capsys.readouterr().out)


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


# --- the fw cost estimate (lpe-6v6.2) -----------------------------------------
# Claude Code has no price for a Fireworks model, so the watcher prices an fw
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


# --- a file tool says what it did to the file -------------------------------
#
# The todo-open-1 watcher showed `write file .../Todo-CLI-Spec-v0.1.md` on
# 2026-11-13 for a Read: every tool with a file_path was a write unless it was
# Edit, and only the agents repository's worktree names were shortened.

WORKTREE = "/Users/rob/github.com/todo-open-1-ralph"


def file_tool(name: str, path: str) -> dict:
    return {"type": "tool_use", "name": name, "input": {"file_path": path}}


# --- the agy cost estimate (lpe-43r) ------------------------------------------
# Antigravity reports tokens and no dollar figure, so the watcher prices an agy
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


# --- the summary and the replay of one log -------------------------------------


def summarized(log: Path, prefix: str | None = "lpe") -> Session:
    """The session that --summary folds out of `log`, with the cost it found
    recorded in the session's cost table, as a replay records it."""
    session = Session(log.name, replaying=True)
    result = summary.summarize(log, "Ralph", prefix=prefix, session=session)
    if result["cost"] is not None:
        session.costs[session.name] = result["cost"]
    return session


def replayed(log: Path, prefix: str | None = "lpe") -> Session:
    """The session that --replay folds out of `log`. It prints the log."""
    watcher = Watcher("Ralph", prefix)
    core.replay(log, watcher, Renderer())
    return watcher.session


# --- the --tui screen ---------------------------------------------------------


def tui_console(width=120, height=24):
    """An in-memory terminal of a chosen size for a --tui screen."""
    from rich.console import Console

    return Console(
        file=io.StringIO(),
        force_terminal=True,
        width=width,
        height=height,
        color_system=None,
    )


def rows(pinned) -> list[str]:
    """What the layout draws at the console's current size, one str per row."""
    from rich.console import Console

    cap = Console(
        file=io.StringIO(),
        width=pinned.live.console.width,
        height=pinned.live.console.height,
        record=True,
        color_system=None,
    )
    cap.print(pinned.layout)
    return [r.rstrip() for r in cap.export_text().split("\n")][
        : pinned.live.console.height
    ]
