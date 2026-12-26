"""The reporter for Claude Code's stream-json log, which fw writes as well.

It reproduces what track(), handle() and close() in watch.py read from a
Claude log, as shared events. Bad input never raises: a field of the wrong
type, a negative number or a bool where a number belongs counts as absent,
and a nested shape of the wrong type is skipped.
"""

import math

from watcher.classify import SKILL_STYLE, classify
from watcher.events import (
    Closed,
    Event,
    Marker,
    Notice,
    SessionStarted,
    Text,
    Thinking,
    Tick,
    ToolCall,
    Usage,
)

# The lines run.sh writes before the engine's own, which watch.py reads itself.
SESSION_KINDS = ("loop.session", "ralph.session")
# The engines whose cost the watcher estimates from modelUsage, and the
# provider of their prices. fw's total_cost_usd is Claude Code's price for a
# model it does not know, so it is wrong.
ESTIMATE_PROVIDERS = {"fw": "fireworks"}
# The usage keys whose sum is the context of one turn.
CONTEXT_KEYS = (
    "input_tokens",
    "cache_read_input_tokens",
    "cache_creation_input_tokens",
)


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


def _percent(value) -> int:
    """A utilization fraction as a whole percent, or 0 when it is absent."""
    percent = (_number(value) or 0) * 100
    return round(percent) if math.isfinite(percent) else 0


def _text(value) -> str:
    return value if isinstance(value, str) else ""


def _dict(value) -> dict:
    return value if isinstance(value, dict) else {}


class ClaudeReporter:
    """Shared events from one Claude or fw session log."""

    has_clock = True

    def __init__(
        self, engine: str, estimate=None, cwd: str = "", model: str = ""
    ) -> None:
        self.engine = engine
        # watch.estimate's signature: (provider, model, *, inputs, cached,
        # written, output) -> (dollars, price date) or None.
        self.estimate = estimate
        self.cwd = cwd
        self.turns = 0
        # The sum of num_turns over the result events, each of which counts
        # only its own turn.
        self.result_turns = 0
        self.output = 0
        self.thinking = 0
        self.context = 0

    def feed(self, event: dict) -> list[Event]:
        if not isinstance(event, dict):
            return []
        kind = event.get("type")
        if kind in SESSION_KINDS:
            return []
        stamp = event.get("timestamp") or None
        stamp = stamp if isinstance(stamp, str) else None
        subtype = event.get("subtype")
        if kind == "system" and subtype == "init":
            events = self._init(event, stamp)
        elif kind == "system" and subtype == "thinking_tokens":
            self.thinking += _count(event.get("estimated_tokens_delta"))
            events = [self._usage(stamp)]
        elif kind == "assistant":
            events = self._assistant(event, stamp)
        elif kind == "rate_limit_event":
            events = [self._rate_limit(event, stamp)]
        elif kind == "result":
            events = self._result(event, stamp)
        else:
            events = []
        if not events and stamp:
            events = [Tick(stamp)]
        return events

    def flush(self) -> list[Event]:
        return []

    def _usage(self, stamp: str | None) -> Usage:
        return Usage(
            turns=self.result_turns or self.turns,
            tools=None,
            output=self.output,
            thinking=self.thinking,
            context=self.context,
            cached=0,
            inputs=None,
            stamp=stamp,
        )

    def _init(self, event: dict, stamp: str | None) -> list[Event]:
        self.cwd = _text(event.get("cwd"))
        model = _text(event.get("model"))
        return [
            SessionStarted(self.engine, model, None, self.cwd, stamp),
            Marker(stamp),
        ]

    def _assistant(self, event: dict, stamp: str | None) -> list[Event]:
        self.turns += 1
        message = _dict(event.get("message"))
        content = message.get("content")
        events: list[Event] = []
        for block in content if isinstance(content, list) else []:
            if not isinstance(block, dict):
                continue
            shape = block.get("type")
            if shape == "tool_use":
                events.append(self._tool_call(block, stamp))
            elif shape == "text":
                events.append(Text(_text(block.get("text")), stamp))
            elif shape == "thinking":
                events.append(Thinking(_text(block.get("thinking")), stamp))
        usage = _dict(message.get("usage"))
        self.output += _count(usage.get("output_tokens"))
        # Context is a level, not a total: the newest turn's prompt size says
        # how close the session is to compaction.
        self.context = max(
            self.context, sum(_count(usage.get(key)) for key in CONTEXT_KEYS)
        )
        events.append(self._usage(stamp))
        return events

    def _tool_call(self, block: dict, stamp: str | None) -> ToolCall:
        # classify reads these fields as strings, so pass only those that are.
        args = _dict(block.get("input"))
        clean = {
            key: args[key]
            for key in ("file_path", "skill", "command")
            if isinstance(args.get(key), str)
        }
        name = block.get("name")
        shown = {"name": name if isinstance(name, str) else "?", "input": clean}
        return ToolCall(
            *classify(shown, self.cwd),
            style=SKILL_STYLE if clean.get("skill") else None,
            command=clean.get("command") or None,
            stamp=stamp,
        )

    def _rate_limit(self, event: dict, stamp: str | None) -> Notice:
        info = _dict(event.get("rate_limit_info"))
        windows = _dict(info.get("unifiedWindows"))
        used = ", ".join(
            f"{name} {_percent(_dict(window).get('utilization'))}%"
            for name, window in windows.items()
        )
        status = info.get("status")
        status = status if isinstance(status, str) else "?"
        return Notice("rate limit", f"{status} — {used}", stamp)

    def _result(self, event: dict, stamp: str | None) -> list[Event]:
        usage = {
            model: tokens
            for model, tokens in _dict(event.get("modelUsage")).items()
            if isinstance(tokens, dict)
        }
        # The assistant events undercount output; modelUsage corrects it.
        output = sum(_count(tokens.get("outputTokens")) for tokens in usage.values())
        if output:
            self.output = output
        self.result_turns += _count(event.get("num_turns"))
        if self.engine in ESTIMATE_PROVIDERS:
            closed = self._estimated(ESTIMATE_PROVIDERS[self.engine], usage, stamp)
        else:
            cost = _number(event.get("total_cost_usd"))
            closed = Closed(cost, "reported", None, stamp)
        return [self._usage(stamp), closed]

    def _estimated(self, provider: str, usage: dict, stamp: str | None) -> Closed:
        """The session priced from its modelUsage, or unknown.

        Every model must have a price: a figure that leaves out a subagent's
        model would read as the whole session's. The prices are as old as the
        oldest price date of the models it used.
        """
        unknown = Closed(None, "unknown", None, stamp)
        if self.estimate is None or not usage:
            return unknown
        try:
            priced = [
                self.estimate(
                    provider,
                    model,
                    inputs=_count(tokens.get("inputTokens")),
                    cached=_count(tokens.get("cacheReadInputTokens")),
                    written=_count(tokens.get("cacheCreationInputTokens")),
                    output=_count(tokens.get("outputTokens")),
                )
                for model, tokens in usage.items()
            ]
        except OverflowError:
            # A token count too big for a float has no price.
            return unknown
        if None in priced:
            return unknown
        cost = _number(sum(dollars for dollars, _ in priced))
        if cost is None:
            return unknown
        return Closed(cost, "estimated", min(checked for _, checked in priced), stamp)
