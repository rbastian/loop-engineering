"""The reporter registry: which reporter reads which engine's log."""

from typing import Protocol, runtime_checkable

from watcher.events import Event
from watcher.reporters.agy import AgyReporter
from watcher.reporters.claude import ClaudeReporter
from watcher.reporters.codex import CodexReporter


@runtime_checkable
class Reporter(Protocol):
    """Turns one harness's raw log events into shared events.

    It holds no display code and does not touch the session.
    """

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
