"""The shared events: what every reporter turns its harness's log lines into.

The core consumes only these, so it does not know any harness's log format.
Each event carries `stamp`, the time exactly as the harness wrote it, or None
for an event that carries no clock. A reporter does not parse it.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

# How a session's cost is known: the harness reported it, the watcher
# estimated it from prices.json, the harness has none, or it is not known.
CostKind = Literal["reported", "estimated", "none", "unknown"]


@dataclass(frozen=True)
class SessionStarted:
    engine: str
    model: str
    started: datetime | None
    cwd: str
    stamp: str | None = None


@dataclass(frozen=True)
class Marker:
    """The "── session ──" line."""

    stamp: str | None = None


@dataclass(frozen=True)
class ToolCall:
    """One classified tool call, with its raw shell command when it has one,
    for bead detection."""

    phase: str
    label: str
    detail: str
    style: str | None
    command: str | None
    stamp: str | None = None


@dataclass(frozen=True)
class Text:
    text: str
    stamp: str | None = None


@dataclass(frozen=True)
class Thinking:
    text: str
    stamp: str | None = None


@dataclass(frozen=True)
class Notice:
    """Rate limits, retries, failed commands."""

    label: str
    text: str
    stamp: str | None = None


@dataclass(frozen=True)
class Usage:
    """The session's totals so far, as absolute values; every integer is >= 0.

    `tools` is None when the fold counts the ToolCall events itself. `inputs`
    is None for a harness that reports a context size instead.
    """

    turns: int
    tools: int | None
    output: int
    thinking: int
    context: int
    cached: int
    inputs: int | None
    stamp: str | None = None


@dataclass(frozen=True)
class Tick:
    """A timestamped line that produces no other event, so the clock moves."""

    stamp: str | None = None


@dataclass(frozen=True)
class Closed:
    """The session ended. `cost` is >= 0 or None.

    `duration` is how long the session ran, in finite non-negative seconds,
    for a harness that reports it in place of a clock on its events; else None.
    """

    cost: float | None
    cost_kind: CostKind
    prices_of: str | None
    stamp: str | None = None
    duration: float | None = None


Event = (
    SessionStarted
    | Marker
    | ToolCall
    | Text
    | Thinking
    | Notice
    | Usage
    | Tick
    | Closed
)
