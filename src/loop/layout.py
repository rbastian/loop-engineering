"""Open the loop and watcher panes in Rex, or print their commands.

  loop layout [PROJECT_DIR]

The loop tab holds both loops and their queues; the caller's tab gets both
watchers and the beads list:

  loop tab:      coder queue (1/3) | reviewer queue (1/3)          (top)
                 coder loop (2/3)  | reviewer loop (2/3)           (bottom)
  caller's tab:  coder watcher (1/2) | reviewer watcher (1/2)      (top third)
                 calling pane (2/3)  | Beads (1/3)                 (bottom two thirds)

The agent names, the worktrees and the bead prefix come from .loop/loop.toml.
CODER_ENGINE, CODER_MODEL, REVIEWER_ENGINE and REVIEWER_MODEL in the
environment override the engines and the models for one start. A model in
loop.toml belongs to the engine in loop.toml, so an engine override does not
take it. On claude the model defaults to claude-opus-5-5 for the coder and
claude-sonnet-5-5 for the reviewer; fw and freehand need a model.

When project.harness_version is set, every pane runs
`uvx --from git+<repo>@<version> loop ...` (LOOP_REPO_URL overrides the
repository); otherwise it runs `loop ...` (LOOP_BIN overrides the command).

A non-empty REX_BLOCK selects Rex. Outside Rex, the command runs the same
checks, prints the commands of each terminal in the order to start them, and
exits 0. It refuses to run while a loop of the project runs on this computer,
and while a tab or pane of this layout exists.
"""

import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path

from loop import config

ENGINES = config.ALLOWED["coder.engine"]
CLAUDE_DEFAULTS = {"coder": "claude-opus-5-5", "reviewer": "claude-sonnet-5-5"}
VALID_MODEL = re.compile(r"^[][A-Za-z0-9._:/@-]*$")
DEFAULT_REPO = "https://github.com/rbastian/loop-engineering"

# The CLI of each engine that must be on PATH, with the hint of its error.
ENGINE_BINARIES = {
    "codex": "is not installed",
    "agy": "is not installed",
    "fw": "is not on PATH (usually ~/.local/bin/fw)",
    "freehand": "is not on PATH",
}

# The beads list redraws only when it changes. bd list takes about 0.6 s, so a
# loop that clears first leaves the pane blank on every cycle. bd turns color
# off when it writes into a command substitution, so CLICOLOR_FORCE=1 keeps the
# colors. It is set on the bd call only, not for the whole pane shell.
BEADS_LOOP = (
    "clear; prev=; while true; do out=$(CLICOLOR_FORCE=1 bd list --status "
    'open,blocked,in_progress 2>&1); if [ "$out" != "$prev" ]; then clear; '
    'date "+updated %H:%M:%S"; printf "%s\\n" "$out"; prev=$out; fi; sleep 5; done'
)


class LayoutError(Exception):
    """A check failed. The message is the ERROR line for stderr."""


# --- engines and models -----------------------------------------------------


def pick_engine(
    role: str, values: dict, env: Mapping[str, str], which=shutil.which
) -> tuple[str, str]:
    """The engine and the model of ROLE (coder or reviewer) for this start."""
    upper = role.upper()
    engine_var, model_var = f"{upper}_ENGINE", f"{upper}_MODEL"
    file_engine, file_model = values[role]["engine"], values[role]["model"]
    engine = env.get(engine_var) or file_engine
    model = env.get(model_var) or ""
    if not model and engine == file_engine:
        model = file_model
    if engine not in ENGINES:
        raise LayoutError(
            f"ERROR: {engine_var} must be one of: {' '.join(ENGINES)} (got: {engine})"
        )
    if not VALID_MODEL.match(model):
        raise LayoutError(
            f"ERROR: {model_var} must be letters, digits and . _ : / @ - [ ] "
            f"(got: {model})"
        )
    if engine == "fw" and not model:
        raise LayoutError(
            f"ERROR: {engine_var}=fw needs {model_var}, "
            "for example deepseek-flash-latest[1m]"
        )
    if engine == "freehand" and not model:
        raise LayoutError(
            f"ERROR: {engine_var}=freehand needs {model_var}, "
            "for example claude-opus-5-5"
        )
    if engine == "claude":
        model = model or CLAUDE_DEFAULTS[role]
    elif which(engine) is None:
        raise LayoutError(
            f"ERROR: {engine_var}={engine}, but {engine} {ENGINE_BINARIES[engine]}"
        )
    return engine, model


