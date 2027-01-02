"""The engine adapter: every rule that differs between the agent engines.

An engine is the agent CLI that runs a session: claude, codex, fw, agy or
freehand. This module resolves the engine and the model of a role, checks the
prerequisites of an engine, builds the agent command of a session, and finds
the review method in a session's JSONL log. Every session streams JSONL, so
every command carries the flags that make its engine print it.
"""

import json
import os
import re
import shutil
import subprocess
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path

from loop import config

ENGINES: tuple[str, ...] = config.ALLOWED["coder.engine"]

EFFORTS: tuple[str, ...] = ("", "low", "medium", "high")

# The model of the claude engine when neither LOOP_MODEL nor loop.toml gives one.
CLAUDE_MODELS: dict[str, str] = {
    "coder": "claude-opus-5-5",
    "reviewer": "claude-sonnet-5-5",
}

# An example model for the error of each engine that needs one.
MODEL_EXAMPLES: dict[str, str] = {
    "fw": "deepseek-flash-latest[1m]",
    "freehand": "claude-opus-5-5",
}

# A scheduled wakeup keeps claude -p alive after its final result.
CLAUDE_DISALLOWED_TOOLS: list[str] = ["ScheduleWakeup", "CronCreate"]


class ResolveError(Exception):
    """The engine, the model or the effort is not valid. The message is the
    error line."""


class PrereqError(Exception):
    """A prerequisite of the engine is missing. lines holds the error lines."""

    def __init__(self, lines: list[str]) -> None:
        super().__init__("\n".join(lines))
        self.lines = lines


def check_engine(engine: str) -> None:
    if engine not in ENGINES:
        raise ResolveError(
            f"ERROR: LOOP_ENGINE must be {', '.join(ENGINES[:-1])} or {ENGINES[-1]} (got: {engine})"
        )


def validate_effort(effort: str) -> str:
    if effort not in EFFORTS:
        raise ResolveError(
            f"ERROR: LOOP_EFFORT must be low, medium or high (got: {effort})"
        )
    return effort


def resolve_engine_model(
    role: str, role_engine: str, role_model: str, env_engine: str, env_model: str
) -> tuple[str, str]:
    """The engine and the model of the sessions. The role's model from
    loop.toml applies only on the role's own engine, so that a model of one
    engine never reaches another. Raises ResolveError."""
    engine = env_engine or role_engine
    check_engine(engine)
    model = env_model or (role_model if engine == role_engine else "")
    if model:
        return engine, model
    if engine == "claude":
        return engine, CLAUDE_MODELS[role]
    if engine in MODEL_EXAMPLES:
        raise ResolveError(
            f"ERROR: LOOP_ENGINE={engine} needs LOOP_MODEL, for example {MODEL_EXAMPLES[engine]}"
        )
    # codex and agy: the CLI's default model.
    return engine, ""


def freehand_provider_args(model: str) -> tuple[list[str], str]:
    """Freehand does not infer the provider from the model name, so the model
    prefix picks it. Returns the provider arguments, and the variable that
    must hold the API key (empty when freehand login stored the credentials).
    Raises ResolveError on an unknown prefix."""
    if model.startswith("claude-"):
        return ["--provider", "anthropic"], ""
    if model.startswith("gpt-"):
        return ["--provider", "openai-responses"], ""
    if model.startswith("gemini-"):
        return [
            "--provider",
            "openai-chat",
            "--api-base",
            "https://generativelanguage.googleapis.com/v1beta/openai",
            "--api-key-env",
            "GEMINI_API_KEY",
        ], "GEMINI_API_KEY"
    raise ResolveError(
        f"ERROR: LOOP_ENGINE=freehand cannot choose a provider for model {model}; use a claude-*, gpt-* or gemini-* model"
    )


