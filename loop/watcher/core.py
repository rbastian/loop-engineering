"""The fold: the shared events of any reporter, into one session's totals.

It takes the session as a parameter and knows nothing of watch.py or rich, so
it reads no harness's log format and prints nothing. The watcher's own side
of an event — the bead, the cost table, the screen — stays in watch.py.
"""

from datetime import datetime, timedelta
from typing import Literal, NamedTuple

from watcher.events import (
    Closed,
    CostKind,
    Event,
    Marker,
    SessionStarted,
    ToolCall,
    Usage,
)
from watcher.reporters import has_clock

# The type of run.sh's first log line. Logs from before lpe-wh5 use the old one.
SESSION_KINDS = ("loop.session", "ralph.session")

# The harness of each engine, for `label`: the agent CLI that wrote the log,
# then @<provider> when the requests go to a provider that is not the CLI's
# own. cc is Claude Code and fw is Fireworks, short for the half-width watcher
# panes. A later engine adds one entry here.
HARNESS: dict[str, str] = {
    "claude": "cc",
    "codex": "codex",
    "agy": "agy",
    "fw": "cc@fw",
    "freehand": "fh",
}


def model_label(engine: str, model: str) -> str:
    """The model for the header.

    Codex and Antigravity name no model in their own JSON, so run.sh passes
    what it gave on the command line — and an empty one there is a fact
    rather than a gap: no model flag was passed, so the CLI used its
    default. A Claude log with no model yet is still a watcher that has not
    read the init event.
    """
    if model:
        return model
    if not has_clock(engine):
        return f"{engine} default"
    return "?"


def label(engine: str, model: str) -> str:
    """Where the session runs, <harness>[@<provider>]/<model>.

    For example cc/claude-opus-5-5 or cc@fw/deepseek-flash-latest[1m]. An
    engine missing from HARNESS shows its own name as the harness.
    """
    return f"{HARNESS.get(engine, engine)}/{model_label(engine, model)}"


def elapsed(first: datetime | None, end: datetime | None) -> str:
    """From `first` to `end`, or ? when either is missing.

    A naive time beside an aware one, such as a session line with no zone
    and events in UTC, has no difference to take, so it reads ? as well.
    """
    if not (first and end) or (first.tzinfo is None) != (end.tzinfo is None):
        return "?"
    seconds = max(int((end - first).total_seconds()), 0)
    return (
        f"{seconds // 3600}h{seconds % 3600 // 60:02d}m"
        if seconds >= 3600
        else f"{seconds // 60}m{seconds % 60:02d}s"
    )


def ctx_parts(context: int, cached: int, inputs: int | None) -> list[str]:
    """The input side of a footer or a cost note.

    Codex reports its cached input beside the rest; the Claude path sums
    cache reads into `context` instead, so it has no share to break out.
    Freehand reports the whole session's input and no context size, so its
    context reads `?`.
    """
    shown = (
        f"{context / 1000:.0f}k ctx" if inputs is None else f"{inputs / 1000:.0f}k in"
    )
    if cached:
        shown += f" ({cached / 1000:.0f}k cached)"
    return [shown] if inputs is None else [shown, "? ctx"]


def _moment(stamp) -> datetime | None:
    """The stamp as a datetime, or None when it is absent or does not parse."""
    if not isinstance(stamp, str) or not stamp:
        return None
    try:
        return datetime.fromisoformat(stamp)
    except ValueError:
        return None


def fold(session, event: Event) -> None:
    """Fold one shared event into `session`."""
    moment = _moment(event.stamp)
    if moment:
        session.first = session.first or moment
        # A marker is a cue to print, not an event the session wrote: one
        # that carries run.sh's start must not give a replay a finish time.
        if not isinstance(event, Marker):
            session.last = moment
    if isinstance(event, SessionStarted):
        # The engine comes from run.sh's session line, which knows it better.
        if event.model:
            session.model = event.model
        if event.cwd:
            session.cwd = event.cwd
    elif isinstance(event, ToolCall):
        session.tools += 1
    elif isinstance(event, Usage):
        session.turns = event.turns
        if event.tools is not None:
            session.tools = event.tools
            session.reports_tools = True
        session.output = event.output
        session.thinking = event.thinking
        session.context = event.context
        session.cached = event.cached
        session.inputs = event.inputs
    elif isinstance(event, Closed):
        session.closed = True
        session.cost_kind = event.cost_kind
        # A harness with no clock on its events reports how long it ran.
        if event.duration is not None and session.first is not None:
            try:
                session.last = session.first + timedelta(seconds=event.duration)
            except OverflowError:
                pass
        # A Claude result line carries no clock, so it takes the last event's.
        session.result_at = moment or session.last or session.clock()
        # An unknown cost does not clear the date of an earlier estimate.
        if event.prices_of is not None:
            session.prices_of = event.prices_of


# The engines with no dollar figure to trust, or none yet, and what each says
# in its place: on the session's footer, in its cost note, and in the watcher
# total, and whether the footer says so before the session ends. Codex on a ChatGPT plan reports no per-session figure. fw runs Claude
# Code on a Fireworks model, which Claude Code has no price for, and agy
# reports tokens only, so the watcher estimates both from prices.json.
# Freehand reports cost_usd 0 for a model it has no price for, so its sessions
# are priced or not one at a time (lpe-v10.2).
class _Wording(NamedTuple):
    footer: str
    note: str
    total: str
    before_close: bool


_NO_FIGURE = {
    "codex": _Wording(
        "no cost (ChatGPT plan)",
        "no cost reported (ChatGPT plan)",
        "Codex sessions (no cost)",
        True,
    ),
    "agy": _Wording(
        "no cost (Antigravity)",
        "no cost reported (Antigravity)",
        "Antigravity sessions (no cost)",
        True,
    ),
    "fw": _Wording(
        "cost unknown (fw)",
        "cost unknown (fw)",
        "fw sessions (cost unknown)",
        True,
    ),
    "freehand": _Wording(
        "cost unknown (freehand)",
        "cost unknown (freehand)",
        "freehand sessions (cost unknown)",
        False,
    ),
}
# The engines whose sessions the watcher total counts apart when they have no
# figure, in the order the total names them.
NO_FIGURE_ENGINES = tuple(_NO_FIGURE)
# The engines the watcher prices from prices.json, by the provider's name in
# the cost note.
_PRICED_AT = {"fw": "Fireworks", "agy": "Google"}


def cost_wording(
    engine: str,
    cost_kind: CostKind | None,
    place: Literal["footer", "note", "total"],
    cost: float | None = None,
    prices_of: str | None = None,
) -> str | None:
    """What a session says about its cost on the footer, in its cost note, or
    in the watcher total.

    `cost_kind` is None for a session that has not closed. For "total" it is
    the label of the engine's sessions with no figure, or None for an engine
    whose sessions all have one.
    """
    words = _NO_FIGURE.get(engine)
    if place == "total":
        return words.total if words else None
    if place == "footer":
        if cost is not None:
            return f"session ${cost:.2f} est."
        if words and (words.before_close or cost_kind in ("none", "unknown")):
            return words.footer
        return "session cost at end"
    if cost is not None and cost_kind == "estimated" and engine in _PRICED_AT:
        return f"${cost:.2f} est. ({_PRICED_AT[engine]} prices of {prices_of})"
    if words and (cost is None or words.before_close):
        if engine in _PRICED_AT:
            return words.note + ", model not in prices.json"
        return words.note
    if cost is None:
        return "no cost reported"
    return f"${cost:.2f} est."
