"""The reporter for the JSON log of Antigravity's `agy` CLI.

agy events carry no clock of their own, so every event it returns has no
stamp; the result's duration_seconds gives the session its length instead.
agy reports tokens and no dollar figure, so the session is priced from
prices.json at Google's prices. Bad input never raises: a field of the wrong
type, a negative number, a bool where a number belongs or a number that is not
finite counts as absent, and a nested shape of the wrong type is skipped.
"""

import math

from loop.watcher.classify import AGY_EXIT_RE, classify_agy_tool
from loop.watcher.events import (
    Closed,
    Event,
    Marker,
    Notice,
    SessionStarted,
    ToolCall,
    Usage,
)

# The lines run.sh writes before the engine's own.
SESSION_KINDS = ("loop.session", "ralph.session")
# The provider of agy's entries in prices.json.
PROVIDER = "google"


def _count(value) -> int:
    """A token or turn count, or 0 when it is not a non-negative int."""
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return 0


def _number(value) -> float | None:
    """A finite non-negative number, or None, also for an int too big for a float."""
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if math.isfinite(number) and number >= 0 else None


def _text(value) -> str:
    return value if isinstance(value, str) else ""


def _dict(value) -> dict:
    return value if isinstance(value, dict) else {}


class AgyReporter:
    """Shared events from one agy session log."""

    has_clock = False

    def __init__(
        self, engine: str = "agy", estimate=None, cwd: str = "", model: str = ""
    ) -> None:
        self.engine = engine
        # Watcher.estimate's signature: (provider, model, *, inputs, cached,
        # written, output) -> (dollars, price date) or None.
        self.estimate = estimate
        self.cwd = cwd
        # agy's own JSON names no model, so the session line's prices it.
        self.model = model
        self.turns = 0
        self.output = 0
        self.thinking = 0
        self.context = 0
        self.cached = 0

    def feed(self, event: dict) -> list[Event]:
        if not isinstance(event, dict):
            return []
        if event.get("type") in SESSION_KINDS:
            if model := _text(event.get("model")):
                self.model = model
            return []
        kind = event.get("event")
        if kind == "init":
            self.cwd = _text(_dict(event.get("init")).get("cwd"))
            return [SessionStarted(self.engine, "", None, self.cwd, None), Marker(None)]
        if kind == "step_update":
            return self._step(_dict(event.get("step_update")))
        if kind == "result":
            return self._result(_dict(event.get("result")))
        return []

    def flush(self) -> list[Event]:
        return []

    def _usage(self) -> Usage:
        return Usage(
            turns=self.turns,
            tools=None,
            output=self.output,
            thinking=self.thinking,
            context=self.context,
            cached=self.cached,
            inputs=None,
            stamp=None,
        )

    def _step(self, step: dict) -> list[Event]:
        shape = step.get("step_type")
        state = step.get("state")
        if shape == "tool" and state in ("ACTIVE", "DONE"):
            info = _dict(step.get("tool_info"))
            # classify_agy_tool reads its parameters as strings, so pass only
            # those that are.
            params = {
                key: value
                for key, value in _dict(info.get("parameters")).items()
                if isinstance(value, str)
            }
            name = _text(step.get("tool_name")) or _text(info.get("name")) or "?"
            if state == "ACTIVE":
                return [self._tool_call(name, params)]
            if name == "run_command":
                return self._failure(_text(info.get("output")), params)
            return []
        if shape == "agent_response" and state == "DONE":
            # The response text is not printed: an agy log shows no says lines.
            self.turns += 1
            usage = _dict(step.get("usage"))
            self.output += _count(usage.get("output_tokens"))
            self.thinking += _count(usage.get("thinking_tokens"))
            self.cached = _count(usage.get("cache_read_tokens"))
            # Context is a level: input_tokens holds no cache reads.
            self.context = max(
                self.context, _count(usage.get("input_tokens")) + self.cached
            )
            return [self._usage()]
        return []

    def _tool_call(self, name: str, params: dict) -> ToolCall:
        command = params.get("CommandLine") if name == "run_command" else None
        return ToolCall(
            *classify_agy_tool(name, params, self.cwd),
            style=None,
            command=command or None,
            stamp=None,
        )

    def _failure(self, output: str, params: dict) -> list[Event]:
        match = AGY_EXIT_RE.search(output)
        if not match or (code := int(match.group(1))) == 0:
            return []
        command = " ".join(params.get("CommandLine", "").split())
        return [Notice("FAILED", f"exit {code}  {command[:80]}", None)]

    def _result(self, res: dict) -> list[Event]:
        """The end of the session: the whole session's usage, and its cost."""
        usage = _dict(res.get("usage"))
        inputs = _count(usage.get("input_tokens"))
        output = _count(usage.get("output_tokens"))
        thinking = _count(usage.get("thinking_tokens"))
        cached = _count(usage.get("cache_read_tokens"))
        self.output = output or self.output
        self.thinking = thinking or self.thinking
        self.cached = cached or self.cached
        if not self.turns:
            self.turns = _count(res.get("num_turns"))
        duration = _number(res.get("duration_seconds"))
        return [self._usage(), self._price(inputs, cached, output + thinking, duration)]

    def _price(
        self, inputs: int, cached: int, output: int, duration: float | None
    ) -> Closed:
        """The session priced at Google's prices, or unknown.

        agy's input_tokens holds no cache reads, so each bills once at its own
        rate, and the caller counts thinking as output.
        """
        unknown = Closed(None, "unknown", None, duration=duration)
        if self.estimate is None or not self.model:
            return unknown
        try:
            priced = self.estimate(
                PROVIDER,
                self.model,
                inputs=inputs,
                cached=cached,
                written=0,
                output=output,
            )
        except OverflowError:
            # A token count too big for a float has no price.
            return unknown
        if priced is None:
            return unknown
        dollars, checked = priced
        cost = _number(dollars)
        if cost is None:
            return unknown
        return Closed(cost, "estimated", checked, duration=duration)
