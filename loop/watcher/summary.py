"""The cost note path: one finished session log to its summary and its note.

run.sh calls `watch.py --summary` after every session and writes the note
this module words, and metrics.py reads that note back. It imports neither
rich, watch.py nor any display code, so the accounting cannot break with the
terminal view.
"""

import json
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from watcher import pricing
from watcher.classify import bead_in, bead_patterns
from watcher.core import (
    SESSION_KINDS,
    cost_wording,
    ctx_parts,
    elapsed,
    fold,
    label,
    model_label,
)
from watcher.events import Closed, CostKind, ToolCall
from watcher.reporters import REPORTERS, reporter_for

PRICES_PATH = Path(__file__).resolve().parents[1] / "prices.json"


class _Totals:
    """The session state that core.fold writes, with no display attached.

    Its clock is None: a summary reads a log long after the session, so the
    time now is never the time of an event.
    """

    def __init__(self, name: str = "") -> None:
        self.name = name
        self.bead = None
        self.engine = "claude"
        self.model = ""
        self.cwd = ""
        self.prices_of = None
        self.cost_kind = None
        self.first = None
        self.last = None
        self.turns = 0
        self.tools = 0
        self.reports_tools = False
        self.output = 0
        self.thinking = 0
        self.context = 0
        self.cached = 0
        self.inputs = None
        self.closed = False
        self.result_at = None
        self.reporter = None

    def clock(self) -> datetime | None:
        return None


def _priced_at(prices_path: Path) -> Callable[..., tuple[float, str] | None]:
    """pricing.estimate at the prices in `prices_path`, read at the first use."""
    prices: dict | None = None

    def estimate(provider: str, model: str, **counts) -> tuple[float, str] | None:
        nonlocal prices
        if prices is None:
            prices = pricing.read_prices(prices_path)
        return pricing.estimate(prices, provider, model, **counts)

    return estimate


def summarize(
    path: Path | str,
    agent: str,
    *,
    prefix: str | None = None,
    estimate: Callable[..., tuple[float, str] | None] | None = None,
    prices_path: Path | None = None,
    session: Any = None,
) -> dict:
    """What one finished session log says about its session, for run.sh.

    The agent cannot record its own cost: the figure arrives in the closing
    event, after the agent has exited. So run.sh calls this once the session
    is over and writes the note itself.

    `note` is None when the log never reached its closing event — a crash or
    a timeout. A partial figure on a bead reads as the whole session's, which
    is worse than no note. `bead` can be None while `note` is not: a resumed
    session may never claim, tag or review, and run.sh knows which bead the
    agent held when the session started.

    `session` is the object the log folds into, watch.py's own Session for its
    wrapper. A line that cannot be read, or that a reporter chokes on, is
    skipped, as the watcher skips it.
    """
    path = Path(path)
    if estimate is None:
        estimate = _priced_at(prices_path or PRICES_PATH)
    if session is None:
        session = _Totals(path.name)
    patterns = bead_patterns(prefix)
    cost: float | None = None

    def take(events: list) -> None:
        nonlocal cost
        for event in events:
            fold(session, event)
        for event in events:
            if isinstance(event, ToolCall) and event.command and not session.bead:
                session.bead = bead_in(event.command, patterns)
            elif isinstance(event, Closed):
                if event.cost is not None:
                    cost = event.cost
                elif event.cost_kind == "unknown":
                    cost = None

    def read(event: dict) -> None:
        kind = event.get("type") or event.get("event")
        if kind in SESSION_KINDS:
            # run.sh's session line names the engine, the model and the start.
            # A log with no such line was written before run.sh had engines,
            # and reads as Claude. A field that is not a string is missing.
            engine, model, raw = (
                value if isinstance(value, str) else None
                for value in map(event.get, ("engine", "model", "started"))
            )
            session.engine = engine or "claude"
            session.model = model or ""
            session.reporter = None
            if raw:
                try:
                    session.first = session.first or datetime.fromisoformat(raw)
                except ValueError:
                    pass
            if session.engine in REPORTERS:
                reporter = reporter_for(
                    session.engine, cwd=session.cwd, model=session.model
                )
                take(reporter.feed(event))
        elif session.engine in REPORTERS:
            if session.reporter is None:
                session.reporter = reporter_for(
                    session.engine,
                    estimate=estimate,
                    cwd=session.cwd,
                    model=session.model,
                )
            take(session.reporter.feed(event))

    with open(path, encoding="utf-8", errors="replace") as fp:
        for line in fp:
            if not line.strip():
                continue
            try:
                event = json.loads(line)
                if isinstance(event, dict):
                    read(event)
            except Exception:  # noqa: BLE001,S110 - the accounting must never raise
                pass
    if session.reporter is not None:
        try:
            take(session.reporter.flush())
        except Exception:  # noqa: BLE001,S110 - the accounting must never raise
            pass

    summary = {
        "bead": session.bead,
        "agent": agent,
        "engine": session.engine,
        "model": model_label(session.engine, session.model),
        "label": label(session.engine, session.model),
        "cost": cost,
        "prices_of": session.prices_of,
        "elapsed": elapsed(session.first, session.result_at or session.last),
        "turns": session.turns,
        "tools": session.tools,
        "output": session.output,
        "thinking": session.thinking,
        "context": session.context,
        "cached": session.cached,
        "inputs": session.inputs,
        "closed": session.closed,
    }
    summary["note"] = (
        cost_note(
            summary,
            cost_kind=session.cost_kind,
            reports_tools=session.reports_tools,
        )
        if summary["closed"]
        else None
    )
    return summary


def cost_note(
    summary: dict, *, cost_kind: CostKind | None = None, reports_tools: bool = False
) -> str:
    """The bead note run.sh appends after a session: who ran, on what, for how much.

    Worded so it can never be read as a status marker: CODER.md and REVIEWER.md
    route on the last marker in a bead's notes, and this note lands after the
    agent's own. Codex on a ChatGPT plan reports tokens and no dollar figure,
    and says so rather than printing $0.00. Claude Code has no price for the
    Fireworks model of an fw session, so its figure is left out
    (watcher.core.cost_wording).
    """
    engine = summary["engine"]
    cost = cost_wording(
        engine, cost_kind, "note", summary["cost"], summary["prices_of"]
    )
    parts = [summary["agent"], summary["label"], cost]
    if summary["elapsed"] != "?":
        parts.append(f"{summary['elapsed']} wall")
    parts.append(f"{summary['turns']} turns")
    # A harness that reports a tool count of its own has it in its note.
    if reports_tools:
        parts.append(f"{summary['tools']} tools")
    parts += [
        f"{summary['output'] / 1000:.1f}k out",
        f"{summary['thinking'] / 1000:.1f}k think",
        *ctx_parts(summary["context"], summary["cached"], summary["inputs"]),
    ]
    return "Session cost: " + ", ".join(parts)
