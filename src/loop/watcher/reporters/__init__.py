"""The reporter registry: which reporter reads which engine's log."""

from typing import Protocol, runtime_checkable

from loop.watcher.events import Event
from loop.watcher.reporters.agy import AgyReporter
from loop.watcher.reporters.claude import ClaudeReporter
from loop.watcher.reporters.codex import CodexReporter
from loop.watcher.reporters.freehand import FreehandReporter


@runtime_checkable
class Reporter(Protocol):
    """Turns one harness's raw log events into shared events.

    It holds no display code and does not touch the session. `has_clock`
    says whether the harness's events carry a clock of their own.
    """

    has_clock: bool

    def feed(self, event: dict) -> list[Event]:
        """The shared events for one raw log event. Never raises."""
        ...

    def flush(self) -> list[Event]:
        """The events for anything still held at the end of a log."""
        ...


# Engine to reporter. fw runs Claude Code, so it writes Claude's log format.
REPORTERS: dict[str, type] = {
    "claude": ClaudeReporter,
    "fw": ClaudeReporter,
    "codex": CodexReporter,
    "agy": AgyReporter,
    "freehand": FreehandReporter,
}


def reporter_for(
    engine: str, *, estimate=None, cwd: str = "", model: str = ""
) -> Reporter | None:
    """A new reporter for `engine`, or None for an engine with no entry.

    `model` is the model run.sh named on the session line, for a harness whose
    own log names none.
    """
    reporter = REPORTERS.get(engine)
    if reporter is None:
        return None
    return reporter(engine=engine, estimate=estimate, cwd=cwd, model=model)


def has_clock(engine: str) -> bool:
    """Whether the engine's events carry a clock of their own.

    An engine with no reporter reads as one that does: its log is ignored.
    """
    reporter = REPORTERS.get(engine)
    return reporter is None or reporter.has_clock
