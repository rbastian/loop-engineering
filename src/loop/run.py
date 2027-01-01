"""The `loop run` command: run the coder or the reviewer agent loop.

  loop run <coder|reviewer> [--project DIR] [--prompt FILE]

The loop reads .loop/loop.toml in the primary checkout: the agent name, the
engine and the model of ROLE, the names and paths of the Roles and paths
block, and the GitHub account. Without --project, it finds the primary
checkout from the current directory, also from a worktree of it. Each session
gets the role's prompt, then the project overlay, then the Roles and paths
block. The prompt is --prompt FILE, else .loop/CODER.md or .loop/REVIEWER.md
in the primary checkout when that file exists, else the prompt bundled in the
package. The prompt and the overlay are read again before each session.

Environment (an empty value counts as unset):
  LOOP_ENGINE          claude, codex, fw, agy or freehand: overrides the
                       role's engine in loop.toml.
  LOOP_MODEL           Overrides the role's model. Unset, the role's model
                       applies only on the role's own engine. Then claude
                       defaults to claude-opus-5-5 for the coder and
                       claude-sonnet-5-5 for the reviewer; codex and agy use
                       the CLI's default; fw and freehand need a model.
                       freehand picks its provider from the prefix: claude-*,
                       gpt-* or gemini-* (gemini-* also needs GEMINI_API_KEY).
  LOOP_EFFORT          low, medium or high.
  LOOP_SESSION_TIMEOUT Wall-clock limit per session (default 2h): a whole
                       number with an optional suffix s, m, h or d. 0 means no
                       limit. Time while the Mac sleeps counts too.
  LOOP_OVERLAY         The overlay file (default .loop/project.md in the
                       primary checkout; "none" disables it).
  LOOP_PRINT_PROMPT=1  Print the combined prompt and exit.
  LOOP_STREAM_LOG=1    Tee each session's JSONL to $LOOP_LOG_DIR/<time>.jsonl
                       (default /tmp/loop-sessions), keep a current.jsonl
                       link, and append a "Session cost:" note to the bead.
  LOOP_SHOW_BEAD=1     Run bd show for each in-progress bead between sessions.
  LOOP_KEEP_AWAKE=1    Run each session under caffeinate -i.

GitHub account: at start, the loop exports the token of ship.github_account
as GH_TOKEN. If origin of the primary checkout is an SSH URL, ssh -T must
greet the same account. Any failure stops the loop before the first session.

sleep and date +%s stay commands on PATH, so that the tests can drive the
loop with a fake sleep and a fake clock.
"""

import argparse
import importlib.metadata
import json
import os
import re
import select
import shutil
import signal
import subprocess
import sys
import threading
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import NoReturn

from loop import config, resources

ROLE_FILES = {"coder": "CODER.md", "reviewer": "REVIEWER.md"}

ENGINES = ("claude", "codex", "fw", "agy", "freehand")

# The model of the claude engine when neither LOOP_MODEL nor loop.toml gives one.
CLAUDE_MODELS = {"coder": "claude-opus-5-5", "reviewer": "claude-sonnet-5-5"}

# An example model for the error of each engine that needs one.
MODEL_EXAMPLES = {"fw": "deepseek-flash-latest[1m]", "freehand": "claude-opus-5-5"}

# Exit on Ctrl-C during startup and pauses as well as during an agent session.
# TERM and HUP exit with their own codes.
EXIT_CODES = {signal.SIGINT: 130, signal.SIGTERM: 143, signal.SIGHUP: 129}

# A scheduled wakeup keeps claude -p alive after its final result.
CLAUDE_DISALLOWED_TOOLS = ["ScheduleWakeup", "CronCreate"]


class LoopExit(BaseException):
    """Stop the loop with an exit code. A BaseException, so that no
    `except Exception` swallows it."""

    def __init__(self, code: int) -> None:
        super().__init__(code)
        self.code = code


class ResolveError(Exception):
    """The engine or the model cannot be resolved. The message is the error
    line."""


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


def clean_text(text: str) -> str:
    """TEXT as $(cat file) gives it: no NUL bytes and no trailing newlines."""
    return text.replace("\0", "").rstrip("\n")