def check_prerequisites(
    engine: str, model: str, env: Mapping[str, str] | None = None
) -> list[str]:
    """Check that ENGINE can run MODEL, in ENV (default os.environ). Calls no
    model. Returns the freehand provider arguments, else []. Raises
    ResolveError or PrereqError."""
    check_engine(engine)
    env_map = os.environ if env is None else env
    # An explicit env without PATH finds nothing, never the real PATH.
    search_path = env_map.get("PATH", "")
    if engine == "fw":
        # fw --check makes sure that the key and the model are set up, calls
        # no model and costs no tokens. Its output is discarded when it
        # passes.
        if shutil.which("fw", path=search_path) is None:
            raise PrereqError(
                ["ERROR: LOOP_ENGINE=fw needs fw on PATH (usually ~/.local/bin/fw)"]
            )
        failed = f"ERROR: fw --model {model} --check failed:"
        try:
            check = subprocess.run(
                ["fw", "--model", model, "--check"],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                env=dict(env_map),
            )
        except OSError as error:
            raise PrereqError([failed, str(error)]) from error
        if check.returncode != 0:
            error = check.stderr.decode("utf-8", "surrogateescape").rstrip("\n")
            raise PrereqError([failed, error])
        return []
    if engine == "freehand":
        # Freehand reads the Anthropic and OpenAI credentials that freehand
        # login stored. Only Gemini needs a key in the environment.
        args, key_env = freehand_provider_args(model)
        if shutil.which("freehand", path=search_path) is None:
            raise PrereqError(
                [
                    "ERROR: LOOP_ENGINE=freehand needs freehand on PATH (install it with: uv tool install freehand-ai)"
                ]
            )
        if key_env and not env_map.get(key_env):
            raise PrereqError(
                [
                    f"ERROR: LOOP_ENGINE=freehand with model {model} needs {key_env} in the environment"
                ]
            )
        return args
    return []


def build_command(
    engine: str,
    model: str,
    effort: str,
    prompt: str,
    *,
    keep_awake: bool = False,
    freehand_args: Sequence[str] | None = None,
) -> list[str]:
    """The agent command of one session. Every engine prints JSONL. fw runs
    Claude Code and passes everything after -- to it, but it sets the model
    itself and rejects --model there."""
    check_engine(engine)
    validate_effort(effort)
    effort_args = ["--effort", effort] if effort else []
    if engine == "codex":
        cmd = ["codex", "exec", "--json", "--dangerously-bypass-approvals-and-sandbox"]
        if model:
            cmd += ["-m", model]
        if effort:
            cmd += ["-c", f"model_reasoning_effort={effort}"]
        cmd += [prompt]
    elif engine == "agy":
        cmd = ["agy", "-p", prompt, "--dangerously-skip-permissions"]
        if model:
            cmd += ["--model", model]
        cmd += [*effort_args, "--output-format", "stream-json"]
    elif engine == "freehand":
        if freehand_args is None:
            freehand_args = freehand_provider_args(model)[0]
        cmd = ["freehand", "-p", prompt, "--model", model, *freehand_args]
        cmd += [*effort_args, "--json"]
    else:
        if engine == "fw":
            cmd = ["fw", "--model", model, "--", "-p", prompt]
        else:
            cmd = ["claude", "-p", prompt, "--model", model]
        cmd += [*effort_args, "--dangerously-skip-permissions"]
        cmd += ["--disallowedTools", *CLAUDE_DISALLOWED_TOOLS]
        cmd += ["--verbose", "--output-format", "stream-json"]
    if keep_awake:
        cmd = ["caffeinate", "-i", *cmd]
    return cmd


# --- the review method ------------------------------------------------------

GIT_DIFF = re.compile(r"\bgit\s+diff\b")
CODEX_REVIEW = re.compile(r"\bcodex\s+exec\s+review\b")


def dict_at(value: object, key: str) -> dict:
    """value[key] when value is a dict and that is a dict, else {}."""
    found = value.get(key) if isinstance(value, dict) else None
    return found if isinstance(found, dict) else {}


def str_at(value: dict, key: str) -> str | None:
    found = value.get(key)
    return found if isinstance(found, str) else None


