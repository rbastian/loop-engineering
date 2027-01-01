#!/usr/bin/env python3
# /// script
# requires-python = ">=3.13"
# dependencies = ["rich"]
# ///
"""Human-readable live view of a Ralph or an Alice session.

`run.sh` with LOOP_STREAM_LOG=1 writes the session's events to
$LOOP_LOG_DIR/<timestamp>.jsonl and repoints a `current.jsonl` symlink at it
each iteration. Two vocabularies reach this file — Claude Code's stream-json
and `codex exec --json`, since Alice may review on either engine — and run.sh
names the coder in a `loop.session` line at the top of every log. That
stream is complete but unreadable at a glance; this turns it into one labelled
line per tool call:

    03:46:20  PHASE 0   read spec        agents-bqz.3
    03:47:02  PHASE 1   write tests      tests/test_transitions.py
    03:52:15  PHASE 2   lint             ruff check --fix .

The agent being watched comes from LOOP_LOG_DIR, which run.sh gives each
loop separately so their `current.jsonl` symlinks cannot collide, so following
Alice needs nothing but her directory.

Usage:
    uv run .loop/watch.py            # follow the live session
    uv run .loop/watch.py --tui      # the same, with a pinned header and footer
    uv run .loop/watch.py --replay   # print a finished log and exit
    uv run .loop/watch.py --file X   # a specific session log
    uv run .loop/watch.py --summary X   # one finished log as JSON (run.sh)
    uv run .loop/watch.py --prefix lpe  # match only this project's bead IDs
    LOOP_LOG_DIR=/tmp/alice-sessions uv run .loop/watch.py   # Alice
"""

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from watcher import classify as _classify_mod
from watcher import core as _core
from watcher import render as _render
from watcher import summary as _summary
from watcher.classify import (  # noqa: F401  re-exported for the tests
    BASH_RULES,
    CHANGE_TOOLS,
    FILE_VERBS,
    PATH_RE,
    RANGE_RE,
    SKILL_STYLE,
    _read_detail,
    _targets,
    bead_patterns,
    classify_command,
)
from watcher.core import NO_FIGURE_ENGINES, SESSION_KINDS, Watcher
from watcher.pricing import EFFORT_SUFFIX, MODEL_SUFFIX  # noqa: F401
from watcher.render import (  # noqa: F401  re-exported for the tests
    LABEL_COLUMN,
    LINE_STYLES,
    PROVIDER_STYLE,
    REPAINT_SECONDS,
    RULE,
    SESSION_MARK,
    STATUS_SECONDS,
    Renderer,
    age_since,
)

LOG_DIR = Path(os.environ.get("LOOP_LOG_DIR", "/tmp/loop-sessions"))
POLL_SECONDS = 0.4
PREFIX_WARNING = (
    "watch: no --prefix given, so bead names can be wrong;"
    " pass --prefix with the project's bead prefix"
)


def agent_name(log_dir: Path) -> str:
    """The agent a log directory belongs to: /tmp/alice-sessions -> "Alice".

    One watcher serves both loops, and the directory is the only thing that
    already tells them apart — run.sh gives each loop its own LOOP_LOG_DIR
    precisely so their `current.jsonl` symlinks cannot collide. Anything that
    is not named for a loop is Ralph's, since his is the default.
    """
    loop = log_dir.name.removesuffix("-sessions")
    # removesuffix hands back the whole name when the suffix is absent, so this
    # catches both "not named for a loop" and a directory called just
    # `-sessions`. Either way it is Ralph's: his is run.sh's default. So is
    # /tmp/loop-sessions, run.sh's default folder.
    if loop in ("", "loop", log_dir.name):
        return "Ralph"
    return loop.capitalize()


def bd_title(bead: str) -> str | None:
    """The bead's summary from `bd show`, the title_of of a live watcher.

    It may raise, and Session.lookup_title swallows what it raises: `bd` may
    be absent, and it sits on a database another agent can be holding.
    """
    shown = subprocess.run(
        ["bd", "show", bead],
        capture_output=True,
        text=True,
        check=False,
        timeout=5,
    ).stdout.splitlines()
    if not shown:
        return None
    return shown[0].split("\u00b7", 1)[-1].split("[")[0].strip()


# Backward-compatible wrappers, removed in lpe-4fx.9.
#
# The old tests read and replace the module variables below, so they stay,
# and the wrappers run one Watcher and one Renderer whose state IS those
# variables: the subclasses read them live and write them back. Nothing
# outside this block keeps watcher state at module level.

