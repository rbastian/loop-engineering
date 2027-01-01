"""The fold, the Session and the Watcher: one watcher's state, with no display.

`fold` takes the session as a parameter and knows nothing of watch.py or
rich, so it reads no harness's log format and prints nothing. `Session` holds
the totals of one log and `Watcher` the state of one watcher process: the
session it follows, the cost table that outlives each log, the bead prefix.
Neither keeps anything at module level, so two watchers in one process do not
mix. The screen is watcher/render.py's, and the bd lookup of a bead's title is
the caller's `title_of`. The end of the file holds the two names of watch.py's
command line that the tests share, and reads a log a line at a time for it:
`catch_up`, `drain` and `pump` hand each line to a callback, and `replay` and
`follow` feed those lines to a Watcher and a duck-typed renderer.
"""

import json
import time
from collections import Counter
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Literal, NamedTuple

from watcher import pricing
from watcher.classify import BeadPatterns, bead_in, bead_patterns
from watcher.events import (
    Closed,
    CostKind,
    Event,
    Marker,
    SessionStarted,
    ToolCall,
    Usage,
)
from watcher.reporters import REPORTERS, has_clock, reporter_for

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


def watcher_total(costs: dict, unpriced: dict) -> str:
    """What a watcher has spent since it started, for the totals line.

    The account signs in through claude.ai rather than with an API key, so
    total_cost_usd is Claude Code's API-equivalent estimate and not a bill.
    Everything built on it is labelled `est.` for that reason. The sessions of
    an engine with no figure to trust and no estimate are counted beside the
    figure, not inside it.
    """
    total = f"watcher ${sum(costs.values()):.2f} est. over {len(costs)} sessions"
    counts = Counter(engine for name, engine in unpriced.items() if name not in costs)
    for engine in NO_FIGURE_ENGINES:
        if counts[engine]:
            total += f" \u00b7 {counts[engine]} {cost_wording(engine, None, 'total')}"
    return total


