"""The reporter for the JSON log of `freehand -p --json`.

Freehand events carry no clock of their own, so every event it returns has no
stamp. Its text arrives as deltas, which are held and returned as one Text
before the next model call, tool call or result, or at the end of the log.
The result's usage covers the whole session, and its cost_usd is Freehand's
own figure, which is 0 for a model it has no price for. Types and fields this
does not name are ignored, as Freehand's docs ask. Bad input never raises: a
field of the wrong type, a negative number, a bool where a number belongs or a
number that is not finite counts as absent.
"""

import math

from loop.watcher.classify import classify_command
from loop.watcher.events import Closed, Event, Marker, Notice, Text, ToolCall, Usage


def _count(value) -> int:
    """A token or call count, or 0 when it is not a non-negative int."""
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return 0


def _finite(value) -> float | None:
    """A finite number, or None, also for an int too big for a float."""
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if math.isfinite(number) else None


def _text(value) -> str:
    return value if isinstance(value, str) else ""


def _dict(value) -> dict:
    return value if isinstance(value, dict) else {}


class FreehandReporter:
    """Shared events from one Freehand session log."""

    has_clock = False

    def __init__(
        self, engine: str = "freehand", estimate=None, cwd: str = "", model: str = ""
    ) -> None:
        # `estimate`, `cwd` and `model` are the registry's arguments for every
        # reporter. Freehand prices its own sessions, and a shell command
        # needs no cwd to classify.
        self.engine = engine
        self.text: list[str] = []
        self.turns = 0
        self.output = 0
        self.cached = 0
        # The whole input, which Freehand reports only in its result.
        self.inputs: int | None = None

    def feed(self, event: dict) -> list[Event]:
        if not isinstance(event, dict):
            return []
        kind = event.get("type")
        if kind == "session":
            return [Marker(None)]
        if kind == "text":
            if isinstance(delta := event.get("delta"), str):
                self.text.append(delta)
            return []
        if kind == "model_call":
            self.turns += 1
            return [*self.flush(), self._usage(None)]
        if kind == "tool_start":
            return [*self.flush(), self._tool_call(event)]
        if kind == "retry":
            return [self._retry(event)]
        if kind == "result":
            return [*self.flush(), *self._result(_dict(event.get("usage")))]
        # run.sh's session lines, and reasoning, tool_end and anything new.
        return []

    def flush(self) -> list[Event]:
        """The text held since the last model call, tool call or result."""
        if not self.text:
            return []
        text = "".join(self.text)
        self.text = []
        return [Text(text, None)]

    def _usage(self, tools: int | None) -> Usage:
        return Usage(
            turns=self.turns,
            tools=tools,
            output=self.output,
            thinking=0,
            context=0,
            cached=self.cached,
            inputs=self.inputs,
            stamp=None,
        )

    def _tool_call(self, event: dict) -> ToolCall:
        raw = _text(_dict(event.get("args")).get("command"))
        command = " ".join(raw.split())
        classified = classify_command(command) if command else ("-", "bash", "")
        return ToolCall(*classified, style=None, command=raw or None, stamp=None)

    def _retry(self, event: dict) -> Notice:
        wait = _finite(event.get("wait_s"))
        shown = "?" if wait is None else round(wait)
        reason, attempt = event.get("reason"), event.get("attempt")
        return Notice("retry", f"{reason}, waiting {shown}s (attempt {attempt})", None)

    def _result(self, usage: dict) -> list[Event]:
        """The end of the session: its whole usage, and its cost."""
        self.turns = _count(usage.get("model_calls")) or self.turns
        tools = _count(usage.get("tool_calls")) or None
        self.output = _count(usage.get("output_tokens"))
        self.cached = _count(usage.get("cached_tokens"))
        self.inputs = _count(usage.get("input_tokens"))
        cost = _finite(usage.get("cost_usd"))
        # Freehand reports 0 for a model it has no price for, so a zero with
        # output is not a known cost.
        if cost is None or cost < 0 or (cost == 0 and self.output > 0):
            closed = Closed(None, "unknown", None, None)
        else:
            closed = Closed(cost, "reported", None, None)
        return [self._usage(tools), closed]