# The loop being watched. Resolved once, by main, from --agent or LOG_DIR.
AGENT = "Ralph"
PREFIX: str | None = None
BEADS = bead_patterns(None)
# --replay reads a log that finished long ago (Watcher.replaying).
REPLAYING = False
# What each session log this watcher has followed cost, keyed by log name,
# and the logs of an engine with no figure to trust (Watcher.costs,
# Watcher.unpriced).
COSTS: dict = {}
UNPRICED_SESSIONS: dict = {}
# Per-million-token prices by model ID. It sits beside watch.py, so update.sh
# installs both. PRICES is the file once read, or None before the first use.
PRICES_PATH = Path(__file__).with_name("prices.json")
PRICES: dict | None = None


def use_prefix(prefix: str | None) -> None:
    """Build the three patterns that name a bead, for one prefix or for any."""
    global PREFIX, BEADS
    PREFIX = prefix
    BEADS = bead_patterns(prefix)


def load_prices() -> dict:
    global PRICES
    if PRICES is None:
        PRICES = _core.pricing.read_prices(PRICES_PATH)
    return PRICES


def estimate(
    provider: str, model: str, *, inputs=0, cached=0, written=0, output=0
) -> tuple[float, str] | None:
    """pricing.estimate at the prices in PRICES_PATH."""
    return _core.pricing.estimate(
        load_prices(),
        provider,
        model,
        inputs=inputs,
        cached=cached,
        written=written,
        output=output,
    )


def _ignore(self, value) -> None:
    """The setter of a Session field that the module variables hold."""


class Session(_core.Session):
    """watcher.core.Session over the module variables, with the old printing."""

    agent = property(lambda self: AGENT, _ignore)
    costs = property(lambda self: COSTS, _ignore)
    unpriced = property(lambda self: UNPRICED_SESSIONS, _ignore)
    replaying = property(lambda self: REPLAYING, _ignore)

    def __init__(self, name: str = "") -> None:
        super().__init__(name, title_of=bd_title)

    def phase_line(self) -> str:
        return _render.phase_line(self)

    def header(self) -> None:
        _RENDERER.header(self)

    def footer(self) -> None:
        _RENDERER.footer(self)


class Pinned(_render.Pinned):
    """watcher.render.Pinned drawing SESSION."""

    def __init__(self, enabled: bool) -> None:
        super().__init__(enabled, session_of=lambda: SESSION)


class _Renderer(Renderer):
    """The Renderer whose screen is PINNED and whose held line is _last."""

    def __init__(self) -> None:
        pass

    pinned = property(lambda self: PINNED)
    last = property(lambda self: _last)


class _Watcher(Watcher):
    """The Watcher whose state is the module variables."""

    def __init__(self) -> None:
        self.title_of = bd_title

    @property
    def agent(self) -> str:
        return AGENT

    @agent.setter
    def agent(self, value: str) -> None:
        global AGENT
        AGENT = value

    @property
    def replaying(self) -> bool:
        return REPLAYING

    @replaying.setter
    def replaying(self, value: bool) -> None:
        global REPLAYING
        REPLAYING = value

    @property
    def session(self) -> Session:
        return SESSION

    @session.setter
    def session(self, value: Session) -> None:
        global SESSION
        SESSION = value

    prefix = property(lambda self: PREFIX)
    beads = property(lambda self: BEADS)
    costs = property(lambda self: COSTS)
    unpriced = property(lambda self: UNPRICED_SESSIONS)

    def new_session(self, name: str = "") -> Session:
        return Session(name)

    def estimate(self, provider: str, model: str, **counts):
        return estimate(provider, model, **counts)


SESSION = Session()
PINNED = Pinned(enabled=False)
_last: list = [None, 0, ""]
_RENDERER = _Renderer()
_WATCHER = _Watcher()


def bead_in(command: str) -> str | None:
    """The bead a command names beyond doubt, for the prefix of use_prefix
    (watcher.classify.bead_in)."""
    return _classify_mod.bead_in(command, BEADS)


# The classification lives in watcher/classify.py. These wrappers keep the old
# signatures and pass the cwd of the session being watched.
def _classify_file(name: str, path: str) -> tuple[str, str, str]:
    return _classify_mod._classify_file(name, path, SESSION.cwd)


def classify(block: dict) -> tuple[str, str, str]:
    return _classify_mod.classify(block, SESSION.cwd)


def header_rows(width: int | None = None) -> list:
    """The header rows of SESSION as Rich Text (watcher.render.header_rows)."""
    return _render.header_rows(SESSION, width)


def _write(
    stamp: str | None,
    phase: str,
    label: str,
    detail: str,
    repeats: int,
    style: str | None = None,
) -> None:
    _RENDERER.write(stamp, phase, label, detail, repeats, style)


def flush_pending() -> None:
    _RENDERER.flush_pending()


def track(event: dict, kind: str) -> None:
    """Fold one event into SESSION's totals without printing it.

    Unlike `tally`, it hands run.sh's session line to no reporter.
    """
    if kind in SESSION_KINDS:
        _WATCHER._start_line(event)
    elif _WATCHER.has_reporter():
        _WATCHER._report(event)