# --- running loops ----------------------------------------------------------


def _is_python(word: str) -> bool:
    return os.path.basename(word).lower().startswith("python")


def is_loop_command(args: str) -> bool:
    """Whether ARGS, one ps command line, is a loop run or a legacy loop."""
    words = args.split()
    if not words:
        return False
    first, rest = words[0], words[1:]
    base = os.path.basename(first)
    if base == "loop":
        return rest[:1] == ["run"]
    if _is_python(first):
        if rest[:1] and rest[0].endswith("/.loop/run.py"):
            return True
        if rest[:3] == ["-m", "loop", "run"]:
            return True
        return len(rest) >= 2 and rest[0].endswith("/loop") and rest[1] == "run"
    script = rest[0] if base in ("bash", "sh", "-bash", "-sh") and rest else first
    return script == "run.sh" or script.endswith("/run.sh")


def _tokens(args: str) -> set[str]:
    tokens = set(args.split())
    try:
        tokens.update(shlex.split(args))
    except ValueError:
        pass
    return tokens


def _under(path: str, roots: set[str]) -> bool:
    return any(path == root or path.startswith(f"{root}/") for root in roots)


def parse_ps(text: str) -> list[tuple[int, str]]:
    """The (PID, ARGS) pairs of `ps -Ao pid=,args=` output."""
    pairs = []
    for line in text.splitlines():
        pid, _, args = line.strip().partition(" ")
        if pid.isdigit():
            pairs.append((int(pid), args.strip()))
    return pairs


def parse_lsof(text: str) -> dict[int, str]:
    """PID -> working directory from `lsof -a -d cwd -Fpn` output."""
    cwds, pid = {}, None
    for line in text.splitlines():
        if line.startswith("p") and line[1:].isdigit():
            pid = int(line[1:])
        elif line.startswith("n") and pid is not None:
            cwds[pid] = line[1:]
    return cwds


def parse_worktrees(text: str) -> list[str]:
    """The paths of `git worktree list --porcelain` output."""
    prefix = "worktree "
    return [
        line[len(prefix) :] for line in text.splitlines() if line.startswith(prefix)
    ]


def _run_text(argv: list[str]) -> str:
    try:
        result = subprocess.run(argv, capture_output=True, text=True, check=False)
    except OSError:
        return ""
    return result.stdout if result.returncode == 0 else ""


def _process_cwds(pids: list[int]) -> dict[int, str]:
    if Path("/proc/self").is_dir():
        cwds = {}
        for pid in pids:
            try:
                cwds[pid] = os.readlink(f"/proc/{pid}/cwd")
            except OSError:
                pass
        return cwds
    return parse_lsof(
        _run_text(["lsof", "-a", "-d", "cwd", "-Fpn", "-p", ",".join(map(str, pids))])
    )


def _worktrees(project: Path) -> list[str]:
    return parse_worktrees(
        _run_text(["git", "-C", str(project), "worktree", "list", "--porcelain"])
    )


