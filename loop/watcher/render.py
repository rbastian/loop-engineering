"""The display: one session's events as labelled lines, plain or pinned (--tui).

Everything the watcher prints is here. It reads a watcher.core Session and
writes to stdout or to a rich.Live screen. Rich is imported lazily, inside
`header_rows` and `Pinned.start`, so the plain view stays stdlib and
`watch.py --summary` never loads it. It keeps no state at module level: the
screen and the held repeat line belong to a Renderer.
"""

import sys
import time
from collections import deque
from collections.abc import Callable
from datetime import datetime
from typing import Any

from watcher import events as shared
from watcher.reporters import REPORTERS

STATUS_SECONDS = 120
# How often the pinned footer repaints with nothing new to show. A finished
# session's age has to keep counting while the watcher waits, and it is shown
# in whole minutes, so half a minute is close enough to read as live.
REPAINT_SECONDS = 30
RULE = "\u2500" * 74
# The body line that opens a session, whichever engine wrote it.
SESSION_MARK = "\u2500\u2500 session \u2500\u2500"
# The --tui style of the @<provider> part of the label, so that a session
# routed to another provider stands out.
PROVIDER_STYLE = "bold magenta"
# Where the label starts in a body line: the eight-wide clock, two spaces, the
# nine-wide phase marker and one space, as `Renderer.write` lays them out.
LABEL_COLUMN = 8 + 2 + 9 + 1
# The agent's own voice reads apart from its tool calls (--tui only): what it
# says to the reader, and that it is thinking.
LINE_STYLES = {
    "says": "italic bright_cyan",
    "thinking": "italic #ffbf00",
}


def age_since(moment: datetime, now: datetime | None = None) -> str:
    """How long ago `moment` was: 7m, 1h 4m, 2d 3h.

    Whole minutes under an hour; a clock that has gone backwards reads 0m
    rather than negative.
    """
    now = now or datetime.now(moment.tzinfo)
    minutes = max(int((now - moment).total_seconds()), 0) // 60
    if minutes < 60:
        return f"{minutes}m"
    hours, minutes = divmod(minutes, 60)
    if hours < 24:
        return f"{hours}h {minutes}m"
    days, hours = divmod(hours, 24)
    return f"{days}d {hours}h"


def phase_line(session) -> str:
    """The live footer's last line: the phase, or that the session ended.

    A watcher left running showed Alice's October 2 review as `working`
    two days after it finished, because nothing in the stream marked a
    session as over. The age is what the watcher is waiting through, so
    the renderings that outlive the wait \u2014 the plain footer, --replay \u2014
    print `finished_at` alone instead.
    """
    if not session.finished:
        return session.phase or "working"
    return (
        f"{session.finished_at()} \u00b7 {age_since(session.finished)} ago"
        " \u00b7 waiting for the next session"
    )


def stamp_of(event: dict, session) -> str | None:
    """The event's own clock where it has one, else ours — or none at all.

    Assistant events carry an ISO `timestamp` and the session line a `started`;
    system events mostly carry neither, and Codex events never do. Preferring
    the event's makes --replay show when things actually happened rather than
    when they were read back. Where the event has none, `Session.timeless`
    says whether ours is worth printing in its place.
    """
    raw = event.get("timestamp") or event.get("started")
    if not raw:
        return None if session.timeless else time.strftime("%H:%M:%S")
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return time.strftime("%H:%M:%S")
    return parsed.astimezone().strftime("%H:%M:%S")


def header_rows(session, width: int | None = None) -> list:
    """The header rows as Rich Text for --tui, with the provider styled."""
    from rich.text import Text

    rows = [
        Text(row, no_wrap=True, overflow="ellipsis")
        for row in session.header_lines(width)
    ]
    label = session.label
    harness = label.split("/", 1)[0]
    if "@" in harness:
        # The label ends the row whole, so its place is counted from the end.
        base = len(rows[1].plain) - len(label)
        rows[1].stylize(PROVIDER_STYLE, base + harness.index("@"), base + len(harness))
    return rows