def close(event: dict) -> None:
    """Fold a Claude or fw closing result event into SESSION and COSTS."""
    track(event, "result")


def close_agy(event: dict) -> None:
    """Fold an Antigravity closing result event into SESSION and COSTS."""
    track(event, "result")


def handle(event: dict) -> None:
    """Fold and print one parsed line (Watcher.read with the renderer)."""
    _WATCHER.read(event, show=True, renderer=_RENDERER)


def tally(event: dict) -> None:
    """`handle` with the printing left out, for the catch-up."""
    _WATCHER.read(event)


def feed(line: str, act=handle) -> None:
    """Fold one JSON line into SESSION, swallowing anything it throws.

    `act` is `handle` for the live stream and `tally` for the catch-up.
    """
    try:
        act(json.loads(line))
    except Exception:  # noqa: BLE001,S110 - observability must never raise
        pass


def cost_note(summary: dict, *, cost_kind: str | None, reports_tools: bool) -> str:
    """The Session cost: note of a summary (watcher.summary.cost_note)."""
    return _summary.cost_note(summary, cost_kind=cost_kind, reports_tools=reports_tools)


def summarize(path: Path) -> dict:
    """What one finished session log says about its session, for run.sh.

    The work is watcher.summary.summarize's. This wrapper folds the log into a
    new SESSION, with the prefix of use_prefix and the prices of PRICES_PATH,
    and records the session's figure in COSTS, as a replay of the log would.
    """
    global SESSION, REPLAYING
    REPLAYING = True
    SESSION = Session(path.name)
    summary = _summary.summarize(
        path, AGENT, prefix=PREFIX, estimate=estimate, session=SESSION
    )
    if summary["cost"] is not None:
        COSTS[SESSION.name] = summary["cost"]
    else:
        COSTS.pop(SESSION.name, None)
    if SESSION.engine in NO_FIGURE_ENGINES:
        UNPRICED_SESSIONS[SESSION.name] = SESSION.engine
    return summary


# End of the backward-compatible wrappers.


def _pair(
    watcher: Watcher | None, renderer: Renderer | None
) -> tuple[Watcher, Renderer, Watcher | None, Renderer | None]:
    """The watcher and renderer to use, and the pair to hand the readers.

    With neither given, the readers get (None, None) and go through `feed`,
    which the old tests replace.
    """
    used = (watcher or _WATCHER, renderer or _RENDERER)
    if watcher is None and renderer is None:
        return (*used, None, None)
    return (*used, *used)


def catch_up(fp, watcher: Watcher | None = None) -> str:
    """Fold a log's existing lines into the session without printing any.

    A watcher is opened long after the session started, so the init event
    carrying the model and the claim carrying the bead are already far above
    the live edge. Folding them alone gives the header its three values and
    the session its real start time, while what gets PRINTED still begins at
    the edge, which is why the reader opened it.

    Returns the unfinished trailing line for `drain` to carry: the file is
    appended to while this reads it, so seeking to the end afterwards would
    skip whatever arrived in between.

    Read a line at a time rather than through `drain`, whose single `fp.read()`
    is sized for the delta between two polls: a session log is megabytes by the
    time anyone attaches, and holding all of it at once costs this long-lived
    process several times the memory for no gain.
    """
    tail = ""
    for line in fp:
        if not line.endswith("\n"):
            tail = line  # the live edge, mid-write; `drain` finishes it
            break
        if watcher is None:
            feed(line, tally)
        else:
            watcher.feed(line, show=False)
    return tail


def drain(
    fp,
    buffer: str,
    watcher: Watcher | None = None,
    renderer: Renderer | None = None,
) -> str:
    """Process whole lines from fp, returning the unfinished tail.

    A partial trailing line is normal — the file is being appended to while we
    read it — so an undecodable tail is buffered and retried rather than
    reported as an error.
    """
    buffer += fp.read()
    while "\n" in buffer:
        line, buffer = buffer.split("\n", 1)
        if line.strip():
            _read_line(line, watcher, renderer)
    return buffer


def pump(fp, watcher: Watcher | None = None, renderer: Renderer | None = None) -> None:
    """Drain fp until EOF. Same code for a live pipe and a finished file."""
    while line := fp.readline():
        if line.strip():
            _read_line(line, watcher, renderer)


def _read_line(line: str, watcher: Watcher | None, renderer: Renderer | None) -> None:
    if watcher is None:
        feed(line)
    else:
        watcher.feed(line, renderer=renderer)