def find_running_loops(
    project: Path,
    *,
    ps_text: str | None = None,
    cwds: Mapping[int, str] | None = None,
    trees: list[str] | None = None,
    own_pid: int | None = None,
) -> list[str]:
    """One line for each loop of PROJECT that runs on this computer.

    A loop is `loop run` (bare, through python, or python -m loop) or a legacy
    .loop/run.py or run.sh. It belongs to PROJECT when one of its arguments is
    PROJECT or a path under it, or when its working directory is in a worktree
    of PROJECT. A sibling path that only shares a prefix never counts. The
    keyword arguments replace ps, lsof or /proc, and git for the tests.
    """
    own_pid = os.getpid() if own_pid is None else own_pid
    if ps_text is None:
        ps_text = _run_text(["ps", "-Ao", "pid=,args="])
    roots = {str(project), os.path.realpath(project)}
    lines, candidates = [], []
    for pid, args in parse_ps(ps_text):
        if pid == own_pid or not is_loop_command(args):
            continue
        if any(_under(token, roots) for token in _tokens(args)):
            lines.append(f"  PID {pid}: {args}")
        else:
            candidates.append((pid, args))
    if not candidates:
        return lines
    if cwds is None:
        cwds = _process_cwds([pid for pid, _ in candidates])
    if trees is None:
        trees = _worktrees(project)
    tree_roots = {t for tree in trees for t in (tree, os.path.realpath(tree))}
    for pid, args in candidates:
        cwd = cwds.get(pid)
        if cwd and _under(cwd, tree_roots):
            lines.append(f"  PID {pid} in {cwd}: {args}")
    return lines


# --- pane commands ----------------------------------------------------------


def launcher_prefix(values: dict, env: Mapping[str, str] | None = None) -> list[str]:
    """The words that start every loop subcommand in a pane."""
    env = env or {}
    version = values["project"]["harness_version"]
    if version:
        repo = env.get("LOOP_REPO_URL") or DEFAULT_REPO
        url = repo if repo.startswith("git+") else f"git+{repo}"
        return ["uvx", "--from", f"{url}@{version}", "loop"]
    return [env.get("LOOP_BIN") or "loop"]


def log_dir(project: Path, agent: str) -> str:
    """The per-project session log directory of AGENT."""
    return f"/tmp/{project.name}-{agent.lower()}-sessions"


def pane_commands(
    project: Path,
    values: dict,
    engines: Mapping[str, tuple[str, str]],
    env: Mapping[str, str] | None = None,
) -> list[tuple[str, str, str]]:
    """(heading, working directory, command) of each pane, in start order:
    the watchers, Beads, the queues, then the loops. Each pane's shell parses
    its command, so every value is quoted and every VAR= stays bare."""
    q = shlex.quote
    loop = " ".join(q(word) for word in launcher_prefix(values, env))
    prefix = values["project"]["bead_prefix"]
    names = {role: values[role]["name"] for role in ("coder", "reviewer")}
    panes = []
    for agent in names.values():
        log = q(log_dir(project, agent))
        watch = f"{loop} watch --agent {q(agent)} --prefix {q(prefix)} --tui"
        panes.append((f"{agent} watcher", str(project), f"LOOP_LOG_DIR={log} {watch}"))
    panes.append(("Beads", str(project), BEADS_LOOP))
    for agent in names.values():
        panes.append(
            (f"{agent} queue", str(project), f"{loop} queue --watch {q(agent)}")
        )
    for role, agent in names.items():
        engine, model = engines[role]
        assigns = (
            f"LOOP_ENGINE={q(engine)} LOOP_MODEL={q(model)} LOOP_STREAM_LOG=1 "
            f"LOOP_SHOW_BEAD=1 LOOP_LOG_DIR={q(log_dir(project, agent))}"
        )
        run = f"{loop} run {role} --project {q(str(project))}"
        panes.append((agent, values[role]["worktree"], f"{assigns} {run}"))
    return panes


def print_blocks(panes: list[tuple[str, str, str]]) -> None:
    print("No terminal manager found (REX_BLOCK is empty).")
    print("Open a new terminal for each block below, in this order, and paste the")
    print("lines under its heading.")
    print()
    for heading, cwd, command in panes:
        print(f"==> {heading}\ncd {shlex.quote(cwd)}\n{command}\n")