class Pinned:
    """Header, body and footer drawn by rich.Live over a Layout (--tui only).

    Decision (Robert, 2026-10-14): the first version confined the terminal's
    own scroll region to the body and hand-drew the header and footer around
    it. Its resize-signal handler repainted from inside a signal, re-entered a
    half-finished write and crashed both watchers (RuntimeError: reentrant
    call inside BufferedWriter). Rich owns the screen instead and handles
    resizes itself. The cost is terminal scrollback and mouse selection of the
    body; the whole session stays in the .jsonl log and --replay prints it.

    Plain mode stays stdlib and never imports rich: it is imported here, on
    the --tui path only. Inactive unless stdout is a tty: as a pipeline stage
    in run.sh, or piped to a file, escape codes would be noise.

    `session_of` returns the session to draw, read at every refresh.
    """

    HEADER_ROWS = 4
    FOOTER_ROWS = 3
    # Body lines kept in memory. The screen shows the newest that fit.
    BODY_LINES = 500

    def __init__(
        self, enabled: bool, session_of: Callable[[], Any] | None = None
    ) -> None:
        self.enabled = enabled and sys.stdout.isatty()
        self.session_of = session_of
        self.body: deque = deque(maxlen=self.BODY_LINES)
        self.live = None
        self.layout = None
        self.size = None
        self.dirty = False
        self.painted_at = time.monotonic()

    def start(self, console=None) -> None:
        if not self.enabled:
            return
        from rich.console import Console, Group
        from rich.layout import Layout
        from rich.live import Live
        from rich.rule import Rule
        from rich.text import Text

        def line(text: str, style: str | None = None) -> Text:
            styled = Text(text, no_wrap=True, overflow="ellipsis")
            if style:
                # Clock and phase stay plain, so the columns still scan alike.
                styled.stylize(style, LABEL_COLUMN)
            return styled

        def header(console, options):
            rows = header_rows(self.session_of(), options.max_width)
            yield Group(Rule(), *rows, Rule())

        def footer(console, options):
            session = self.session_of()
            yield Group(
                Rule(),
                line(f" {session.totals()}"),
                line(f" {phase_line(session)}"),
            )

        def body(console, options):
            # Newest lines that fit: the Layout hands the region's height down.
            rows = options.height or console.height
            for text, style in list(self.body)[-rows:]:
                yield line(text, style)

        class Pane:
            """Rich draws this at every refresh, so the region reads the
            session as it is then rather than as it was at start."""

            def __init__(self, render) -> None:
                self.render = render

            def __rich_console__(self, console, options):
                return self.render(console, options)

        self.layout = Layout()
        self.layout.split_column(
            Layout(Pane(header), name="header", size=self.HEADER_ROWS),
            Layout(Pane(body), name="body"),
            Layout(Pane(footer), name="footer", size=self.FOOTER_ROWS),
        )
        self.live = Live(
            self.layout,
            console=console or Console(),
            screen=True,
            auto_refresh=False,
        )
        self.live.start()
        self.size = self.live.console.size

    def stop(self) -> None:
        """Restore the terminal: leave the alternate screen, show the cursor."""
        if self.live is not None:
            self.live.stop()
            self.live = None

    def add(self, text: str, style: str | None = None) -> None:
        """Append one body line, or print it where there is no screen.

        `style` is a rich style for the line from its label onwards. Plain
        mode ignores it: escape codes there would be noise.
        """
        if self.live is None:
            print(text, flush=True)
            return
        self.body.append((text, style))
        # Painted by the next tick: a catch-up or a burst of events adds many
        # lines at once, and only the last screen would ever be seen.
        self.dirty = True

    def tick(self) -> None:
        """Repaint if lines arrived, the terminal resized, or REPAINT_SECONDS passed.

        One line of the footer moves on its own: the age of a finished
        session. Nothing else does \u2014 every other value is folded from an
        event, and an event marks the screen dirty through `add`. The
        REPAINT_SECONDS case is the fallback for a watcher with nothing to
        read. A resize repaints at once, since Rich only re-measures when it
        draws.
        """
        if self.live is None:
            return
        stale = time.monotonic() - self.painted_at >= REPAINT_SECONDS
        if self.dirty or stale or self.live.console.size != self.size:
            self.draw()

    def draw(self) -> None:
        """Repaint the screen from the session's current state."""
        if self.live is None:
            return
        self.painted_at = time.monotonic()
        self.dirty = False
        self.size = self.live.console.size
        self.live.refresh()


