#!/usr/bin/env python3
# /// script
# requires-python = ">=3.13"
# dependencies = []
# ///
"""Reusable agent loop. run.sh beside this file starts it through uv.

Usage: run.sh [AGENT_NAME] [PROMPT_FILE]
  AGENT_NAME  — bd assignee filter (default: Ralph)
  PROMPT_FILE — prompt file path, relative to cwd (default: CODER.md)

Optional switches (default OFF — set to any non-empty value to enable):
  LOOP_STREAM_LOG=1    Stream tool calls + assistant turns as JSONL.
                       Tees claude output to $LOOP_LOG_DIR/<timestamp>.jsonl
                       (default $LOOP_LOG_DIR=/tmp/loop-sessions) and maintains
                       a "current.jsonl" symlink for tail -f. After each
                       session, also appends a "Session cost:" note to the
                       bead (uv runs watch.py --summary).
  LOOP_SHOW_BEAD=1     For each in-progress bead, also run `bd show <id>` so
                       notes/checkpoint/gate-output are visible between sessions.
  LOOP_KEEP_AWAKE=1    Run each session under `caffeinate -i`, so the Mac does
                       not idle-sleep during a session. Without caffeinate on
                       PATH, the loop warns once and runs without it.
  LOOP_SESSION_TIMEOUT Max wall-clock time per session (default: 2h): a whole
                       number with an optional suffix s, m, h or d. 0 means no
                       limit. Time while the Mac sleeps counts too.
  LOOP_ENGINE          Which agent CLI runs each session: claude (default),
                       codex, fw (Claude Code on a Fireworks model, through
                       the fw launcher), agy (Antigravity CLI), or freehand
                       (Freehand CLI). Any other value stops the loop at
                       startup.
  LOOP_MODEL           Model for each session. Defaults to claude-opus-5-5 on
                       the claude engine; on codex and agy it has no default,
                       and an unset one means the CLI's default model.
                       fw needs it, for example deepseek-flash-latest[1m].
                       freehand needs it, and its prefix picks the provider:
                       claude-*, gpt-* or gemini-* (gemini-* also needs
                       GEMINI_API_KEY).
  LOOP_EFFORT          Optional reasoning effort for each session: low, medium
                       or high (unset uses the CLI's default). Passed as
                       --effort on claude/agy/freehand and
                       -c model_reasoning_effort= on codex.
  LOOP_OVERLAY         Project overlay appended to the prompt (default:
                       project.md beside PROMPT_FILE; "none" disables it).
                       It holds prose only.
  LOOP_PRINT_PROMPT=1  Print the combined prompt and exit.

The values come from loop.toml beside this script, through config.py beside
it: the names, the paths, the ship mode and the GitHub account. At start,
run.py checks the file and stops with the error of each key path when it is
not valid. Every prompt ends with the Roles and paths block that config.py
roles prints, under the overlay.

Telegram (see notify.py beside this script): run.py takes a snapshot of the
bead states before each session and reports the changes after it. It also
sends one message when a session times out, when 3 sessions in a row fail,
and when the loop stops. notify.py runs under direnv exec in the primary
checkout when direnv is on PATH, so that .envrc supplies TELEGRAM_BOT_TOKEN
and TELEGRAM_CHAT_ID. The TELEGRAM_ variables never reach the agent.

GitHub account (pr mode only, when loop.toml says ship.mode = "pr"):
  ship.github_account in loop.toml names the account that the agents use.
  At start, run.py gets that account's token with gh auth token --user and
  exports it as GH_TOKEN for every session, whichever gh account is active.
  If origin is an SSH URL, it runs ssh -T git@<host> once and stops unless
  the reply greets the same account. An HTTPS origin needs no SSH check.
  Any failure stops the loop with exit 1 before the first session.

sleep and date +%s stay commands on PATH, so that the tests can drive the
loop with a fake sleep and a fake clock.
"""

import json
import os
import re
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import traceback
from datetime import datetime
from pathlib import Path
from typing import NoReturn

import config

# watch.py, notify.py and config.py sit beside this script, in the primary
# checkout's .loop/ folder. run.sh passes the path that it found, so the
# messages name the folder as run.sh did.
HARNESS_DIR = os.path.dirname(os.path.abspath(__file__))

# Exit on Ctrl-C during startup and pauses as well as during an agent session.
# TERM and HUP exit with their own codes, so that the stop message gives them.
EXIT_CODES = {signal.SIGINT: 130, signal.SIGTERM: 143, signal.SIGHUP: 129}

# A scheduled wakeup keeps claude -p alive after its final result.
CLAUDE_DISALLOWED_TOOLS = ["ScheduleWakeup", "CronCreate"]


class LoopExit(BaseException):
    """Stop the loop with an exit code. A BaseException, so that no
    `except Exception` swallows it."""

    def __init__(self, code: int) -> None:
        super().__init__(code)
        self.code = code


# The exit code of the first signal. A signal handler sets it before it raises
# LoopExit, so that the loop still stops if a destructor or a library loses
# the exception: check_stop() raises it again.
STOP_CODE: int | None = None
# While a session starts, a signal only sets STOP_CODE. run_session raises it
# once Popen has returned, so that it can stop the new process group.
DEFER_SIGNALS = False


def on_signal(signum: int, _frame) -> None:
    global STOP_CODE
    if STOP_CODE is None:
        STOP_CODE = EXIT_CODES[signum]
    if not DEFER_SIGNALS:
        raise LoopExit(STOP_CODE)


def exit_traps() -> None:
    for signum in EXIT_CODES:
        signal.signal(signum, on_signal)


def default_traps() -> None:
    for signum in EXIT_CODES:
        signal.signal(signum, signal.SIG_DFL)


def check_stop() -> None:
    if STOP_CODE is not None:
        raise LoopExit(STOP_CODE)


def say(*lines: str) -> None:
    """print with a flush, so that the output of the loop and of its children
    stays in order in a pipe."""
    for line in lines:
        print(line, flush=True)