# --- Rex --------------------------------------------------------------------


class Rex:
    """The rex calls of the layout. Every call selects the caller's session."""

    def __init__(self, caller: str):
        self.caller = caller

    @staticmethod
    def _split_command(args: tuple[str, ...]) -> tuple[list[str], list[str]]:
        """The command words (`window ls`, `split`) and the rest of ARGS."""
        n = 2 if args[0] in ("window", "block") else 1
        return list(args[:n]), list(args[n:])

    def call(self, *args: str) -> str:
        command, rest = self._split_command(args)
        argv = ["rex", *command, "-s", self.caller, *rest]
        try:
            result = subprocess.run(argv, capture_output=True, text=True, check=False)
        except OSError as error:
            raise LayoutError(f"ERROR: rex failed to start: {error}") from None
        if result.returncode != 0:
            detail = result.stderr.strip() or f"exit {result.returncode}"
            raise LayoutError(f"ERROR: rex {' '.join(command)} failed: {detail}")
        return result.stdout

    def json(self, *args: str) -> dict:
        text = self.call(*args)
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            data = None
        if not isinstance(data, dict):
            command = " ".join(self._split_command(args)[0])
            raise LayoutError(f"ERROR: rex {command} returned malformed JSON")
        return data

    def new_pane(self, what: str, *args: str) -> str:
        ids = self.json(*args).get("block_ids")
        if not isinstance(ids, list) or not ids or not ids[0]:
            raise LayoutError(f"ERROR: rex returned no pane ID for {what}")
        return str(ids[0])

    def items(self, kind: str) -> list[dict]:
        data = self.json(kind, "ls", "--json", "--short=false")
        items = data.get(f"{kind}s", [])
        if not isinstance(items, list):
            raise LayoutError(f"ERROR: rex {kind} ls returned malformed JSON")
        return [item for item in items if isinstance(item, dict)]

    def refuse_existing(self, label: str) -> None:
        if any(w.get("label") == label for w in self.items("window")):
            raise LayoutError(
                f"ERROR: a window named '{label}' already exists in this session; "
                "close it first"
            )
        blocks = self.items("block")
        window = next(
            (b.get("window_id") for b in blocks if b.get("block_id") == self.caller),
            None,
        )
        if window is not None:
            for block in blocks:
                name = block.get("label") or ""
                if block.get("window_id") == window and (
                    name.endswith(" watcher") or name == "Beads"
                ):
                    raise LayoutError(
                        "ERROR: this window already has watcher or Beads panes; "
                        "close them first"
                    )
        for block in blocks:
            name = block.get("label") or ""
            if name.endswith(" queue"):
                raise LayoutError(
                    f"ERROR: a pane named '{name}' already exists in this session; "
                    "close it first"
                )

    def new_tab(self, label: str, cwd: str, pane: str) -> str:
        block = self.new_pane(
            f"the window '{label}'",
            "window", "new", "--focus=false", "--cwd", cwd, "--json", label,
        )  # fmt: skip
        self.call("block", "rename", block, pane)
        return block

    def split(self, anchor: str, side: str, ratio: int, cwd: str, label: str) -> str:
        return self.new_pane(
            f"the split of {anchor}",
            "split", "-b", anchor, f"--split={side}", "--ratio", str(ratio),
            "--cwd", cwd, "--label", label, "--focus=false", "--json",
        )  # fmt: skip

    def send(self, pane: str, command: str) -> None:
        self.call("send", "-b", pane, "--submit", command)

    def focus_caller(self) -> None:
        self.call("focus", self.caller)