class Session:
    """Running totals for ONE session log.

    Everything here comes off the stream itself rather than from bd or the
    clock, so --replay reports the same numbers the live view did.

    One log, one instance: the watcher builds a new one for each log it opens,
    because run.sh repoints `current.jsonl` at a new log every iteration and
    the first bead in a log wins. A single instance carried across that
    hand-over pinned the header to the first bead the watcher ever saw.

    The watcher's own state comes in from the Watcher that builds it: the
    agent (a log directory belongs to one loop for the watcher's life), the
    cost table and the unpriced sessions (which span logs), whether this is a
    replay, and `title_of`, which names a bead. `totals` appends the watcher's
    running cost, which spans logs, so it is read from there and not stored.
    """

    def __init__(
        self,
        name: str = "",
        *,
        agent: str = "Ralph",
        costs: dict | None = None,
        unpriced: dict | None = None,
        replaying: bool = False,
        title_of: Callable[[str], str | None] | None = None,
    ) -> None:
        self.name = name
        self.agent = agent
        self.costs = {} if costs is None else costs
        self.unpriced = {} if unpriced is None else unpriced
        self.replaying = replaying
        self.title_of = title_of
        self.status_at = time.monotonic()
        self.bead = None
        self.title = ""
        self.looked_up = None
        self.model = ""
        # The session's working directory, the worktree root, from its init
        # event. File tool paths are shown relative to it.
        self.cwd = ""
        # The date of the prices behind an estimated cost, for an engine that
        # the watcher prices from prices.json.
        self.prices_of = None
        # How the cost of the last closing event is known, or None before one.
        self.cost_kind = None
        # Which agent CLI wrote this log, from its `loop.session` line. A log
        # without one was written before run.sh had engines, so it is Claude's.
        self.engine = "claude"
        self.first = None
        self.last = None
        self.turns = 0
        self.tools = 0
        # Whether the harness reported a tool count of its own.
        self.reports_tools = False
        self.output = 0
        self.thinking = 0
        self.context = 0
        self.cached = 0
        # The whole input, cache reads included, for an engine that reports
        # it in place of the context size. None for every other engine.
        self.inputs = None
        self.phase = ""
        self.announced = False
        # Whether any closing event was read, and the moment of the last one.
        self.closed = False
        self.result_at = None
        # The reader of this log's raw events, for an engine in REPORTERS.
        # Built at the first line it reads, and dropped by a session line.
        self.reporter = None
        # Whether the log was said to have an engine with no reporter.
        self.warned = False

    @property
    def label(self) -> str:
        """Where the session runs, <harness>[@<provider>]/<model>."""
        return label(self.engine, self.model)

    @property
    def model_label(self) -> str:
        """The model for the header (model_label)."""
        return model_label(self.engine, self.model)

    @property
    def has_clock(self) -> bool:
        """Whether the engine's events carry a clock of their own.

        An engine with no reporter reads as one that does: its log is ignored.
        """
        return has_clock(self.engine)

    @property
    def cost(self) -> float | None:
        """What this session cost, or None before its result event.

        Derived from the cost table rather than stored, so the figure on the
        session's own line and the figure inside the watcher total cannot
        drift apart.
        """
        return self.costs.get(self.name)

    @property
    def finished(self) -> datetime | None:
        """When the session ended, or None while it is still running.

        The session is over from its first closing event, whatever follows:
        Claude Code writes bookkeeping such as `command_lifecycle` after the
        final result (lpe-cpr). It ended at the last closing event read.
        `closed` is a separate flag because of the case below: --summary must
        still see a Codex replay as closed.

        Also None on a Codex replay, which knows the session ended but not
        when: it reads as a session still running.
        """
        return self.result_at

    @property
    def timeless(self) -> bool:
        """True when neither the event nor the watcher can date a line.

        Codex and Antigravity events carry no clock of their own. Live, the
        watcher's own is the right answer — the line really did arrive now. A
        replay reads the log long afterwards, so its clock is the replay's and
        not the session's, and a plausible wrong time is worse than a blank.
        """
        return not self.has_clock and self.replaying

    def clock(self) -> datetime | None:
        """Our own clock, for the events that carry none of their own."""
        return None if self.timeless else datetime.now().astimezone()

    def elapsed(self) -> str:
        """From the start to the last closing event, else to the last event
        read. Bookkeeping written after the result does not count."""
        return elapsed(self.first, self.result_at or self.last)

    def totals(self) -> str:
        """The counters line. Cost comes last on purpose: the pinned footer is
        cut to the pane's columns, and a narrow pane should lose the cost
        rather than the elapsed time and the turns."""
        cost = cost_wording(self.engine, self.cost_kind, "footer", self.cost)
        ctx = " \u00b7 ".join(ctx_parts(self.context, self.cached, self.inputs))
        return (
            f"{self.elapsed()} \u00b7 {self.turns} turns \u00b7 {self.tools} tools"
            f" \u00b7 {self.output / 1000:.1f}k out \u00b7 {self.thinking / 1000:.1f}k think"
            f" \u00b7 {ctx}"
            f" \u00b7 {cost} \u00b7 {watcher_total(self.costs, self.unpriced)}"
        )

    def finished_at(self) -> str:
        """When the session ended, in local time. Only call it once it has."""
        return f"finished {self.finished.astimezone().strftime('%H:%M')}"

    def lookup_title(self) -> None:
        """Resolve the bead's summary once per bead; the header repaints often.

        Tried once whether or not it works, and silent when it does not: the
        lookup may need `bd`, which may be absent and sits on a database
        another agent can be holding. The attach-time header calls this from
        outside feed's never-raise guard, so a failure here would otherwise
        take the watcher down before it had printed anything at all.
        """
        if not self.bead or self.looked_up == self.bead:
            return
        self.looked_up = self.bead
        if self.title_of is None:
            return
        try:
            title = self.title_of(self.bead)
        except Exception:  # noqa: BLE001 - observability must never raise
            return
        if isinstance(title, str) and title:
            self.title = title

    def header_lines(self, width: int | None = None) -> list[str]:
        """The two header rows, shared by the plain header and the --tui pane.

        The label ends the second row and stays whole: in a pane narrower
        than the row, the session name is shortened first.
        """
        title = f" {self.agent} \u00b7 {self.bead or 'no bead yet'}"
        if self.title:
            title += f" \u00b7 {self.title}"
        started = self.first.astimezone().strftime("%H:%M:%S") if self.first else "?"
        tail = f" \u00b7 started {started} \u00b7 {self.label}"
        head = f" session {self.name}"
        if width is not None and len(head) + len(tail) > width:
            # Shorten the part before the label, and keep the label whole.
            head = head[: max(width - len(tail) - 1, 0)] + "\u2026"
        return [title, head + tail]


# Per-million-token prices by model ID, for the engines whose own figure is
# wrong or missing. It sits beside watch.py, so update.sh installs both.
PRICES_PATH = Path(__file__).resolve().parents[1] / "prices.json"