def die(*lines: str) -> NoReturn:
    say(*lines)
    raise SystemExit(1)


def command_v(name: str) -> bool:
    return shutil.which(name) is not None


def run(args: list[str], **kw) -> int:
    """Run a command and return its exit code, as bash reports it: 128+n for
    a signal, 127 for a missing command and 126 for one that cannot run."""
    try:
        return exit_status(subprocess.run(args, check=False, **kw).returncode)
    except FileNotFoundError:
        print(f"{args[0]}: command not found", file=sys.stderr, flush=True)
        return 127
    except OSError as error:
        print(f"{args[0]}: {error.strerror}", file=sys.stderr, flush=True)
        return 126


def capture(args: list[str], **kw) -> tuple[int, str]:
    """Run a command and return its exit code and its stdout without the
    trailing newlines, as $(...) gives them."""
    try:
        done = subprocess.run(args, check=False, stdout=subprocess.PIPE, **kw)
    except FileNotFoundError:
        return 127, ""
    except OSError:
        return 126, ""
    text = done.stdout.decode("utf-8", "surrogateescape").rstrip("\n")
    return exit_status(done.returncode), text


def exit_status(returncode: int) -> int:
    """A process that a signal killed has the returncode -n. bash reports
    128+n."""
    return 128 - returncode if returncode < 0 else returncode


def read_text(path: str) -> str:
    """The text of a file as $(cat file) gives it: no NUL bytes and no
    trailing newlines. Bytes that are not UTF-8 survive."""
    data = Path(path).read_bytes().replace(b"\0", b"")
    return data.decode("utf-8", "surrogateescape").rstrip("\n")


def pause(seconds: int) -> None:
    """A killed or failed sleep must not end the loop (lpe-qi4)."""
    run(["sleep", str(seconds)])


def date_seconds() -> int | None:
    """The clock from date +%s, or None when it gives no number."""
    _, text = capture(["date", "+%s"])
    return int(text) if re.fullmatch(r"[0-9]+", text) else None


# Seconds in a duration such as 90, 90s, 30m, 2h or 1d: the forms GNU timeout
# accepted, apart from fractions. None for anything else.
def duration_seconds(text: str) -> int | None:
    match = re.fullmatch(r"([0-9]+)([smhd]?)", text)
    if match is None:
        return None
    mult = {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}[match.group(2)]
    return int(match.group(1)) * mult


# Freehand does not infer the provider from the model name, so the model
# prefix picks it. Returns the provider arguments, and the variable that must
# hold the API key (empty when freehand login stored the credentials). Exits 1
# on an unknown prefix.
def freehand_provider_args(model: str) -> tuple[list[str], str]:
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
    die(
        f"ERROR: LOOP_ENGINE=freehand cannot choose a provider for model {model}; use a claude-*, gpt-* or gemini-* model"
    )


# The paths in the loop-engineering clone whose commits count as drift:
# loop/<name> for each line of harness-files beside run.py, plus
# loop/interactive.template.md, which update.sh renders into CLAUDE.md and
# AGENTS.md, and skills/review-bead, which it installs into .claude/. Without
# the list (an install from before loop/harness-files), every commit under
# loop/ or skills/review-bead counts. harness_paths in
# skills/dev-env-setup/scripts/lib.sh prints the same text, and a test checks
# that the two agree.
def harness_paths(directory: str) -> str:
    listing = os.path.join(directory, "harness-files")
    if not os.path.isfile(listing):
        return "loop skills/review-bead"
    paths = ["loop/interactive.template.md", "skills/review-bead"]
    text = Path(listing).read_bytes().decode("utf-8", "surrogateescape")
    for line in text.split("\n"):
        # read -r with the default IFS trims spaces and tabs.
        name = line.strip(" \t")
        if name and not name.startswith("#"):
            paths.append(f"loop/{name}")
    return " ".join(paths)


def stamp_value(stamp: str, key: str) -> str:
    """The value of the first KEY= line of the stamp file, or ""."""
    try:
        text = Path(stamp).read_bytes().decode("utf-8", "surrogateescape")
    except OSError:
        return ""
    for line in text.split("\n"):
        if line.startswith(f"{key}="):
            return line[len(key) + 1 :]
    return ""


def behind_count(clone: str, commit: str, paths: str) -> str | None:
    """git rev-list --count of the commits on PATHS after COMMIT, or None."""
    code, count = capture(
        ["git", "-C", clone, "rev-list", "--count", f"{commit}..HEAD", "--"]
        + paths.split(),
        stderr=subprocess.DEVNULL,
    )
    return count if code == 0 else None


# One line when the loop-engineering clone has newer commits on the installed
# files than this harness. HARNESS_VERSION beside run.py names the clone and
# the commit that bootstrap.sh or update.sh installed. A missing stamp or
# clone, or a commit that the clone lacks, gives "", and no error here stops
# the loop. drift_line in skills/dev-env-setup/scripts/lib.sh prints the same
# text, and a test checks that the two agree.
def drift_line(stamp: str, paths: str) -> str:
    commit = stamp_value(stamp, "commit")
    clone = stamp_value(stamp, "clone")
    if not commit or not os.path.isdir(clone):
        return ""
    count = behind_count(clone, commit, paths)
    if count is None or count == "0":
        return ""
    count = "1 commit" if count == "1" else f"{count} commits"
    return f"harness is {count} behind loop-engineering; run update.sh"


# Where a session runs, in the form of Session.label in watch.py:
# <harness>[@<provider>]/<model>. A test makes sure that the two agree.
def harness_label(engine: str, model: str) -> str:
    harness = {"claude": "cc", "fw": "cc@fw", "freehand": "fh"}.get(engine, engine)
    if model:
        return f"{harness}/{model}"
    if engine in ("codex", "agy"):
        return f"{harness}/{engine} default"
    return f"{harness}/?"