def open_rex(
    caller: str,
    project: Path,
    values: dict,
    engines: Mapping[str, tuple[str, str]],
    panes: list[tuple[str, str, str]],
) -> None:
    rex = Rex(caller)
    label = f"{project.name} loop"
    rex.refuse_existing(label)
    coder, reviewer = values["coder"]["name"], values["reviewer"]["name"]
    # Loops: a tab of their own, side by side.
    coder_pane = rex.new_tab(label, values["coder"]["worktree"], coder)
    reviewer_pane = rex.split(
        coder_pane, "right", 50, values["reviewer"]["worktree"], reviewer
    )
    # Queues: the top third, above each loop, in the primary checkout.
    coder_queue = rex.split(coder_pane, "above", 33, str(project), f"{coder} queue")
    reviewer_queue = rex.split(
        reviewer_pane, "above", 33, str(project), f"{reviewer} queue"
    )
    # Watchers: the top third of the caller's tab, half each.
    coder_watch = rex.split(caller, "above", 33, str(project), f"{coder} watcher")
    reviewer_watch = rex.split(
        coder_watch, "right", 50, str(project), f"{reviewer} watcher"
    )
    rex.focus_caller()
    # Beads: the right third of the bottom area, beside the calling pane.
    beads = rex.split(caller, "right", 33, str(project), "Beads")
    # Watchers first: they wait for current.jsonl, so nothing is missed.
    targets = [
        coder_watch,
        reviewer_watch,
        beads,
        coder_queue,
        reviewer_queue,
        coder_pane,
        reviewer_pane,
    ]
    for pane, (_, _, command) in zip(targets, panes, strict=True):
        rex.send(pane, command)
    print(f"opened tab '{label}'")
    print(f"  {coder} queue: {coder_queue}   {reviewer} queue: {reviewer_queue}")
    print(
        f"  {coder}: {coder_pane} ({engines['coder'][0]})   "
        f"{reviewer}: {reviewer_pane} ({engines['reviewer'][0]})"
    )
    print("watchers in this tab")
    print(
        f"  {coder} watcher: {coder_watch}   {reviewer} watcher: {reviewer_watch}   "
        f"Beads: {beads}"
    )


# --- main -------------------------------------------------------------------


def resolve_project(project_dir: str | None) -> Path:
    if project_dir is not None:
        path = Path(project_dir).resolve()
        if not path.is_dir() or not path.name:
            raise LayoutError(f"ERROR: not a project directory: {project_dir}")
        return path
    cwd = Path.cwd()
    if (cwd / ".loop" / "loop.toml").is_file():
        return cwd.resolve()
    try:
        return config.find_project_dir()
    except FileNotFoundError as error:
        raise LayoutError(f"ERROR: {error}") from None


def layout(project_dir: str | None, env: Mapping[str, str]) -> None:
    project = resolve_project(project_dir)
    try:
        values = config.load(project / ".loop" / "loop.toml")
    except config.ConfigError as error:
        raise LayoutError(str(error)) from None
    engines = {role: pick_engine(role, values, env) for role in ("coder", "reviewer")}
    for role in ("coder", "reviewer"):
        tree = values[role]["worktree"]
        if not os.path.lexists(os.path.join(tree, ".git")):
            raise LayoutError(f"ERROR: {tree} missing; create the worktrees first")
    running = find_running_loops(project)
    if running:
        header = "ERROR: loops of this project are running; stop them first:"
        raise LayoutError("\n".join([header, *running]))
    panes = pane_commands(project, values, engines, env)
    caller = (env.get("REX_BLOCK") or "").strip()
    if not caller:
        print_blocks(panes)
        return
    open_rex(caller, project, values, engines, panes)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="loop layout",
        description="Open the loop and watcher panes in Rex, or print their commands.",
    )
    parser.add_argument(
        "project_dir",
        nargs="?",
        help="the primary checkout (default: the current directory or git's)",
    )
    args = parser.parse_args(argv)
    try:
        layout(args.project_dir, os.environ)
    except LayoutError as error:
        print(error, file=sys.stderr)
        return 1
    return 0