def read_text(path: Path | str) -> str:
    """The text of a file, cleaned. Bytes that are not UTF-8 survive."""
    return clean_text(Path(path).read_bytes().decode("utf-8", "surrogateescape"))


def prompt_source(
    project_dir: Path, role: str, prompt_file: Path | None
) -> Path | None:
    """The role's prompt file: PROMPT_FILE, else the local .loop/<ROLE>.md of
    the primary checkout when it exists, else None for the bundled one."""
    if prompt_file is not None:
        return prompt_file
    local = project_dir / ".loop" / ROLE_FILES[role]
    return local if local.is_file() else None


def base_prompt(project_dir: Path, role: str, prompt_file: Path | None) -> str:
    """The text of the role's prompt, from prompt_source. Checked again on
    every call."""
    source = prompt_source(project_dir, role, prompt_file)
    if source is not None:
        return read_text(source)
    return clean_text(resources.read_text(ROLE_FILES[role]))


def build_prompt(
    project_dir: Path,
    role: str,
    prompt_file: Path | None,
    overlay_file: Path | None,
    roles_block: str,
) -> str:
    """The prompt of one session: the role's prompt, the overlay when there is
    one, and the Roles and paths block, last, so that the values from
    loop.toml stay in the Project section."""
    parts = [base_prompt(project_dir, role, prompt_file)]
    if overlay_file is not None:
        parts.append(read_text(overlay_file))
    parts.append(roles_block.rstrip("\n"))
    return "\n\n".join(parts) + "\n"


def resolve_engine_model(
    role: str, role_engine: str, role_model: str, env_engine: str, env_model: str
) -> tuple[str, str]:
    """The engine and the model of the sessions. The role's model from
    loop.toml applies only on the role's own engine, so that a model of one
    engine never reaches another. Raises ResolveError."""
    engine = env_engine or role_engine
    if engine not in ENGINES:
        raise ResolveError(
            f"ERROR: LOOP_ENGINE must be claude, codex, fw, agy or freehand (got: {engine})"
        )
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


