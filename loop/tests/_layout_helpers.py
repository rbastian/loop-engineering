"""Run layout.sh with a fake herdr or a fake rex and inspect its pane operations.

No test calls the real herdr or rex, and no test sees the real processes of
this computer: a fake ps and a fake lsof come first on PATH (lpe-g81).
"""

import json
import re
import shlex
import shutil
import subprocess
from itertools import takewhile
from pathlib import Path

from _loop_toml import values_of, write_loop_toml, write_uv

LAYOUT = Path(__file__).parents[2] / "skills/dev-env-setup/scripts/layout.sh"

FAKE_HERDR = """#!/bin/bash
record() {
  printf '%s' "$1" >>"$HERDR_OPS_LOG"
  shift
  printf '\\t%s' "$@" >>"$HERDR_OPS_LOG"
  printf '\\n' >>"$HERDR_OPS_LOG"
}
case "$1 $2" in
  "tab list") cat "$HERDR_TABS" ;;
  "pane list") cat "$HERDR_PANES" ;;
  "tab create")
    record tab create
    if [ "${FAKE_NO_ID:-}" = window ]; then
      echo '{"result":{}}'
    else
      echo '{"result":{"root_pane":{"pane_id":"p0"}}}'
    fi
    ;;
  "pane split")
    n=$(cat "$HERDR_LOG.n" 2>/dev/null || echo 0); n=$((n + 1)); echo "$n" >"$HERDR_LOG.n"
    record split "$3" "$5" "$7" "$9"
    if [ "${FAKE_NO_ID:-}" = split ]; then
      echo '{"result":{"pane":{}}}'
    else
      echo "{\\"result\\":{\\"pane\\":{\\"pane_id\\":\\"p$n\\"}}}"
    fi
    ;;
  "pane swap") record swap "$4" "$6" ;;
  "pane focus") record focus "$3" "$4" "$5" "$6" ;;
  "pane rename") record rename "$3" "$4" ;;
  "pane run")
    printf '%s\\n' "$4" >>"$HERDR_LOG"
    record run "$3" "$4"
    ;;
esac
"""

# The fake rex records each call as its arguments, one tab-separated line.
FAKE_REX = """#!/bin/bash
(IFS=$'\\t'; printf '%s\\n' "$*") >>"$REX_OPS_LOG"
case "$1 $2" in
  "window ls") cat "$REX_WINDOWS"; exit ;;
  "block ls") cat "$REX_BLOCKS"; exit ;;
  "window new")
    if [ "${FAKE_NO_ID:-}" = window ]; then echo '{"block_ids":[]}'; else echo '{"window_id":"w-loop","block_ids":["b0"]}'; fi
    exit
    ;;
esac
case "$1" in
  split)
    n=$(cat "$HERDR_LOG.n" 2>/dev/null || echo 0); n=$((n + 1)); echo "$n" >"$HERDR_LOG.n"
    if [ "${FAKE_NO_ID:-}" = split ]; then echo '{"block_ids":[]}'; else echo "{\\"block_ids\\":[\\"b$n\\"]}"; fi
    ;;
  send) for text; do :; done; printf '%s\\n' "$text" >>"$HERDR_LOG" ;;
esac
"""

FAKE_PS = '#!/bin/bash\ncat "$FAKE_PS_OUT"\n'
FAKE_LSOF = '#!/bin/bash\ncat "$FAKE_LSOF_OUT"\n'

BASE_LINES = [
    "CODER=Bob",
    "REVIEWER=Carol",
    "BEAD_PREFIX=demo",
]

# The heading of each block that layout.sh prints when no terminal manager runs.
HEADING = "==> "


def write_tool(bin_dir: Path, name: str, text: str) -> None:
    tool = bin_dir / name
    tool.write_text(text)
    tool.chmod(0o755)


def operation_records(tmp_path: Path) -> list[list[str]]:
    """The herdr operations, one list of words each."""
    log = tmp_path / "herdr-ops.log"
    if not log.exists():
        return []
    return [line.split("\t") for line in log.read_text().splitlines()]


def rex_records(tmp_path: Path) -> list[list[str]]:
    """The arguments of each rex call."""
    log = tmp_path / "rex-ops.log"
    if not log.exists():
        return []
    return [line.split("\t") for line in log.read_text().splitlines()]


def rex_options(args: list[str]) -> tuple[list[str], dict[str, str]]:
    """The positional words and the options of one rex call."""
    words, options, i = [], {}, 0
    while i < len(args):
        arg = args[i]
        if arg.startswith("--") and "=" in arg:
            key, value = arg[2:].split("=", 1)
            options[key] = value
        elif arg in ("--json", "--submit"):
            options[arg[2:]] = ""
        elif arg.startswith("-"):
            options[arg.lstrip("-")] = args[i + 1]
            i += 1
        else:
            words.append(arg)
        i += 1
    return words, options


def printed_blocks(stdout: str) -> dict[str, list[str]]:
    """The lines of each block that layout.sh prints, by heading."""
    blocks, lines = {}, None
    for line in stdout.splitlines():
        if line.startswith(HEADING):
            lines = blocks.setdefault(line[len(HEADING) :], [])
        elif lines is not None and line:
            lines.append(line)
    return blocks