class Watcher:
    """The state of one watcher process, with no display attached.

    `session` is the log it follows now, rebuilt by `open_log` at every
    rollover. `costs` maps each log it has followed to what the log cost, and
    outlives the rollover: a mapping rather than a running sum because one
    log can report its result several times — background tasks re-report a
    running total — and the last report must replace the session's figure.
    `unpriced` maps the logs of an engine with no figure to trust
    (NO_FIGURE_ENGINES) to that engine: those without a figure in `costs` are
    counted apart rather than stored there at 0, as a zero would divide the
    dollar total over sessions that never contributed to it.

    `replaying` is for a log that finished long ago: Codex events carry no
    clock of their own, so their arrival time belongs to the replay rather
    than to the session. `title_of` names a bead for the header; None looks
    nothing up.

    `feed` and `flush` take a duck-typed renderer (watcher/render.py's
    Renderer) rather than importing one, so that watcher/summary.py can
    import this module without loading any display code.
    """

    def __init__(
        self,
        agent: str = "Ralph",
        prefix: str | None = None,
        *,
        replaying: bool = False,
        title_of: Callable[[str], str | None] | None = None,
        prices_path: Path | None = None,
    ) -> None:
        self.agent = agent
        self.prefix = prefix
        self.beads: BeadPatterns = bead_patterns(prefix)
        self.costs: dict[str, float] = {}
        self.unpriced: dict[str, str] = {}
        self.replaying = replaying
        self.title_of = title_of
        self.prices_path = prices_path or PRICES_PATH
        # prices.json once read, or None before the first lookup. A file that
        # is missing or unreadable reads as {}, so it warns once and prices
        # nothing.
        self.prices: dict | None = None
        self.session = self.new_session()

    def new_session(self, name: str = "") -> Session:
        """A fresh Session for the log `name`, tied to this watcher's state."""
        return Session(
            name,
            agent=self.agent,
            costs=self.costs,
            unpriced=self.unpriced,
            replaying=self.replaying,
            title_of=self.title_of,
        )

    def open_log(self, name: str) -> None:
        """Start following the log `name`.

        What the old session's reporter still holds is folded into the old
        session first. To print it, call `flush` with a renderer before this.
        """
        self.flush()
        self.session = self.new_session(name)

    def estimate(
        self, provider: str, model: str, *, inputs=0, cached=0, written=0, output=0
    ) -> tuple[float, str] | None:
        """pricing.estimate at the prices in `prices_path`, read at first use."""
        if self.prices is None:
            self.prices = pricing.read_prices(self.prices_path)
        return pricing.estimate(
            self.prices,
            provider,
            model,
            inputs=inputs,
            cached=cached,
            written=written,
            output=output,
        )

    def has_reporter(self) -> bool:
        """Whether the session's engine has a reporter in watcher/reporters."""
        return self.session.engine in REPORTERS

    def watcher_cost(self) -> tuple[float, bool]:
        """The dollars of every log followed, and whether some log is left
        out of them because its engine gave no figure to trust."""
        partial = any(name not in self.costs for name in self.unpriced)
        return sum(self.costs.values()), partial

    def feed(self, line: str, show: bool = True, renderer: Any = None) -> list[Event]:
        """Fold one raw JSON line, and with `show` print it through `renderer`.

        Returns the shared events of the line. Never raises: a partial
        trailing line is normal (the file is appended to while it is read),
        and a classification bug must never propagate — when the watcher runs
        as a pipeline stage, an exception breaks the pipe and kills the
        session it is only supposed to be watching. A blank, malformed or
        non-object line, or a line of an engine with no reporter, gives [].
        """
        try:
            event = json.loads(line)
            if not isinstance(event, dict):
                return []
            return self.read(event, show=show, renderer=renderer)
        except Exception:  # noqa: BLE001 - observability must never raise
            return []

    def read(self, event: dict, show: bool = False, renderer: Any = None) -> list:
        """`feed` for a line already parsed, without the guard.

        run.sh's session line is folded here; every other line goes through
        the session's reporter, whose fold is `fold`. An engine with no
        reporter folds nothing more, and the renderer says so once per log.
        """
        kind = event.get("type") or event.get("event")
        if kind in SESSION_KINDS:
            events = self._session_line(event)
        elif self.has_reporter():
            events = self._report(event)
        else:
            events = []
        if show and renderer is not None:
            renderer.show(self.session, events)
            renderer.warn_no_reporter(self.session)
        return events

    def flush(self, renderer: Any = None) -> list[Event]:
        """At the end of a log, take what the session's reporter still holds.

        Idempotent: a reporter hands over what it holds once.
        """
        if self.session.reporter is None:
            return []
        events = self.session.reporter.flush()
        self._take(events)
        if renderer is not None:
            renderer.show(self.session, events)
        return events

    def _start_line(self, event: dict) -> None:
        """Fold run.sh's `loop.session` line, the first line of every new log.

        It carries the three things no engine's own stream carries for both of
        them: which engine wrote the log, the model run.sh passed on the
        command line (Codex's JSON names none, even when -m was given), and
        the wall-clock start (Codex's events carry no timestamps at all). A
        log with no such line was written before run.sh had engines, and reads
        as Claude. A log written before lpe-wh5 calls the line
        `ralph.session`, and reads the same.
        """
        session = self.session
        session.engine = event.get("engine") or "claude"
        session.model = event.get("model") or ""
        session.reporter = None
        if session.engine in NO_FIGURE_ENGINES:
            self.unpriced[session.name] = session.engine
        raw = event.get("started")
        if not raw:
            return
        try:
            session.first = session.first or datetime.fromisoformat(raw)
        except ValueError:
            pass

    def _session_line(self, event: dict) -> list[Event]:
        """Fold run.sh's session line, then hand it to a reporter of its engine.

        A Codex log has no init event, so its reporter makes the session line
        its marker. The reporter that reads the engine's own lines is built at
        the first of them.
        """
        self._start_line(event)
        if not self.has_reporter():
            return []
        session = self.session
        reporter = reporter_for(session.engine, cwd=session.cwd, model=session.model)
        events = reporter.feed(event)
        self._take(events)
        return events

    def _report(self, event: dict) -> list[Event]:
        """Fold one raw line through the session's reporter."""
        session = self.session
        if session.reporter is None:
            session.reporter = reporter_for(
                session.engine,
                estimate=self.estimate,
                cwd=session.cwd,
                model=session.model,
            )
        events = session.reporter.feed(event)
        # An engine whose events carry no clock moves `last` to ours, or the
        # footer's elapsed time would stick at `?`. A replay has no clock.
        if not session.has_clock and (moment := session.clock()):
            session.last = moment
        self._take(events)
        return events

    def _take(self, events: list) -> None:
        """Fold the shared events of one raw line, then the watcher's side.

        Each pass reads every event before the next starts, so a header that
        a line's first tool call prints already names the bead of a later
        block in the same line. The first bead named wins: Ralph opens with
        his claim and Alice with her `Review round <n> started` note, and
        both go on to mention other beads that must not move the header.
        """
        session = self.session
        for event in events:
            fold(session, event)
        for event in events:
            if isinstance(event, ToolCall) and event.command:
                if not session.bead:
                    session.bead = bead_in(event.command, self.beads)
            elif isinstance(event, Closed):
                if event.cost is not None:
                    self.costs[session.name] = event.cost
                elif event.cost_kind == "unknown":
                    self.costs.pop(session.name, None)


