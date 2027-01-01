"""The reporter for the JSON log of `codex exec --json`.

Codex events carry no clock of their own, so every event it returns has no
stamp, except the marker of run.sh's session line, which carries the start.
Bad input never raises: a field of the wrong type, a negative number or a
bool where a number belongs counts as absent.
"""

import re

from loop.watcher.classify import SKILL_STYLE, classify_command
from loop.watcher.events import Closed, Event, Marker, Notice, Text, ToolCall, Usage

# The lines run.sh writes before the engine's own.
SESSION_KINDS = ("loop.session", "ralph.session")
CODEX_REVIEW_RE = re.compile(r"\bcodex exec review\b")


def _count(value) -> int:
    """A token count, or 0 when it is not a non-negative int."""
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return 0


def _text(value) -> str:
    return value if isinstance(value, str) else ""


def _dict(value) -> dict:
    return value if isinstance(value, dict) else {}


class CodexReporter:
    """Shared events from one Codex session log."""

    has_clock = False

    def __init__(
        self, engine: str = "codex", estimate=None, cwd: str = "", model: str = ""
    ) -> None:
        # `estimate`, `cwd` and `model` are the registry's arguments for every
        # reporter.
        # A ChatGPT plan reports no per-session figure, so nothing is priced,
        # and a shell command needs no cwd to classify.
        self.engine = engine
        self.turns = 0
        self.output = 0
        self.thinking = 0
        self.context = 0
        self.cached = 0

    def feed(self, event: dict) -> list[Event]:
        if not isinstance(event, dict):
            return []
        kind = event.get("type")
        if kind in SESSION_KINDS:
            # A Codex log has no init event, so its session line is the marker.
            return [Marker(_text(event.get("started")) or None)]
        if kind == "turn.started":
            self.turns += 1
            return [self._usage()]
        if kind == "turn.completed":
            return self._completed(_dict(event.get("usage")))
        item = _dict(event.get("item"))
        shape = item.get("type")
        if shape == "command_execution" and kind == "item.started":
            return [self._tool_call(_text(item.get("command")))]
        if shape == "command_execution" and kind == "item.completed":
            return self._failure(item)
        if shape == "agent_message" and kind == "item.completed":
            return [Text(_text(item.get("text")), None)]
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

    def _tool_call(self, raw: str) -> ToolCall:
        command = " ".join(raw.split())
        style = SKILL_STYLE if CODEX_REVIEW_RE.search(command) else None
        return ToolCall(
            *classify_command(command), style=style, command=raw or None, stamp=None
        )

    def _failure(self, item: dict) -> list[Event]:
        code = item.get("exit_code")
        if not isinstance(code, int) or isinstance(code, bool) or code == 0:
            return []
        command = " ".join(_text(item.get("command")).split())
        return [Notice("FAILED", f"exit {code}  {command[:80]}", None)]

    def _completed(self, usage: dict) -> list[Event]:
        """The end of the session, and its usage.

        `codex exec` runs one turn per session, but the usage is that turn's
        rather than the thread's, so output and reasoning accumulate. Input is
        a level, like the Claude context, and takes the high-water mark.
        """
        self.output += _count(usage.get("output_tokens"))
        self.thinking += _count(usage.get("reasoning_output_tokens"))
        self.context = max(self.context, _count(usage.get("input_tokens")))
        self.cached = _count(usage.get("cached_input_tokens"))
        return [self._usage(), Closed(None, "none", None, None)]