def replay(
    path: Path, watcher: Watcher | None = None, renderer: Renderer | None = None
) -> None:
    watcher, renderer, down_w, down_r = _pair(watcher, renderer)
    watcher.replaying = True
    watcher.open_log(path.name)
    with open(path, encoding="utf-8", errors="replace") as fp:
        pump(fp, down_w, down_r)
    watcher.flush(renderer)
    renderer.flush_pending()
    renderer.pinned.stop()
    renderer.footer(watcher.session)


def follow(
    path_of,
    *,
    from_start: bool = False,
    watcher: Watcher | None = None,
    renderer: Renderer | None = None,
) -> None:
    """Tail whatever path_of() returns, restarting when it moves.

    Prints from the end by default, like `tail -f`: a session log is hundreds
    of kilobytes by the time anyone thinks to watch it, and replaying all of it
    to reach the live edge buries the thing you opened this to see. The lines
    above the edge are still COUNTED, by `catch_up`, or the header would report
    the attach rather than the session. --from-start prints them too.

    Each target gets its own session, so a watcher left running through a
    `current.jsonl` rollover reports the log it is watching now.
    """
    watcher, renderer, down_w, down_r = _pair(watcher, renderer)
    while True:
        target = path_of()
        if target is None:
            # No log yet: still paint, or --tui shows a blank screen until one.
            renderer.pinned.tick()
            time.sleep(POLL_SECONDS)
            continue
        watcher.flush(renderer)
        renderer.add(f"\u2500\u2500 watching {target.name} \u2500\u2500")
        renderer.flush_pending()  # the previous log's held line, under its own clock
        watcher.open_log(target.name)
        with open(target, encoding="utf-8", errors="replace") as fp:
            buffer = "" if from_start else catch_up(fp, down_w)
            renderer.announce(watcher.session)
            renderer.warn_no_reporter(watcher.session)
            while path_of() == target:
                buffer = drain(fp, buffer, down_w, down_r)
                renderer.status_tick(watcher.session)
                renderer.pinned.tick()
                time.sleep(POLL_SECONDS)


def main(argv: list | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--agent", help="the agent being watched; default: read from the log directory"
    )
    parser.add_argument(
        "--file", type=Path, help="a specific session log, or - for stdin"
    )
    parser.add_argument(
        "--replay", action="store_true", help="print the newest finished log and exit"
    )
    parser.add_argument(
        "--tui",
        action="store_true",
        help="pin the header and footer with a Rich full-screen view",
    )
    parser.add_argument(
        "--from-start",
        action="store_true",
        help="when following, replay the log before tailing it",
    )
    parser.add_argument(
        "--prefix",
        help="the project's bead prefix, for example lpe; default: any prefix",
    )
    parser.add_argument(
        "--summary",
        type=Path,
        metavar="LOG",
        help="print one finished log's bead, cost and tokens as JSON and exit",
    )
    args = parser.parse_args(argv)

    _WATCHER.agent = args.agent or agent_name(LOG_DIR)
    use_prefix(args.prefix)
    if args.summary:
        # stdout carries the JSON that run.sh parses, so the warning goes to
        # stderr.
        if not args.prefix:
            print(PREFIX_WARNING, file=sys.stderr)
        print(json.dumps(summarize(args.summary)))
        return 0
    # A replay or stdin run prints a whole log and exits, and a full-screen
    # view would wipe it on the way out. Those stay plain.
    PINNED.enabled = args.tui and not args.replay and args.file != Path("-")
    if PINNED.enabled and not sys.stdout.isatty():
        print(
            "watch: --tui needs a terminal; stdout is redirected, streaming plain",
            file=sys.stderr,
        )
        PINNED.enabled = False
    PINNED.start()
    if not args.prefix:
        PINNED.add(PREFIX_WARNING)
    try:
        return run(args)
    finally:
        PINNED.stop()


def run(args) -> int:
    if args.file == Path("-"):
        pump(sys.stdin)
        _WATCHER.flush(_RENDERER)
        return 0
    if args.file:
        replay(args.file) if args.replay else follow(
            lambda: args.file, from_start=args.from_start
        )
        return 0
    if args.replay:
        logs = sorted(LOG_DIR.glob("2*.jsonl"))
        if not logs:
            print(f"no session logs in {LOG_DIR}", file=sys.stderr)
            return 1
        replay(logs[-1])
        return 0

    link = LOG_DIR / "current.jsonl"
    PINNED.add(f"following {link} — ctrl-c to stop")
    # Resolve each poll: run.sh repoints the symlink on every new session.
    follow(
        lambda: link.resolve() if link.exists() else None,
        from_start=args.from_start,
    )
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        PINNED.stop()
        flush_pending()
        SESSION.footer()
    except BrokenPipeError:
        # Downstream closed (piped to head, or run.sh's session ended). Drop
        # stdout before the interpreter tries to flush it and reports again.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