def logical_cwd() -> str:
    """The working directory as pwd prints it: $PWD when it names the same
    folder, so that a symlinked path stays as the user typed it."""
    pwd = os.environ.get("PWD", "")
    try:
        if pwd.startswith("/") and os.path.samefile(pwd, "."):
            return pwd
    except OSError:
        pass
    return os.getcwd()


# Copy the agent's stdout to each sink, as tee -a did: raw bytes, flushed as
# they arrive, until end of file. A sink that fails prints its error and is
# dropped, and the copy goes on to the others. When WAKE is a file descriptor,
# the copy also ends as soon as WAKE is readable, without waiting for end of
# file: a process that left the agent's process group can hold stdout open.
def copy_output(source, sinks: list, wake: int | None = None) -> None:
    sinks = list(sinks)
    while True:
        if wake is not None:
            ready, _, _ = select.select([source, wake], [], [])
            if wake in ready:
                return
        # read1 does one read of the pipe and keeps no bytes back, so select
        # sees every byte that is still to be read.
        chunk = source.read1(65536)
        if not chunk:
            return
        for sink in list(sinks):
            try:
                sink.write(chunk)
                sink.flush()
            except OSError as error:
                log_error(getattr(sink, "name", "output"), error)
                sinks.remove(sink)


def session_line(engine: str, model: str, started: str) -> bytes:
    """The loop.session line, with the bytes that jq -nc wrote: no spaces
    and no \\u escapes for characters above ASCII."""

    def clean(value: str) -> str:
        # jq replaces bytes that are not UTF-8 with U+FFFD.
        return value.encode("utf-8", "surrogateescape").decode("utf-8", "replace")

    line = {
        "type": "loop.session",
        "engine": clean(engine),
        "model": clean(model),
        "started": clean(started),
    }
    text = json.dumps(line, separators=(",", ":"), ensure_ascii=False)
    return (text + "\n").encode("utf-8")


def jq_text(value) -> str:
    """A value as jq -r '... // empty' prints it: "" for null and false, a
    string as it is, any other value as JSON."""
    if value is None or value is False:
        return ""
    return value if isinstance(value, str) else json.dumps(value)


def json_ids(text: str) -> list[str]:
    """The ids that jq -r '.[].id // empty' prints for TEXT."""
    try:
        data = json.loads(text)
    except ValueError:
        return []
    if isinstance(data, dict):
        items = list(data.values())
    elif isinstance(data, list):
        items = data
    else:
        return []
    ids = []
    for item in items:
        if not isinstance(item, dict):
            break  # jq stops with an error at the first item that is no object
        if value := jq_text(item.get("id")):
            ids.append(value)
    return ids


def group_alive(proc: subprocess.Popen) -> bool:
    """Whether the process group still exists. On macOS, killpg raises
    PermissionError, not ProcessLookupError, while the group holds only a dead
    process that nobody waited for, so reap the agent first and count that
    case as gone."""
    proc.poll()
    try:
        os.killpg(proc.pid, 0)
    except (ProcessLookupError, PermissionError):
        return False
    return True


# Each session runs in its own process group, so that the watchdog and Ctrl-C
# stop the agent and every child it started, and nothing else. GNU timeout
# counted only awake time on macOS, and a session that started before the Mac
# slept ran 12h52m against a 2h limit (lpe-k08). The watchdog compares the
# wall clock with the start instead, so its first check after a sleep sees the
# real elapsed time.


# Send INT to a process group, then KILL if it still exists after GRACE
# seconds. CANCELLED ends the wait without the KILL.
def stop_group(pgid, grace, alive, pause_fn=pause, cancelled=lambda: False) -> None:
    try:
        os.killpg(pgid, signal.SIGINT)
    except OSError:
        return
    waited = 0
    while waited < grace and alive():
        if cancelled():
            return
        pause_fn(1)
        waited += 1
    if cancelled():
        return
    try:
        os.killpg(pgid, signal.SIGKILL)
    except OSError:
        pass


class Watchdog:
    """A helper thread that stops the session when the limit passes. It waits
    with a sleep command as a child process, and checks every 5 seconds, or
    sooner when less time is left. stop() kills that sleep at once, so the
    end of a session is noticed at once, not at the next check. A sleep that
    ends early or is killed does no harm: the watchdog reads the clock again.
    """

    def __init__(self, proc: subprocess.Popen, limit: int, start: int | None):
        self.proc = proc
        # Readable once the watchdog has fired and stopped the group, so that
        # the copy of stdout ends without waiting for end of file.
        self.fired_fd, self.fired_w = os.pipe()
        self.limit = limit
        self.start = start
        self.lock = threading.RLock()
        self.done = False  # the session ended
        self.aborted = False  # a signal stops the loop
        self.fired = False  # the limit passed and the watchdog stops the group
        self.sleeper: subprocess.Popen | None = None
        self.wake = threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def alive(self) -> bool:
        return group_alive(self.proc)

    def elapsed(self) -> int | None:
        now = date_seconds()
        if now is None or self.start is None:
            return None
        return now - self.start

    def cancelled(self) -> bool:
        return self.aborted or (self.done and not self.fired)

    def sleep(self, seconds: int) -> None:
        with self.lock:
            if self.cancelled():
                return
            try:
                self.sleeper = subprocess.Popen(["sleep", str(seconds)])
            except OSError:
                self.sleeper = None
        if self.sleeper is None:
            self.wake.wait(seconds)
            return
        self.sleeper.wait()
        with self.lock:
            self.sleeper = None

    # The limit applies until the session ends, also when the group is gone:
    # a process that left the group can hold the agent's stdout open.
    def run(self) -> None:
        while not self.cancelled():
            elapsed = self.elapsed()
            left = self.limit if elapsed is None else self.limit - elapsed
            if left <= 0:
                with self.lock:
                    if self.done:
                        return
                    self.fired = True
                stop_group(self.proc.pid, 60, self.alive, self.sleep, self.cancelled)
                os.write(self.fired_w, b"x")
                return
            self.sleep(min(left, 5))

    def stop(self, abort: bool = False) -> bool:
        """End the watchdog and return whether it fired. A watchdog that fired
        finishes its KILL grace period, unless ABORT."""
        with self.lock:
            self.done = True
            self.aborted = self.aborted or abort
            if self.cancelled():
                self.wake.set()
                if self.sleeper is not None:
                    try:
                        self.sleeper.kill()
                    except OSError:
                        pass
        self.thread.join()
        # run_session can call stop twice: a signal after the first stop.
        if self.fired_fd >= 0:
            os.close(self.fired_fd)
            os.close(self.fired_w)
            self.fired_fd = self.fired_w = -1
        return self.fired


