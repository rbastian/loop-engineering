"""Write .loop/loop.toml and a fake uv for the tests of the scripts that read it.

run.sh, layout.sh, worktrees.sh, bootstrap.sh and update.sh read loop.toml
through `uv run --quiet .../config.py`. The tests put a fake uv first on PATH.
It runs config.py and run.py with the Python that runs pytest, so that no test
needs the real uv, and passes every other script to a body that the test
chooses.
"""

import importlib.util
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).parents[2]
RUN_SH = ROOT / "loop/run.sh"
RUN_PY = ROOT / "loop/run.py"
CONFIG_PY = ROOT / "loop/config.py"

_spec = importlib.util.spec_from_file_location("loop_config", CONFIG_PY)
config = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(config)

# A valid file. run.sh pins ship.github_account with gh, so a test of run.sh
# puts a fake gh on PATH with write_gh. Each value is "table.key": value. A value of None
# leaves the key out.
DEFAULTS = {
    "project.primary": "/tmp/primary",
    "project.bead_prefix": "lpe",
    "project.human": "Rob",
    "ship.github_account": "tester",
    "coder.name": "Ralph",
    "coder.worktree": "/tmp/primary-ralph",
    "reviewer.name": "Alice",
    "reviewer.worktree": "/tmp/primary-alice",
}


def values_of(lines: list[str]) -> dict[str, str]:
    """The key path values of KEY=value lines, for example CODER_MODEL=x."""
    pairs = (line.split("=", 1) for line in lines)
    return {config.SHELL_NAMES[key]: value for key, value in pairs}


def toml_text(values: dict[str, str | None] | None = None) -> str:
    """The text of a loop.toml: DEFAULTS with VALUES on top."""
    merged = {**DEFAULTS, **(values or {})}
    tables: dict[str, list[str]] = {}
    for path, value in merged.items():
        table, key = path.split(".")
        lines = tables.setdefault(table, [])
        if value is not None:
            # A JSON string is a valid TOML basic string.
            lines.append(f"{key} = {json.dumps(value)}")
    return "\n".join(
        f"[{t}]\n" + "\n".join(lines) + "\n" for t, lines in tables.items()
    )


def write_loop_toml(path: Path, values: dict[str, str | None] | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(toml_text(values))
    return path


def install_run_sh(harness: Path, values: dict[str, str | None] | None = None) -> Path:
    """Copy run.sh, run.py and config.py into HARNESS, write loop.toml beside
    them, and return the path of the copied run.sh."""
    harness.mkdir(parents=True, exist_ok=True)
    shutil.copy(RUN_SH, harness / "run.sh")
    shutil.copy(RUN_PY, harness / "run.py")
    shutil.copy(CONFIG_PY, harness / "config.py")
    write_loop_toml(harness / "loop.toml", values)
    return harness / "run.sh"


def uv_body(other: str = "exit 1\n") -> str:
    """The body of a fake uv. OTHER runs every script but config.py and
    run.py, with the script and its arguments in $@. By default every other
    script fails.

    For run.py, the fake sets VIRTUAL_ENV, UV and UV_RUN_RECURSION_DEPTH and
    puts $VIRTUAL_ENV/bin first on PATH, as the real uv run does."""
    return (
        '[ "$1" = run ] && shift\n'
        '[ "$1" = --quiet ] && shift\n'
        'case "$1" in\n'
        "  *run.py)\n"
        '    export VIRTUAL_ENV="${TMPDIR:-/tmp}/fake-uv-env" UV="$0" UV_RUN_RECURSION_DEPTH=1\n'
        '    export PATH="$VIRTUAL_ENV/bin:$PATH"\n'
        f'    exec "{sys.executable}" "$@" ;;\n'
        f'  *config.py) exec "{sys.executable}" "$@" ;;\n'
        "esac\n" + other
    )


def write_exe(path: Path, body: str) -> None:
    path.write_text("#!/bin/bash\n" + body)
    path.chmod(0o755)


def write_uv(bin_dir: Path, other: str = "exit 1\n") -> Path:
    bin_dir.mkdir(parents=True, exist_ok=True)
    write_exe(bin_dir / "uv", uv_body(other))
    return bin_dir / "uv"


def write_gh(bin_dir: Path, token: str = "gho_stubtoken") -> Path:
    """A fake gh whose every call prints TOKEN, for run.sh's gh auth token."""
    bin_dir.mkdir(parents=True, exist_ok=True)
    write_exe(bin_dir / "gh", f"echo {token}\n")
    return bin_dir / "gh"