def pane_commands(tmp_path: Path, result: subprocess.CompletedProcess) -> list[str]:
    """The command of each pane, in the order layout.sh starts them. Without a
    terminal manager, the commands are the last line of each printed block."""
    log = tmp_path / "herdr.log"
    if log.exists():
        return log.read_text().splitlines()
    return [lines[-1] for lines in printed_blocks(result.stdout).values()]


def run_layout(
    tmp_path: Path,
    lines: list[str],
    env: dict[str, str] | None = None,
    *,
    fw: bool = True,
    codex: bool = True,
    agy: bool = True,
    freehand: bool = True,
    panes: list[dict] | None = None,
    tabs: list[dict] | None = None,
    mode: str = "herdr",
    rex_windows: list[dict] | None = None,
    rex_blocks: list[dict] | None = None,
    ps: list[str] | None = None,
    lsof: str = "",
    project_name: str = "proj",
) -> tuple[subprocess.CompletedProcess, dict[str, dict[str, str]]]:
    """Run layout.sh and return the result and run.sh variables per agent.

    LINES are KEY=value lines, for example CODER_ENGINE=fw. They go into
    .loop/loop.toml on top of the base values. MODE is herdr, rex, both (Herdr
    inside a Rex pane) or none. PS is the output of the fake ps, one
    "PID ARGS" line each."""
    project = tmp_path / project_name
    (project / ".loop").mkdir(parents=True)
    trees = {}
    for agent in ("bob", "carol"):
        tree = tmp_path / f"{project_name}-{agent}"
        tree.mkdir()
        (tree / ".git").write_text("gitdir: x\n")
        trees[agent] = tree
    overlay = BASE_LINES + [
        f"CODER_WORKTREE={trees['bob']}",
        f"REVIEWER_WORKTREE={trees['carol']}",
        *lines,
    ]
    write_loop_toml(
        project / ".loop/loop.toml",
        {"project.primary": str(project), **values_of(overlay)},
    )

    bin_dir = tmp_path / "bin"
    write_uv(bin_dir)
    write_tool(bin_dir, "herdr", FAKE_HERDR)
    write_tool(bin_dir, "rex", FAKE_REX)
    write_tool(bin_dir, "ps", FAKE_PS)
    write_tool(bin_dir, "lsof", FAKE_LSOF)
    (bin_dir / "jq").symlink_to(shutil.which("jq"))
    for name, present in (
        ("fw", fw),
        ("codex", codex),
        ("agy", agy),
        ("freehand", freehand),
    ):
        if present:
            write_tool(bin_dir, name, "#!/bin/sh\n")

    def write_json(name: str, value: dict) -> str:
        path = tmp_path / name
        path.write_text(json.dumps(value))
        return str(path)

    ps_out = tmp_path / "ps.out"
    ps_out.write_text("".join(f"{line}\n" for line in ps or []))
    lsof_out = tmp_path / "lsof.out"
    lsof_out.write_text(lsof)
    caller_blocks = [{"block_id": "caller", "label": "shell", "window_id": "wc"}]
    full_env = {
        "PATH": f"{bin_dir}:/usr/bin:/bin",
        "HOME": str(tmp_path),
        "HERDR_LOG": str(tmp_path / "herdr.log"),
        "HERDR_OPS_LOG": str(tmp_path / "herdr-ops.log"),
        "HERDR_PANES": write_json("panes.json", {"result": {"panes": panes or []}}),
        "HERDR_TABS": write_json("tabs.json", {"result": {"tabs": tabs or []}}),
        "REX_OPS_LOG": str(tmp_path / "rex-ops.log"),
        "REX_WINDOWS": write_json("windows.json", {"windows": rex_windows or []}),
        "REX_BLOCKS": write_json(
            "blocks.json", {"blocks": caller_blocks + (rex_blocks or [])}
        ),
        "FAKE_PS_OUT": str(ps_out),
        "FAKE_LSOF_OUT": str(lsof_out),
    }
    if mode in ("herdr", "both"):
        full_env.update(
            HERDR_ENV="1",
            HERDR_WORKSPACE_ID="w1",
            HERDR_TAB_ID="t1",
            HERDR_PANE_ID="caller",
        )
    if mode in ("rex", "both"):
        full_env["REX_BLOCK"] = "caller"
    full_env.update(env or {})
    result = subprocess.run(
        ["bash", str(LAYOUT), str(project)],
        env=full_env,
        capture_output=True,
        text=True,
        check=False,
    )
    commands = {}
    for command in pane_commands(tmp_path, result):
        words = shlex.split(command)
        if not words[-1].endswith(("CODER.md", "REVIEWER.md")):
            continue
        prefix = takewhile(lambda w: re.match(r"\w+=", w), words)
        assigns = dict(w.split("=", 1) for w in prefix)
        role = "coder" if words[-1].endswith("CODER.md") else "reviewer"
        commands[role] = assigns
    return result, commands
