"""The fold: the shared events of any reporter, into one session's totals.

It takes the session as a parameter and knows nothing of watch.py or rich, so
it reads no harness's log format and prints nothing. The watcher's own side
of an event — the bead, the cost table, the screen — stays in watch.py.
"""

from datetime import datetime, timedelta

from watcher.events import Closed, Event, Marker, SessionStarted, ToolCall, Usage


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
        session.output = event.output
        session.thinking = event.thinking
        session.context = event.context
        session.cached = event.cached
        session.inputs = event.inputs
    elif isinstance(event, Closed):
        session.closed = True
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