def events(lines: Iterator[str]) -> Iterator[dict]:
    """The JSON objects among LINES. Blank lines, invalid JSON and other
    values are skipped."""
    for line in lines:
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict):
            yield event


def is_code_review_skill(skill: str) -> bool:
    name = skill.lstrip("/").lower()
    return name == "code-review" or name.endswith(":code-review")


def claude_review(stream: Iterator[dict]) -> tuple[bool, str]:
    for event in stream:
        if event.get("type") != "assistant":
            continue
        content = dict_at(event, "message").get("content")
        if not isinstance(content, list):
            continue
        for item in content:
            if not isinstance(item, dict):
                continue
            if item.get("type") != "tool_use" or item.get("name") != "Skill":
                continue
            skill = str_at(dict_at(item, "input"), "skill")
            if skill is not None and is_code_review_skill(skill):
                return True, "code-review"
    return False, "no code-review Skill call found in session log"


def codex_review(stream: Iterator[dict]) -> tuple[bool, str]:
    for event in stream:
        if event.get("type") not in ("item.started", "item.completed"):
            continue
        item = dict_at(event, "item")
        if item.get("type") != "command_execution":
            continue
        command = str_at(item, "command")
        if command is not None and CODEX_REVIEW.search(command):
            return True, "codex-review"
    return False, "no codex exec review command found in session log"


def agy_review(stream: Iterator[dict]) -> tuple[bool, str]:
    """Precedence over the whole file: a subagent, then the code-review
    skill's SKILL.md, then a git diff together with a file read."""
    subagent = skill = diff = read = False
    for event in stream:
        if event.get("event") != "step_update":
            continue
        step = dict_at(event, "step_update")
        if step.get("step_type") != "tool":
            continue
        tool = str_at(step, "tool_name")
        if tool is None:
            continue
        params = dict_at(dict_at(step, "tool_info"), "parameters")
        if tool == "invoke_subagent":
            subagent = True
        elif tool in ("read_file", "view_file"):
            read = True
            for key in ("Path", "AbsolutePath", "path"):
                path = str_at(params, key)
                if path is None:
                    continue
                path = path.lower()
                if path.endswith("skill.md") and "code-review" in path:
                    skill = True
        elif tool == "run_command":
            command = str_at(params, "CommandLine")
            if command is not None and GIT_DIFF.search(command):
                diff = True
    if subagent:
        return True, "agy-review (subagent)"
    if skill:
        return True, "agy-review (skill)"
    if diff and read:
        return True, "agy-review (diff+files)"
    return False, "no agy review method found in session log"


def freehand_review(stream: Iterator[dict]) -> tuple[bool, str]:
    """A git diff and another inspection, each in its own tool call."""
    saw_diff = saw_other_inspection = False
    for event in stream:
        if event.get("type") != "tool_start":
            continue
        name = event.get("name")
        if not isinstance(name, str) or not name:
            continue
        args = event.get("args")
        command = str_at(args, "command") if isinstance(args, dict) else None
        if name == "bash" and command is not None and GIT_DIFF.search(command):
            saw_diff = True
        elif name != "bash" or command is not None:
            saw_other_inspection = True
    if saw_diff and saw_other_inspection:
        return True, "freehand-review"
    return False, "no freehand review method found in session log"


REVIEW_DETECTORS = {
    "claude": claude_review,
    "fw": claude_review,
    "codex": codex_review,
    "agy": agy_review,
    "freehand": freehand_review,
}


def has_review_method(engine: str, log_path: Path | str) -> tuple[bool, str]:
    """Whether the session log at LOG_PATH shows the review method of ENGINE,
    and why. Never raises."""
    if engine not in ENGINES:
        return False, f"unknown engine: {engine}"
    try:
        with open(log_path, encoding="utf-8", errors="replace") as log:
            return REVIEW_DETECTORS[engine](events(log))
    except (OSError, ValueError):
        return False, f"cannot read session log: {log_path}"