# --- the command line's names ------------------------------------------------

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


# --- reading a log a line at a time ------------------------------------------

POLL_SECONDS = 0.4


def catch_up(fp, on_line: Callable[[str], Any]) -> str:
    """Hand a log's existing whole lines to `on_line`, which folds without
    printing.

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
        on_line(line)
    return tail


def drain(fp, buffer: str, on_line: Callable[[str], Any]) -> str:
    """Hand each whole, non-blank line from fp to `on_line`, returning the
    unfinished tail.

    A partial trailing line is normal — the file is being appended to while we
    read it — so an undecodable tail is buffered and retried rather than
    reported as an error.
    """
    buffer += fp.read()
    while "\n" in buffer:
        line, buffer = buffer.split("\n", 1)
        if line.strip():
            on_line(line)
    return buffer


def pump(fp, on_line: Callable[[str], Any]) -> None:
    """Drain fp until EOF. Same code for a live pipe and a finished file."""
    while line := fp.readline():
        if line.strip():
            on_line(line)


def replay(path: Path, watcher: Watcher, renderer: Any) -> None:
    """Print a finished log through `renderer`, then its footer."""
    watcher.replaying = True
    watcher.open_log(path.name)
    with open(path, encoding="utf-8", errors="replace") as fp:
        pump(fp, lambda line: watcher.feed(line, renderer=renderer))
    watcher.flush(renderer)
    renderer.flush_pending()
    renderer.pinned.stop()
    renderer.footer(watcher.session)


def follow(
    path_of: Callable[[], Path | None],
    watcher: Watcher,
    renderer: Any,
    *,
    from_start: bool = False,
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

    def show(line: str) -> None:
        watcher.feed(line, renderer=renderer)

    def count(line: str) -> None:
        watcher.feed(line, show=False)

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
            buffer = "" if from_start else catch_up(fp, count)
            renderer.announce(watcher.session)
            renderer.warn_no_reporter(watcher.session)
            while path_of() == target:
                buffer = drain(fp, buffer, show)
                renderer.status_tick(watcher.session)
                renderer.pinned.tick()
                time.sleep(POLL_SECONDS)