# Where a session runs, in the form of the watcher's session label:
# <harness>[@<provider>]/<model>.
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
    """The loop.session line: no spaces and no \\u escapes for characters
    above ASCII."""

    def clean(value: str) -> str:
        # Bytes that are not UTF-8 become U+FFFD.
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
    checks."""

    def __init__(
        self, role: str, project_dir: Path, prompt_file: Path | None = None
    ) -> None:
        self.role = role
        self.project_dir = project_dir
        self.prompt_file = prompt_file

    # --- startup ----------------------------------------------------------

    def startup(self) -> None:
        env = os.environ
        # loop.toml first: no check, loop or session runs on a file that is
        # not valid. load checks the whole file, and each error names its key
        # path.
        toml = config.config_path(self.project_dir)
        try:
            values = config.load(toml)
        except config.ConfigError as error:
            print(error, file=sys.stderr, flush=True)
            die(f"ERROR: {toml} is not valid; fix it, then restart the loop")
        self.values = config.shell_values(values)
        self.roles_block = config.roles_block(values)
        role_values = values[self.role]

        self.agent = role_values["name"]
        self.session_timeout = env.get("LOOP_SESSION_TIMEOUT") or "2h"
        self.effort = env.get("LOOP_EFFORT") or ""

        if self.effort not in ("", "low", "medium", "high"):
            die(f"ERROR: LOOP_EFFORT must be low, medium or high (got: {self.effort})")

        try:
            self.engine, self.model = resolve_engine_model(
                self.role,
                role_values["engine"],
                role_values["model"],
                env.get("LOOP_ENGINE") or "",
                env.get("LOOP_MODEL") or "",
            )
        except ResolveError as error:
            die(str(error))
        self.freehand_args: list[str] = []
        self.freehand_key_env = ""
        if self.engine == "freehand":
            self.freehand_args, self.freehand_key_env = freehand_provider_args(
                self.model
            )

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

        if self.prompt_file is not None and not self.prompt_file.is_file():
            die(f"ERROR: prompt file {self.prompt_file} not found or not a file")

        # The overlay defaults to project.md in the primary checkout's .loop/.
        # LOOP_OVERLAY overrides the path; LOOP_OVERLAY=none runs without one.
        overlay = env.get("LOOP_OVERLAY") or str(
            self.project_dir / ".loop" / "project.md"
        )
        self.overlay_file: Path | None = None
        if overlay != "none":
            if not os.path.isfile(overlay):
                die(
                    f"ERROR: project overlay {overlay} not found",
                    "Hint: create it, point LOOP_OVERLAY at it, or set LOOP_OVERLAY=none.",
                )
            self.overlay_file = Path(overlay)

        # LOOP_PRINT_PROMPT=1 prints the combined prompt and exits, to check
        # an overlay.
        if env.get("LOOP_PRINT_PROMPT"):
            write_out(self.prompt())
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

        self.label = harness_label(self.engine, self.model)

        self.print_startup_block()

    # The agents act as one GitHub account: ship.github_account in
    # loop.toml. The account that gh has active when the loop starts must not
    # decide it, so pin that account's token as GH_TOKEN for every session. gh
    # uses it, and so does git over HTTPS through gh's credential helper. An
    # SSH push uses the SSH key instead, so check once that the key belongs to
    # the same account. git -C reads the origin of the project, also when the
    # loop starts from another folder. Every failure stops the loop before the
    # first session. Never print the token.
    def pin_github_account(self) -> None:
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
            ["git", "-C", str(self.project_dir), "remote", "get-url", "origin"],
            stderr=subprocess.DEVNULL,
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

    # An absolute path, relative to the primary checkout when it is inside it.
    def show_path(self, path: str) -> str:
        if not path.startswith("/"):
            path = f"{logical_cwd()}/{path.removeprefix('./')}"
        primary = self.values["PRIMARY"].removesuffix("/")
        return path.removeprefix(f"{primary}/")

    # The configuration, once, after every startup check passed. Never a
    # token.
    def print_startup_block(self) -> None:
        ship = f"pr, as {self.values['GITHUB_ACCOUNT']}"
        overlay = "no overlay"
        if self.overlay_file is not None:
            overlay = self.show_path(str(self.overlay_file))
        source = prompt_source(self.project_dir, self.role, self.prompt_file)
        if source is None:
            prompt = f"bundled {ROLE_FILES[self.role]}"
        else:
            prompt = self.show_path(str(source))
        logs = "off"
        if self.stream_log:
            logs = self.show_path(self.log_dir)
        timeout = self.session_timeout if self.session_limit > 0 else "none"
        rows = [
            ("harness", self.label),
            ("ship", ship),
            ("prompt", f"{prompt} + {overlay}"),
            ("logs", logs),
            ("timeout", timeout),
            ("version", importlib.metadata.version("loop-engineering")),
        ]
        say(f"=== {self.agent} ({self.role}) ===")
        say(*(f"{name:<9}{value}" for name, value in rows))
        say("")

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

    # Append the finished session's cost to its bead. The agent cannot do
    # this: the cost arrives in the closing event, after the agent has exited.
    # The summary reads the bead and the cost back out of the log, in this
    # process. A resumed session may never claim, tag or review, so the bead
    # falls back to the one bead the agent held when the session started.
    # Every failure only warns: a missing cost note must never stop the loop.
    def record_cost(self, log: str, held: list[str]) -> None:
        try:
            from loop.watcher import summary

            result = summary.summarize(
                log, self.agent, prefix=self.values["BEAD_PREFIX"]
            )
        except Exception:  # noqa: BLE001 - the cost note must never stop the loop
            say(f"WARNING: could not read {log}; no cost note for this session")
            return
        note, bead = result.get("note"), result.get("bead")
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
                    # On a full disk the close fails again, because the
                    # buffer still holds the bytes of a failed flush.
                    if log is not None:
                        with logged(session_log):
                            log.close()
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
        # Read the prompt, the local override and the overlay again before
        # each session, so that changes take effect without a restart.
        return build_prompt(
            self.project_dir,
            self.role,
            self.prompt_file,
            self.overlay_file,
            self.roles_block,
        )

    def loop(self) -> None:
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
            # for a session whose log names no bead (see record_cost), which
            # runs only with a stream log.
            held = self.in_progress_ids() if self.stream_log else []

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
                with logged(log_dir):
                    os.makedirs(log_dir, exist_ok=True)
                session_log = f"{log_dir}/{datetime.now():%Y%m%d-%H%M%S}.jsonl"
                with logged(f"{log_dir}/current.jsonl"):
                    point_link(session_log, f"{log_dir}/current.jsonl")
                say(f"Stream log: {session_log} (tail -f {log_dir}/current.jsonl)")
                # The watcher reads this first line for the engine, the model
                # and the start time: codex exec names no model in its own
                # JSON even when -m was passed, and its events carry no
                # timestamps at all. json.dumps keeps the JSON valid whatever
                # the values hold, and the session is APPENDED below, after
                # this line.
                started = datetime.now().astimezone().strftime("%Y-%m-%dT%H:%M:%S%z")
                with logged(session_log):
                    Path(session_log).write_bytes(
                        session_line(self.engine, self.model, started)
                    )
            session_exit = self.run_session(cmd, session_log)

            if session_exit == 124:
                say(f"{self.engine} session timed out after {self.session_timeout}")
            else:
                say(f"{self.engine} exited with {session_exit}")
            if session_log:
                self.record_cost(session_log, held)
            say(f"=== {now()} === Session ended ===", "")

            pause(30)


def write_out(text: str) -> None:
    """Write TEXT to stdout as it is, bytes that are not UTF-8 included."""
    buffer = getattr(sys.stdout, "buffer", None)
    if buffer is None:
        sys.stdout.write(text)
        sys.stdout.flush()
        return
    sys.stdout.flush()
    buffer.write(text.encode("utf-8", "surrogateescape"))
    buffer.flush()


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


def log_error(path: str, error: OSError) -> None:
    print(f"{path}: {error.strerror or error}", file=sys.stderr, flush=True)


@contextmanager
def logged(path: str):
    """Print an OSError of the block, with PATH, and go on."""
    try:
        yield
    except OSError as error:
        log_error(path, error)


def clean_environment() -> None:
    """uv run sets VIRTUAL_ENV, UV and UV_RUN_RECURSION_DEPTH, and puts
    $VIRTUAL_ENV/bin first on PATH. Remove them, so that a python or uv run
    in a session does not find the environment of the harness. A VIRTUAL_ENV
    that the user set before the start is lost."""
    env = os.environ
    venv = env.pop("VIRTUAL_ENV", None)
    env.pop("UV", None)
    env.pop("UV_RUN_RECURSION_DEPTH", None)
    if venv and "PATH" in env:
        first, sep, rest = env["PATH"].partition(":")
        if first == f"{venv}/bin":
            env["PATH"] = rest if sep else ""


def project_dir_of(project: str | None) -> Path:
    """The primary checkout: DIR when it holds .loop/loop.toml, else the
    primary checkout of the repository around DIR, or around the current
    directory without --project. Raises FileNotFoundError."""
    if project is None:
        return config.find_project_dir()
    path = Path(project).resolve()
    if (path / ".loop" / "loop.toml").is_file():
        return path
    return config.find_project_dir(path)


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="loop run", description="Run the coder or reviewer agent loop."
    )
    parser.add_argument("role", choices=tuple(ROLE_FILES))
    parser.add_argument(
        "--project", metavar="DIR", help="the primary checkout (default: found by git)"
    )
    parser.add_argument(
        "--prompt", metavar="FILE", type=Path, help="the prompt file to use"
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    global STOP_CODE, DEFER_SIGNALS
    STOP_CODE = None
    DEFER_SIGNALS = False
    args = parse_args(argv)
    previous = {signum: signal.getsignal(signum) for signum in EXIT_CODES}
    exit_traps()
    try:
        clean_environment()
        for stream in (sys.stdout, sys.stderr):
            reconfigure = getattr(stream, "reconfigure", None)
            if reconfigure is not None:
                reconfigure(errors="surrogateescape")
        try:
            project_dir = project_dir_of(args.project)
        except FileNotFoundError as error:
            die(f"ERROR: {error}")
        loop = Loop(args.role, project_dir, args.prompt)
        loop.startup()
        loop.loop()
    except LoopExit as stop:
        return stop.code
    except SystemExit as stop:
        return stop.code if isinstance(stop.code, int) else 1
    finally:
        for signum, handler in previous.items():
            if handler is not None:
                signal.signal(signum, handler)
    return 0
