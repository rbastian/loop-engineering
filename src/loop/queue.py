"""Print one agent's in-progress, ready and blocked beads.

  loop queue [--watch] [--interval SECONDS] AGENT

With --watch, it polls every interval (5 seconds by default) and redraws only
when the queue changes. Run it from the project whose beads bd reads. It
parses bd's --json output itself. A bd call that fails or prints output that
is not the expected JSON shows that output in its own section, and the other
sections still print.
"""

import argparse
import json
import math
import os
import re
import subprocess
import time
from collections.abc import Callable

RunBd = Callable[[list[str]], tuple[int, str]]

ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
# What bd ready prints when the agent has no ready bead.
NO_READY = ("", "No issues found.")
NO_READY_PART = "No ready work found"


def run_bd(args: list[str]) -> tuple[int, str]:
    """Run bd with color forced and stderr merged into stdout."""
    try:
        result = subprocess.run(
            ["bd", *args],
            env={**os.environ, "CLICOLOR_FORCE": "1"},
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            check=False,
        )
    except FileNotFoundError:
        return 127, "bd not found on PATH"
    return result.returncode, result.stdout


def _strip(output: str) -> str:
    return ANSI.sub("", output).strip()


def _beads(reply: tuple[int, str]) -> list[dict] | str:
    """The bead dicts of a bd --json reply, or the text to print instead.

    Empty output and null count as no beads. Entries that are not objects are
    skipped.
    """
    code, output = reply
    if code != 0:
        return output.rstrip("\n")
    text = _strip(output)
    if not text:
        return []
    try:
        data = json.loads(text)
    except ValueError:
        return output.rstrip("\n")
    if data is None:
        return []
    if not isinstance(data, list):
        return output.rstrip("\n")
    return [item for item in data if isinstance(item, dict)]


def _text(item: dict, key: str, missing: str = "") -> str:
    value = item.get(key)
    return missing if value is None else str(value)


def _strings(item: dict, key: str) -> list[str]:
    value = item.get(key)
    if not isinstance(value, list):
        return []
    return [v for v in value if isinstance(v, str)]


def _in_progress(agent: str, run: RunBd) -> list[str]:
    beads = _beads(
        run(["list", f"--assignee={agent}", "--status=in_progress", "--json"])
    )
    if isinstance(beads, str):
        return [beads]
    lines = []
    for item in beads:
        states = "".join(
            f" [{label}]"
            for label in _strings(item, "labels")
            if label.startswith("loop:")
        )
        lines.append(f"  {_text(item, 'id', '?')}{states} {_text(item, 'title')}")
    return lines or ["(none)"]


def _ready(agent: str, run: RunBd) -> list[str]:
    code, output = run(["ready", f"--assignee={agent}"])
    plain = _strip(output)
    if code == 0 and (plain in NO_READY or NO_READY_PART in plain):
        return ["(none)"]
    return [output.rstrip("\n")]


def _waiting(agent: str, run: RunBd) -> list[str]:
    assigned = _beads(run(["list", f"--assignee={agent}", "--json"]))
    blocked = _beads(run(["blocked", "--json"]))
    errors = [reply for reply in (assigned, blocked) if isinstance(reply, str)]
    if errors:
        return errors
    ids = {item["id"] for item in assigned if isinstance(item.get("id"), str)}
    waiting = [
        item
        for item in blocked
        if isinstance(item.get("id"), str) and item["id"] in ids
    ]
    if not waiting:
        return ["(none)"]
    lines = [f"{len(waiting)} beads"]
    for item in waiting[:3]:
        blockers = ", ".join(_strings(item, "blocked_by"))
        lines.append(f"  {item['id']} (blocked by: {blockers}) {_text(item, 'title')}")
    if len(waiting) > 3:
        lines.append(f"  ... and {len(waiting) - 3} more")
    return lines


def render_queue(agent: str, *, run_bd: RunBd | None = None) -> str:
    """The three sections of AGENT's queue, without a final newline."""
    # The parameter hides the module's run_bd, the default.
    run = run_bd or globals()["run_bd"]
    return "\n".join(
        [
            "In progress",
            *_in_progress(agent, run),
            "Ready next",
            *_ready(agent, run),
            "Waiting",
            *_waiting(agent, run),
        ]
    )


def _interval(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a number: {text}") from None
    if not math.isfinite(value) or value <= 0:
        raise argparse.ArgumentTypeError(f"must be a positive number: {text}")
    return value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="loop queue", description="Print one agent's beads."
    )
    parser.add_argument(
        "--watch", action="store_true", help="redraw whenever the queue changes"
    )
    parser.add_argument(
        "--interval",
        type=_interval,
        default=5.0,
        metavar="SECONDS",
        help="seconds between polls with --watch (default: 5)",
    )
    parser.add_argument("agent", help="the bd assignee, for example Ralph")
    args = parser.parse_args(argv)

    if not args.watch:
        print(render_queue(args.agent))
        return 0
    # Render before clearing, so that polling never leaves the pane blank.
    previous = None
    try:
        while True:
            output = render_queue(args.agent)
            if output != previous:
                print("\033[2J\033[H", end="")
                print(time.strftime("updated %H:%M:%S"))
                print(output, flush=True)
                previous = output
            time.sleep(args.interval)
    except KeyboardInterrupt:
        return 130