class Loop:
    """The state of one loop: the values from loop.toml and the startup
    checks, and the counters between sessions."""

    def __init__(self, argv: list[str]) -> None:
        self.argv = argv
        self.notify_tmp = ""
        self.snapshot = ""
        self.notify_on = False
        self.telegram_env: list[str] = []
        self.started = False

    # --- startup ----------------------------------------------------------

    def startup(self) -> None:
        env = os.environ
        # loop.toml first: no check, loop or session runs on a file that is
        # not valid. load checks the whole file, and each error names its key
        # path.
        toml = os.path.join(HARNESS_DIR, "loop.toml")
        try:
            values = config.load(toml)
        except config.ConfigError as error:
            print(error, file=sys.stderr, flush=True)
            die(f"ERROR: {toml} is not valid; fix it, then restart the loop")
        self.values = config.shell_values(values)
        self.roles_block = config.roles_block(values)

        self.agent = self.argv[0] if self.argv and self.argv[0] else "Ralph"
        self.prompt_file = (
            self.argv[1] if len(self.argv) > 1 and self.argv[1] else "CODER.md"
        )
        self.session_timeout = env.get("LOOP_SESSION_TIMEOUT") or "2h"
        self.engine = env.get("LOOP_ENGINE") or "claude"
        self.effort = env.get("LOOP_EFFORT") or ""

        if self.effort not in ("", "low", "medium", "high"):
            die(f"ERROR: LOOP_EFFORT must be low, medium or high (got: {self.effort})")

        # The engine picks the command and the model default. Reviewing on a
        # second model family is the point of the codex engine, so it gets no
        # default model: an unset LOOP_MODEL there means whatever the ChatGPT
        # plan runs by default.
        self.freehand_args: list[str] = []
        self.freehand_key_env = ""
        model = env.get("LOOP_MODEL") or ""
        if self.engine == "claude":
            model = model or "claude-opus-5-5"
        elif self.engine in ("codex", "agy"):
            pass
        elif self.engine == "fw":
            if not model:
                die(
                    "ERROR: LOOP_ENGINE=fw needs LOOP_MODEL, for example deepseek-flash-latest[1m]"
                )
        elif self.engine == "freehand":
            if not model:
                die(
                    "ERROR: LOOP_ENGINE=freehand needs LOOP_MODEL, for example claude-opus-5-5"
                )
            self.freehand_args, self.freehand_key_env = freehand_provider_args(model)
        else:
            die(
                f"ERROR: LOOP_ENGINE must be claude, codex, fw, agy or freehand (got: {self.engine})"
            )
        self.model = model

        limit = duration_seconds(self.session_timeout)
        if limit is None:
            die(
                f"ERROR: LOOP_SESSION_TIMEOUT must be a whole number with an optional suffix s, m, h or d (got: {self.session_timeout})"
            )
        self.session_limit = limit

        # The agent reads this to choose its engine-specific steps: on codex,
        # the reviewer reviews with `codex exec review` instead of the
        # /code-review skill.
        env["LOOP_ENGINE"] = self.engine

        # bd resolves its actor from $BEADS_ACTOR (then git user.name, then
        # $USER). The actor must match the bead's assignee or `bd update
        # --claim` refuses ("already claimed by Ralph"), and it attributes the
        # audit trail correctly.
        env["BEADS_ACTOR"] = self.agent

        if not os.path.isfile(self.prompt_file):
            die(
                f"ERROR: {self.prompt_file} not found in {logical_cwd()}",
                "Hint: cd into the target repo (or worktree) before running, or pass an absolute path as arg 2.",
            )

        # The overlay defaults to project.md beside the prompt file.
        # LOOP_OVERLAY overrides the path; LOOP_OVERLAY=none runs the base
        # prompt alone.
        overlay = env.get("LOOP_OVERLAY") or os.path.join(
            os.path.dirname(self.prompt_file) or ".", "project.md"
        )
        if overlay == "none":
            overlay = ""
        elif not os.path.isfile(overlay):
            die(
                f"ERROR: project overlay {overlay} not found",
                "Hint: create it, point LOOP_OVERLAY at it, or set LOOP_OVERLAY=none.",
            )
        self.overlay_file = overlay

        # LOOP_PRINT_PROMPT=1 prints the combined prompt and exits, to check
        # an overlay.
        if env.get("LOOP_PRINT_PROMPT"):
            out = sys.stdout.buffer
            out.write(Path(self.prompt_file).read_bytes())
            if self.overlay_file:
                out.write(b"\n\n" + Path(self.overlay_file).read_bytes())
            out.write(f"\n{self.roles_block}\n".encode())
            out.flush()
            raise SystemExit(0)

        # fw starts Claude Code against the Fireworks endpoint. Its --check
        # makes sure that the key and the model are set up, calls no model and
        # costs no tokens. Its output is discarded when it passes.
        if self.engine == "fw":
            if not command_v("fw"):
                die("ERROR: LOOP_ENGINE=fw needs fw on PATH (usually ~/.local/bin/fw)")
            check = subprocess.run(
                ["fw", "--model", self.model, "--check"],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
            )
            if check.returncode != 0:
                error = check.stderr.decode("utf-8", "surrogateescape").rstrip("\n")
                die(f"ERROR: fw --model {self.model} --check failed:", error)

        # Freehand reads the Anthropic and OpenAI credentials that freehand
        # login stored. Only Gemini needs a key in the environment
        # (freehand_key_env). No model is called here.
        if self.engine == "freehand":
            if not command_v("freehand"):
                die(
                    "ERROR: LOOP_ENGINE=freehand needs freehand on PATH (install it with: uv tool install freehand-ai)"
                )
            if self.freehand_key_env and not env.get(self.freehand_key_env):
                die(
                    f"ERROR: LOOP_ENGINE=freehand with model {self.model} needs {self.freehand_key_env} in the environment"
                )

        self.stream_log = bool(env.get("LOOP_STREAM_LOG"))
        self.log_dir = env.get("LOOP_LOG_DIR") or "/tmp/loop-sessions"
        self.keep_awake = False
        if env.get("LOOP_KEEP_AWAKE"):
            if command_v("caffeinate"):
                self.keep_awake = True
            else:
                say("WARNING: caffeinate not found; LOOP_KEEP_AWAKE has no effect")

        self.pin_github_account()

        self.harness_paths = harness_paths(HARNESS_DIR)
        self.role = self.agent_role()
        self.label = harness_label(self.engine, self.model)

        # Telegram. The TELEGRAM_ variables leave the environment here, so
        # that no session sees them, and only notify() passes them on.
        # envrc_dir is the parent of the harness folder, where .envrc lives.
        self.envrc_dir = os.path.dirname(HARNESS_DIR)
        for name in list(env):
            if name.startswith("TELEGRAM_"):
                self.telegram_env.append(f"{name}={env.pop(name)}")

        self.notify_on = (
            self.notify_run(
                ["check"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
            )
            == 0
        )

        self.print_startup_block()
        self.started = True

        # The snapshot of the bead states before a session: in the session
        # log folder, or in a temporary file that the stop removes.
        if self.notify_on and self.stream_log:
            self.snapshot = f"{self.log_dir}/notify-snapshot.json"
            os.makedirs(os.path.dirname(self.snapshot) or ".", exist_ok=True)
        elif self.notify_on:
            fd, self.notify_tmp = tempfile.mkstemp(
                prefix="loop-notify.", dir=env.get("TMPDIR") or "/tmp"
            )
            os.close(fd)
            self.snapshot = self.notify_tmp

    # In pr mode the agents act as one GitHub account: ship.github_account in
    # loop.toml. The account that gh has active when the loop starts must not
    # decide it, so pin that account's token as GH_TOKEN for every session. gh
    # uses it, and so does git over HTTPS through gh's credential helper. An
    # SSH push uses the SSH key instead, so check once that the key belongs to
    # the same account. Every failure stops the loop before the first session.
    # Never print the token.
    def pin_github_account(self) -> None:
        if self.values["SHIP_MODE"] != "pr":
            return
        account = self.values["GITHUB_ACCOUNT"]
        code, token = capture(
            ["gh", "auth", "token", "--user", account], stderr=subprocess.DEVNULL
        )
        if code != 0 or not token:
            die(
                f"ERROR: gh has no token for the GitHub account {account}",
                f"Hint: run 'gh auth login' and log in as {account}, then restart the loop.",
            )
        os.environ["GH_TOKEN"] = token
        code, url = capture(
            ["git", "remote", "get-url", "origin"], stderr=subprocess.DEVNULL
        )
        if code != 0:
            url = ""
        if url == "" or url.startswith(("http://", "https://")):
            return
        if url.startswith("ssh://"):
            host = url[len("ssh://") :]
            host = host.split("@", 1)[1] if "@" in host else host
            host = host.split("/", 1)[0]
        elif re.fullmatch(r".*@.*:.*", url, re.DOTALL):
            host = url.split("@", 1)[1].split(":", 1)[0]
        else:
            return
        # Pass a port only when the URL names one: -p overrides ~/.ssh/config.
        port = ""
        if ":" in host:
            port = host.rsplit(":", 1)[1]
            host = host.split(":", 1)[0]
        # ssh -T exits 1 even when GitHub greets the key, so read the reply.
        ssh = ["ssh", "-T", *(["-p", port] if port else [])]
        ssh += ["-o", "BatchMode=yes", "-o", "ConnectTimeout=10", f"git@{host}"]
        try:
            reply = subprocess.run(
                ssh,
                check=False,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
            ).stdout.decode("utf-8", "surrogateescape")
        except OSError:
            reply = "ssh: command not found"
        reply = reply.rstrip("\n")
        match = re.search(r"Hi ([^!]*)!", reply)
        who = match.group(1) if match else ""
        if who != account:
            die(
                f"ERROR: git pushes to origin over SSH as '{who or 'unknown'}', but GITHUB_ACCOUNT is '{account}'",
                f"ssh -T git@{host} replied: {reply}",
            )

    # coder or reviewer, from coder.name and reviewer.name in loop.toml.
    def agent_role(self) -> str:
        if self.agent == self.values["CODER"]:
            return "coder"
        if self.agent == self.values["REVIEWER"]:
            return "reviewer"
        return "unknown role"

    # An absolute path, relative to the primary checkout when it is inside it.
    def show_path(self, path: str) -> str:
        if not path.startswith("/"):
            path = f"{logical_cwd()}/{path.removeprefix('./')}"
        primary = self.values["PRIMARY"].removesuffix("/")
        return path.removeprefix(f"{primary}/")

    # The installed commit and whether the clone has newer commits on the
    # installed files.
    def version_text(self) -> str:
        stamp = os.path.join(HARNESS_DIR, "HARNESS_VERSION")
        commit = stamp_value(stamp, "commit")
        clone = stamp_value(stamp, "clone")
        if not commit:
            return "unknown"
        code, short = capture(
            ["git", "-C", clone, "rev-parse", "--short", commit],
            stderr=subprocess.DEVNULL,
        )
        if code != 0:
            short = commit[:7]
        # drift_line owns the warning text, so it runs only when there is
        # drift.
        count = behind_count(clone, commit, self.harness_paths) or ""
        if count == "":
            return short
        if count == "0":
            return f"{short} (up to date)"
        return f"{short} ({drift_line(stamp, self.harness_paths)})"

    # The configuration, once, after every startup check passed. Never a
    # token.
    def print_startup_block(self) -> None:
        ship = self.values["SHIP_MODE"]
        if ship == "pr":
            ship = f"pr, as {self.values['GITHUB_ACCOUNT']}"
        prompt = "no overlay"
        if self.overlay_file:
            prompt = self.show_path(self.overlay_file)
        prompt = f"{self.show_path(self.prompt_file)} + {prompt}"
        logs = "off"
        if self.stream_log:
            logs = self.show_path(self.log_dir)
        timeout = self.session_timeout if self.session_limit > 0 else "none"
        rows = [
            ("harness", self.label),
            ("ship", ship),
            ("prompt", prompt),
            ("logs", logs),
            ("timeout", timeout),
            ("version", self.version_text()),
        ]
        say(f"=== {self.agent} ({self.role}) ===")
        say(*(f"{name:<9}{value}" for name, value in rows))
        say("notifications on" if self.notify_on else "notifications off")
        say("")

    # --- notify -----------------------------------------------------------

    # Runs notify.py with the TELEGRAM_ variables, through direnv when it is
    # on PATH.
    def notify_run(self, args: list[str], **kw) -> int:
        cmd = ["uv", "run", "--quiet", os.path.join(HARNESS_DIR, "notify.py"), *args]
        if command_v("direnv"):
            cmd = ["direnv", "exec", self.envrc_dir, *cmd]
        return run(
            ["env", "DIRENV_LOG_FORMAT=", *self.telegram_env, *cmd],
            stdin=subprocess.DEVNULL,
            **kw,
        )

    # A notify call never stops the loop and never changes an exit code.
    def notify(self, *args: str) -> None:
        if self.notify_on:
            self.notify_run(list(args))

    # One message when the loop stops, from Ctrl-C or an error. A hard kill
    # sends nothing.
    def on_exit(self, code: int) -> int:
        try:
            self.notify("send", f"{self.agent} loop stopped (exit {code})")
        except LoopExit as stop:
            code = stop.code
        finally:
            if self.notify_tmp:
                try:
                    os.remove(self.notify_tmp)
                except OSError:
                    pass
        return code

    # --- beads ------------------------------------------------------------

    # Count beads via JSON rather than scraping human-readable output, which
    # breaks silently if bd rewords its messages. Returns -1 when bd itself
    # fails (e.g. embedded Dolt is single-writer, so a concurrent interactive
    # bd session can hold the lock) or prints anything but a JSON list, so
    # callers can tell "no work" from "bd down".
    def bead_count(self, *args: str) -> int:
        code, out = capture([*args, "--json"], stderr=subprocess.DEVNULL)
        if code != 0:
            return -1
        try:
            data = json.loads(out)
        except ValueError:
            return -1
        return len(data) if isinstance(data, list) else -1

    def in_progress_ids(self) -> list[str]:
        _, out = capture(
            [
                "bd",
                "list",
                f"--assignee={self.agent}",
                "--status=in_progress",
                "--json",
            ],
            stderr=subprocess.DEVNULL,
        )
        return json_ids(out)

    # In local mode the reviewer merges into the primary checkout, and
    # REVIEWER.md exits without a merge when the primary is not on main or has
    # modified or staged tracked files outside .beads/. Starting a session
    # then only burns money, so the loop waits. Returns the reason when busy,
    # and None when the reviewer may run (also for the coder and in pr mode).
    def primary_busy_reason(self) -> str | None:
        if self.values["SHIP_MODE"] != "local":
            return None
        if self.agent != self.values["REVIEWER"]:
            return None
        primary = self.values["PRIMARY"]
        code, branch = capture(
            ["git", "-C", primary, "rev-parse", "--abbrev-ref", "HEAD"],
            stderr=subprocess.DEVNULL,
        )
        if code != 0:
            branch = "?"
        if branch != "main":
            return f"on {branch}"
        _, status = capture(
            ["git", "-C", primary, "status", "--porcelain", "--untracked-files=no"],
            stderr=subprocess.DEVNULL,
        )
        if any(line and ".beads/" not in line for line in status.split("\n")):
            return "modified tracked files"
        return None

    # Append the finished session's cost to its bead. The agent cannot do
    # this: the cost arrives in the closing event, after the agent has exited.
    # watch.py --summary reads the bead and the cost back out of the log. A
    # resumed session may never claim, tag or review, so the bead falls back
    # to the one bead the agent held when the session started. Every failure
    # only warns: a missing cost note must never stop the loop.
    def record_cost(self, log: str, held: list[str]) -> None:
        watch = os.path.join(HARNESS_DIR, "watch.py")
        code, summary = capture(
            [
                "uv",
                "run",
                "--quiet",
                watch,
                "--summary",
                log,
                "--agent",
                self.agent,
                "--prefix",
                self.values["BEAD_PREFIX"],
            ],
            stderr=subprocess.DEVNULL,
        )
        if code != 0:
            say(f"WARNING: could not read {log}; no cost note for this session")
            return
        note, bead = summary_field(summary, "note"), summary_field(summary, "bead")
        if not note:
            say("WARNING: the session did not finish; no cost note")
            return
        if not bead:
            if len(held) != 1:
                say(f"WARNING: no bead found for this session; no cost note: {note}")
                return
            bead = held[0]
        # bd is single-writer, so a human's interactive session can hold the
        # lock.
        quiet = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
        for attempt in (1, 2, 3):
            if run(["bd", "note", bead, note], **quiet) == 0:
                say(f"Cost note on {bead}: {note}")
                return
            if attempt < 3:
                pause(10)
        say(f"WARNING: bd note failed on {bead}; no cost note: {note}")

    # --- sessions ---------------------------------------------------------

    def agent_cmd(self, prompt: str) -> list[str]:
        """The agent command for one session. Built per session, because the
        prompt is re-read each iteration. claude needs two flags to emit the
        JSONL that codex exec --json emits on its own, so only it reads
        LOOP_STREAM_LOG here. fw runs Claude Code and passes everything after
        -- to it, but it sets the model itself and rejects --model there."""
        model, effort = self.model, self.effort
        stream = self.stream_log
        if self.engine == "codex":
            cmd = [
                "codex",
                "exec",
                "--json",
                "--dangerously-bypass-approvals-and-sandbox",
            ]
            if model:
                cmd += ["-m", model]
            if effort:
                cmd += ["-c", f"model_reasoning_effort={effort}"]
            cmd += [prompt]
        elif self.engine == "agy":
            cmd = ["agy", "-p", prompt, "--dangerously-skip-permissions"]
            if model:
                cmd += ["--model", model]
            if effort:
                cmd += ["--effort", effort]
            if stream:
                cmd += ["--output-format", "stream-json"]
        elif self.engine == "freehand":
            # Freehand prints one JSON event per line with --json. Without it,
            # the summary goes to stdout and the activity to stderr.
            cmd = ["freehand", "-p", prompt, "--model", model, *self.freehand_args]
            if effort:
                cmd += ["--effort", effort]
            if stream:
                cmd += ["--json"]
        else:
            if self.engine == "fw":
                cmd = ["fw", "--model", model, "--", "-p", prompt]
            else:
                cmd = ["claude", "-p", prompt, "--model", model]
            if effort:
                cmd += ["--effort", effort]
            cmd += ["--dangerously-skip-permissions"]
            cmd += ["--disallowedTools", *CLAUDE_DISALLOWED_TOOLS]
            if stream:
                cmd += ["--verbose", "--output-format", "stream-json"]
        if self.keep_awake:
            cmd = ["caffeinate", "-i", *cmd]
        return cmd

    # Runs CMD under the watchdog, copying its stdout to SESSION_LOG when it
    # is set. Returns the agent's exit code, or 124 when the limit passed.
    def run_session(self, cmd: list[str], session_log: str) -> int:
        global DEFER_SIGNALS
        start = date_seconds()
        proc = watchdog = None
        try:
            # Its own process group in the same terminal session: Ctrl-C
            # reaches the loop but not the session, so the loop passes it on.
            DEFER_SIGNALS = True
            try:
                proc = subprocess.Popen(
                    cmd,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE if session_log else None,
                    process_group=0,
                )
            except OSError as error:
                # bash reports 127 for a missing command and 126 for one that
                # cannot run, also because the prompt is too long.
                missing = isinstance(error, FileNotFoundError)
                reason = "command not found" if missing else error.strerror
                print(f"{cmd[0]}: {reason}", file=sys.stderr, flush=True)
                code = 127 if missing else 126
            finally:
                DEFER_SIGNALS = False
            check_stop()
            if proc is None:
                return code
            if self.session_limit > 0:
                watchdog = Watchdog(proc, self.session_limit, start)
            if session_log:
                log = open_log(session_log)
                try:
                    copy_output(
                        proc.stdout,
                        [sys.stdout.buffer, *filter(None, [log])],
                        watchdog.fired_fd if watchdog else None,
                    )
                finally:
                    if log is not None:
                        close_log(log, session_log)
                proc.stdout.close()
            code = exit_status(proc.wait())
            fired = watchdog.stop() if watchdog else False
            check_stop()
            return 124 if fired else code
        except BaseException as error:
            # A second signal during the grace period ends the loop at once.
            if isinstance(error, LoopExit):
                default_traps()
            if watchdog is not None:
                watchdog.stop(abort=True)
            if proc is not None:
                stop_group(proc.pid, 10, lambda: group_alive(proc))
            raise

    def prompt(self) -> str:
        # Re-read the prompt file each iteration so changes take effect
        # without restart. Project overlay: the base prompt holds the loop
        # protocol, the overlay holds the project facts (context, paths, gate,
        # review method). Re-read each iteration like the base.
        prompt = read_text(self.prompt_file)
        if self.overlay_file:
            prompt += "\n\n" + read_text(self.overlay_file)
        # The values from loop.toml, last, so that they stay in the Project
        # section.
        return prompt + "\n\n" + self.roles_block

    def loop(self) -> None:
        # Sessions in a row that exited non-zero, not counting timeouts.
        failed_sessions = 0
        # The busy reason printed last, so a wait prints its reason once, not
        # every 30s.
        last_busy = None
        agent = self.agent
        while True:
            check_stop()
            prompt = self.prompt()

            # Show both in_progress (agent's claimed work) and ready (new
            # work) beads. Agent resumes in_progress first per its prompt's
            # Phase 0; both lists are shown here for operator visibility.
            in_progress = self.bead_count(
                "bd", "list", f"--assignee={agent}", "--status=in_progress"
            )
            ready = self.bead_count("bd", "ready", f"--assignee={agent}")

            if in_progress < 0 or ready < 0:
                say("WARNING: bd unavailable (db locked or erroring); retrying in 30s")
                pause(30)
                continue

            if in_progress == 0 and ready == 0:
                say(f"No beads for {agent}. Zzzzzz...")
                pause(30)
                continue

            # After the bead counts, so that "No beads" still prints with no
            # work.
            busy = self.primary_busy_reason()
            if busy is not None:
                if busy != last_busy:
                    say(f"primary checkout busy: {busy}; waiting to start {agent}")
                    last_busy = busy
                pause(30)
                continue
            last_busy = None

            if in_progress > 0:
                say("In-progress beads (claimed, not finished):")
                run(
                    ["bd", "list", f"--assignee={agent}", "--status=in_progress"],
                    stderr=subprocess.STDOUT,
                )
                say("")
                if os.environ.get("LOOP_SHOW_BEAD"):
                    for bead in self.in_progress_ids()[:5]:
                        say(f"--- bd show {bead} ---")
                        show_bead(bead)
                        say("")
            if ready > 0:
                say("Ready beads (unclaimed, no blockers):")
                run(["bd", "ready", f"--assignee={agent}"], stderr=subprocess.STDOUT)
                say("")

            # The beads this agent holds as the session starts: the fallback
            # for a session whose log names no bead (see record_cost).
            held = self.in_progress_ids()

            self.notify("snapshot", self.snapshot)

            say(
                "",
                f"=== {now()} === {agent} ({self.role}) on {self.label}: session starts ===",
            )
            say("==================================================")

            cmd = self.agent_cmd(prompt)

            # The session's exit code never stops the loop: one bad session
            # (API blip, rate limit, timeout) must not turn into a dead daemon.
            session_log = ""
            if self.stream_log:
                # A problem with the log never stops the loop: each step
                # prints its error, and the session still runs.
                log_dir = self.log_dir
                try:
                    os.makedirs(log_dir, exist_ok=True)
                except OSError as error:
                    log_error(log_dir, error)
                session_log = f"{log_dir}/{datetime.now():%Y%m%d-%H%M%S}.jsonl"
                try:
                    point_link(session_log, f"{log_dir}/current.jsonl")
                except OSError as error:
                    log_error(f"{log_dir}/current.jsonl", error)
                say(f"Stream log: {session_log} (tail -f {log_dir}/current.jsonl)")
                # watch.py reads this first line for the engine, the model and
                # the start time: codex exec names no model in its own JSON
                # even when -m was passed, and its events carry no timestamps
                # at all. json.dumps keeps the JSON valid whatever the values
                # hold, and the session is APPENDED below, after this line.
                started = datetime.now().astimezone().strftime("%Y-%m-%dT%H:%M:%S%z")
                try:
                    Path(session_log).write_bytes(
                        session_line(self.engine, self.model, started)
                    )
                except OSError as error:
                    log_error(session_log, error)
            session_exit = self.run_session(cmd, session_log)

            if session_exit == 124:
                say(f"{self.engine} session timed out after {self.session_timeout}")
            else:
                say(f"{self.engine} exited with {session_exit}")
            if session_log:
                self.record_cost(session_log, held)
            self.notify("report", self.snapshot, "--agent", agent)
            if session_exit == 124:
                held_text = " ".join(held) or "no bead"
                self.notify(
                    "send",
                    f"{agent} session timed out after {self.session_timeout} on {held_text}",
                )
            elif session_exit == 0:
                failed_sessions = 0
            else:
                failed_sessions += 1
                if failed_sessions == 3:
                    self.notify(
                        "send",
                        f"{agent}: 3 sessions in a row failed, last exit {session_exit}",
                    )
            say(f"=== {now()} === Session ended ===", "")

            pause(30)


def summary_field(summary: str, key: str) -> str:
    """jq -r '.KEY // empty' of the watch.py summary, as $(...) gives it."""
    try:
        data = json.loads(summary)
    except ValueError:
        return ""
    if not isinstance(data, dict):
        return ""
    return jq_text(data.get(key)).rstrip("\n")


def show_bead(bead: str) -> None:
    """bd show BEAD 2>&1 | grep -v '^Warning:'"""
    try:
        out = subprocess.run(
            ["bd", "show", bead],
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        ).stdout
    except OSError:
        return
    lines = out.splitlines(keepends=True)
    kept = b"".join(line for line in lines if not line.startswith(b"Warning:"))
    if kept and not kept.endswith(b"\n"):
        kept += b"\n"  # grep ends each line it prints
    sys.stdout.buffer.write(kept)
    sys.stdout.buffer.flush()


def now() -> str:
    return f"{datetime.now():%Y-%m-%d %H:%M:%S}"


def point_link(target: str, link: str) -> None:
    """ln -sf TARGET LINK, through a temporary name, so that a watcher never
    sees the link missing."""
    tmp = f"{link}.{os.getpid()}.tmp"
    try:
        os.remove(tmp)
    except FileNotFoundError:
        pass
    os.symlink(target, tmp)
    os.replace(tmp, link)


def open_log(path: str):
    """The session log, opened to append, or None with a warning when it
    cannot be opened: the session still runs, as with tee -a."""
    try:
        return open(path, "ab")
    except OSError as error:
        log_error(path, error)
        return None


def close_log(log, path: str) -> None:
    """Close the session log. On a full disk the close fails again, because
    the buffer still holds the bytes of a failed flush: print the error."""
    try:
        log.close()
    except OSError as error:
        log_error(path, error)


def log_error(path: str, error: OSError) -> None:
    print(f"{path}: {error.strerror or error}", file=sys.stderr, flush=True)


def clean_environment() -> None:
    """uv run sets VIRTUAL_ENV, UV and UV_RUN_RECURSION_DEPTH, and puts
    $VIRTUAL_ENV/bin first on PATH. bash did not. Remove them, so that a
    python or uv run in a session does not find the environment of the
    harness. A VIRTUAL_ENV that the user set before the start is lost."""
    env = os.environ
    venv = env.pop("VIRTUAL_ENV", None)
    env.pop("UV", None)
    env.pop("UV_RUN_RECURSION_DEPTH", None)
    if venv and "PATH" in env:
        first, sep, rest = env["PATH"].partition(":")
        if first == f"{venv}/bin":
            env["PATH"] = rest if sep else ""


def main(argv: list[str]) -> int:
    exit_traps()
    clean_environment()
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(errors="surrogateescape")
    loop = Loop(argv)
    try:
        loop.startup()
        loop.loop()
        code = 0
    except LoopExit as stop:
        code = stop.code
    except SystemExit as stop:
        code = stop.code if isinstance(stop.code, int) else 1
    except Exception:  # noqa: BLE001 - any crash still sends the stop message
        traceback.print_exc()
        code = 1
    if loop.started:
        # Signals during the stop message: the first one sets the exit code.
        code = loop.on_exit(code)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