class Renderer:
    """Prints one watcher's events: the screen, and the repeat line it holds.

    `last` is the line held back to collapse an identical repeat into a xN
    counter: its key, its count and its clock.
    """

    def __init__(self, pinned: Pinned | None = None) -> None:
        self.pinned = pinned if pinned is not None else Pinned(enabled=False)
        self.last: list = [None, 0, ""]

    def add(self, text: str, style: str | None = None) -> None:
        self.pinned.add(text, style)

    def write(
        self,
        stamp: str | None,
        phase: str,
        label: str,
        detail: str,
        repeats: int,
        style: str | None = None,
    ) -> None:
        marker = f"PHASE {phase}" if phase != "-" else "       "
        tail = f"  \u00d7{repeats}" if repeats > 1 else ""
        # A line whose event carried no clock, on a replay that cannot supply
        # one, keeps the column and leaves it blank: HH:MM:SS is eight wide.
        self.pinned.add(
            f"{stamp or '':8}  {marker:9} {label:16} {detail}{tail}",
            style,
        )

    def emit(
        self,
        stamp: str | None,
        phase: str,
        label: str,
        detail: str,
        style: str | None = None,
    ) -> None:
        """Print one line, collapsing an identical repeat into a xN counter.

        Distinct work must look distinct and repeated work must look repeated —
        otherwise a reader cannot tell a busy session from a stuck one. `style`
        overrides the label's own --tui style.
        """
        last = self.last
        key = (phase, label, detail, style or LINE_STYLES.get(label))
        if key == last[0]:
            last[1] += 1
            return
        self.flush_pending()
        last[0], last[1], last[2] = key, 1, stamp

    def flush_pending(self) -> None:
        last = self.last
        if last[0] is not None:
            phase, label, detail, style = last[0]
            self.write(last[2], phase, label, detail, last[1], style)
            last[0] = None

    def status_tick(self, session) -> None:
        """A compact totals line every STATUS_SECONDS, so a long bead still
        shows progress between tool calls."""
        if time.monotonic() - session.status_at < STATUS_SECONDS:
            return
        session.status_at = time.monotonic()
        self.flush_pending()
        self.pinned.add(
            f"       \u22ef {session.totals()} \u00b7 {phase_line(session)}"
        )

    def show(self, session, events: list) -> None:
        for event in events:
            self.show_event(session, event)

    def show_event(self, session, event: shared.Event) -> None:
        """Print one shared event with the line it has always had."""
        stamp = stamp_of({"timestamp": event.stamp}, session)
        if isinstance(event, shared.ToolCall):
            self.tool_line(
                session, stamp, event.phase, event.label, event.detail, event.style
            )
        elif isinstance(event, shared.Text):
            self.say(stamp, event.text)
        elif isinstance(event, shared.Thinking):
            self.think(stamp, event.text)
        elif isinstance(event, shared.Marker):
            self.emit(stamp, "-", SESSION_MARK, session.label)
        elif isinstance(event, shared.Notice):
            self.emit(stamp, "-", event.label, event.text)
        elif isinstance(event, shared.Closed):
            # The footer has just gained the final usage and turned over to
            # `finished`, and no body line is coming to repaint it.
            self.pinned.draw()

    def tool_line(
        self,
        session,
        stamp: str | None,
        phase: str,
        label: str,
        detail: str,
        style: str | None = None,
    ) -> None:
        """Print one classified tool call, and move the header and phase with it.

        Shared by every engine: a Claude tool_use block and a Codex
        `command_execution` item differ only in how the command is reached.
        """
        if phase != "-":
            session.phase = f"PHASE {phase} {label}"
        if self.pinned.enabled:
            # Pinned mode keeps the header on screen; the inline one would be a
            # body line, which is exactly what scrolls away.
            session.lookup_title()
        elif (
            not session.announced
            and session.first
            and (session.bead or session.tools >= 6)
        ):
            self.header(session)
        self.emit(stamp, phase, label, detail, style)

    def say(self, stamp: str | None, text: str) -> None:
        """Print the agent's own narration, often the clearest signal of all."""
        if collapsed := " ".join(text.split()):
            self.emit(stamp, "-", "says", collapsed[:96])

    def think(self, stamp: str | None, text: str) -> None:
        """Print a thinking block: its text where the log keeps it, else a mark.

        Claude Code's stream often carries the block with its text redacted, so
        the line then says only that the agent thought before its next step.
        Consecutive marks collapse into one line with a xN counter.
        """
        self.emit(stamp, "-", "thinking", " ".join(text.split())[:96] or "…")

    def warn_no_reporter(self, session) -> None:
        """Say once per log that its engine has no reporter, so the rest is
        ignored."""
        if session.engine in REPORTERS or session.warned:
            return
        session.warned = True
        self.flush_pending()
        self.pinned.add(f"no reporter for engine {session.engine}")

    def announce(self, session) -> None:
        """Paint the header as soon as the catch-up has something to put in it.

        Waiting for the next tool call to trigger it would leave the header
        reporting the attach for as long as the session stays quiet, which is
        the bug. Pinned mode repaints unconditionally: its block is still
        showing the log before this one, and holding the old bead there until
        the new session happens to speak is the same staleness by another
        route. It also needs the title resolved explicitly, where plain mode's
        one-shot header resolves it on the way through.
        """
        if self.pinned.enabled:
            session.lookup_title()
            self.pinned.draw()
        elif session.first and not session.announced:
            self.header(session)

    def header(self, session) -> None:
        """The one-shot plain-stream header (non-TUI mode)."""
        session.lookup_title()
        print(RULE)
        for row in session.header_lines():
            print(row)
        print(RULE, flush=True)
        session.announced = True

    def footer(self, session) -> None:
        if not session.turns:
            return
        print(RULE)
        print(f" {session.bead or 'no bead'} \u00b7 {session.totals()}")
        if session.finished:
            print(f" {session.finished_at()}")
        elif session.phase:
            print(f" last: {session.phase}")
        print(RULE, flush=True)
