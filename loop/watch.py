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
from pathlib import Path

from watcher import core, summary
from watcher.core import PREFIX_WARNING, Watcher, agent_name
from watcher.render import Pinned, Renderer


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

    log_dir = Path(os.environ.get("LOOP_LOG_DIR", "/tmp/loop-sessions"))
    agent = args.agent or agent_name(log_dir)
    if args.summary:
        # stdout carries the JSON that run.sh parses, so the warning goes to
        # stderr.
        if not args.prefix:
            print(PREFIX_WARNING, file=sys.stderr)
        print(json.dumps(summary.summarize(args.summary, agent, prefix=args.prefix)))
        return 0
    watcher = Watcher(agent, args.prefix, title_of=bd_title)
    pinned = Pinned(enabled=False, session_of=lambda: watcher.session)
    renderer = Renderer(pinned)
    # A replay or stdin run prints a whole log and exits, and a full-screen
    # view would wipe it on the way out. Those stay plain.
    pinned.enabled = args.tui and not args.replay and args.file != Path("-")
    if pinned.enabled and not sys.stdout.isatty():
        print(
            "watch: --tui needs a terminal; stdout is redirected, streaming plain",
            file=sys.stderr,
        )
        pinned.enabled = False
    pinned.start()
    if not args.prefix:
        pinned.add(PREFIX_WARNING)
    try:
        return run(args, log_dir, watcher, renderer)
    except KeyboardInterrupt:
        pinned.stop()
        renderer.flush_pending()
        renderer.footer(watcher.session)
        raise
    finally:
        pinned.stop()


def run(args, log_dir: Path, watcher: Watcher, renderer: Renderer) -> int:
    if args.file == Path("-"):
        core.pump(sys.stdin, lambda line: watcher.feed(line, renderer=renderer))
        watcher.flush(renderer)
        return 0
    if args.file:
        if args.replay:
            core.replay(args.file, watcher, renderer)
        else:
            core.follow(
                lambda: args.file, watcher, renderer, from_start=args.from_start
            )
        return 0
    if args.replay:
        logs = sorted(log_dir.glob("2*.jsonl"))
        if not logs:
            print(f"no session logs in {log_dir}", file=sys.stderr)
            return 1
        core.replay(logs[-1], watcher, renderer)
        return 0

    link = log_dir / "current.jsonl"
    renderer.add(f"following {link} — ctrl-c to stop")
    # Resolve each poll: run.sh repoints the symlink on every new session.
    core.follow(
        lambda: link.resolve() if link.exists() else None,
        watcher,
        renderer,
        from_start=args.from_start,
    )
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        # main has already restored the terminal and printed the footer.
        pass
    except BrokenPipeError:
        # Downstream closed (piped to head, or run.sh's session ended). Drop
        # stdout before the interpreter tries to flush it and reports again.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
