"""Read and check .loop/loop.toml, the local configuration of the loop.

loop.toml holds the facts that differ between machines: the paths, the agent
names, the engines and models, and the GitHub account. This script is the one
reader of the file. Every subcommand checks the whole file first, prints every
error with its key path, and exits 1 if the file is not valid.

  loop config [--file PATH] check        exit 0 and print nothing if valid
  loop config [--file PATH] get T.KEY    print one value, defaults applied
  loop config [--file PATH] export       print KEY='value' lines for bash eval
  loop config [--file PATH] roles        print the Roles and paths prompt block

By default it reads .loop/loop.toml in the primary checkout of the git
repository around the current directory, from the primary checkout or from
any of its worktrees. Python callers use load(), which returns the values with
defaults applied, or raises ConfigError with the list of error lines.
"""

import argparse
import os
import subprocess
import sys
import tomllib
from pathlib import Path

REQUIRED = object()

# The keys of [coder] and [reviewer]. Only their allowed engines differ.
ROLE = {"name": REQUIRED, "engine": "claude", "model": "", "worktree": REQUIRED}

# table -> key -> default (REQUIRED for a required key).
SCHEMA = {
    "project": {
        "primary": REQUIRED,
        "bead_prefix": REQUIRED,
        "human": REQUIRED,
        # The loop version that uvx pins for this project. Empty: the newest.
        "harness_version": "",
    },
    "ship": {"github_account": REQUIRED},
    "coder": ROLE,
    "reviewer": ROLE,
}

ALLOWED = {
    "coder.engine": ("claude", "codex", "fw", "agy", "freehand"),
    "reviewer.engine": ("claude", "codex", "fw", "agy", "freehand"),
}

PATHS = ("project.primary", "coder.worktree", "reviewer.worktree")

# Each pair of paths that must differ: the key that the error names first.
DIFFERENT_PATHS = (
    ("coder.worktree", "project.primary"),
    ("reviewer.worktree", "project.primary"),
    ("reviewer.worktree", "coder.worktree"),
)

NAMES = (
    "project.bead_prefix",
    "project.human",
    "ship.github_account",
    "coder.name",
    "reviewer.name",
)

# The shell names that export and roles print, in order, with their key paths.
SHELL_NAMES = {
    "PRIMARY": "project.primary",
    "BEAD_PREFIX": "project.bead_prefix",
    "HUMAN": "project.human",
    "GITHUB_ACCOUNT": "ship.github_account",
    "CODER": "coder.name",
    "CODER_ENGINE": "coder.engine",
    "CODER_MODEL": "coder.model",
    "CODER_WORKTREE": "coder.worktree",
    "REVIEWER": "reviewer.name",
    "REVIEWER_ENGINE": "reviewer.engine",
    "REVIEWER_MODEL": "reviewer.model",
    "REVIEWER_WORKTREE": "reviewer.worktree",
}


class ConfigError(Exception):
    """loop.toml is not valid. errors holds one line per problem."""

    def __init__(self, errors: list[str]) -> None:
        super().__init__("\n".join(errors))
        self.errors = errors


def _one_of(values: tuple[str, ...]) -> str:
    return ", ".join(values[:-1]) + " or " + values[-1]


def _check_value(path: str, value: object) -> str | None:
    """The problem with one value on its own, or None."""
    if not isinstance(value, str):
        return f"must be a string (got: {value})"
    if "{{" in value:
        return f"contains a template placeholder (got: {value})"
    if path in NAMES and not value.strip():
        return "must not be empty"
    if path == "project.harness_version" and any(c.isspace() for c in value):
        return f"must not contain whitespace (got: {value})"
    if path in ALLOWED and value not in ALLOWED[path]:
        return f"must be {_one_of(ALLOWED[path])} (got: {value})"
    if path in PATHS and not value.startswith("/"):
        return f"must be an absolute path (got: {value})"
    return None


def _validate(data: dict) -> tuple[dict, list[str]]:
    """Apply defaults and collect errors, without the file name prefix.

    The returned values hold only keys whose values passed their own checks.
    """
    errors = [f"{t}: unknown table" for t in data if t not in SCHEMA]
    values: dict[str, dict[str, str]] = {}
    for table, keys in SCHEMA.items():
        given = data.get(table, {})
        values[table] = {}
        if not isinstance(given, dict):
            errors.append(f"{table}: must be a table")
            continue
        errors += [f"{table}.{k}: unknown key" for k in given if k not in keys]
        for key, default in keys.items():
            path = f"{table}.{key}"
            if key not in given:
                if default is REQUIRED:
                    errors.append(f"{path}: missing required key")
                else:
                    values[table][key] = default
                continue
            problem = _check_value(path, given[key])
            if problem:
                errors.append(f"{path}: {problem}")
            else:
                values[table][key] = given[key]

    for role in ("coder", "reviewer"):
        engine = values[role].get("engine")
        if engine in ("fw", "freehand") and values[role].get("model") == "":
            errors.append(f"{role}.model: must be set when engine is {engine}")

    coder, reviewer = values["coder"].get("name"), values["reviewer"].get("name")
    if coder is not None and coder == reviewer:
        errors.append(f"reviewer.name: must differ from coder.name (got: {coder})")

    for path, other in DIFFERENT_PATHS:
        value, other_value = _find(values, path), _find(values, other)
        if value is None or other_value is None:
            continue
        if os.path.normpath(value) == os.path.normpath(other_value):
            errors.append(f"{path}: must differ from {other} (got: {value})")
    return values, errors


def _find(values: dict, path: str) -> str | None:
    """The value at PATH if it passed its own checks, or None."""
    table, key = path.split(".")
    return values[table].get(key)


def find_project_dir(start: Path | None = None) -> Path:
    """The primary checkout of the git repository around START.

    START defaults to the current directory; a file means its directory. From
    a worktree this is still the primary checkout, the parent of the common
    git directory. Raises FileNotFoundError when START does not exist, git is
    missing, or START is not inside a git repository.
    """
    cwd = Path.cwd() if start is None else Path(start)
    if not cwd.exists():
        raise FileNotFoundError(f"no such file or directory: {cwd}")
    if cwd.is_file():
        cwd = cwd.parent
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--git-common-dir"],
            cwd=cwd,
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError:
        raise FileNotFoundError("git not found on PATH") from None
    if result.returncode != 0:
        raise FileNotFoundError(f"not inside a git repository: {cwd}")
    return (cwd / result.stdout.strip()).resolve().parent


def config_path(project: Path | None = None) -> Path:
    """The loop.toml of PROJECT, by default the project around the current
    directory."""
    return (project or find_project_dir()) / ".loop" / "loop.toml"


def load(path: Path | str | None = None) -> dict:
    """Read and check loop.toml. Return the values with defaults applied."""
    path = config_path() if path is None else Path(path)
    try:
        data = tomllib.loads(path.read_text())
    except OSError as error:
        raise ConfigError(
            [f"{path.name}: cannot read the file ({error.strerror})"]
        ) from None
    except tomllib.TOMLDecodeError as error:
        raise ConfigError([f"{path.name}: {error}"]) from None
    values, errors = _validate(data)
    if errors:
        raise ConfigError([f"{path.name}: {e}" for e in errors])
    return values


def _get(values: dict, path: str) -> str:
    table, key = path.split(".")
    return values[table][key]


def shell_values(values: dict) -> dict[str, str]:
    """The value of each shell name, in the order of SHELL_NAMES."""
    return {name: _get(values, path) for name, path in SHELL_NAMES.items()}


def _shell_lines(values: dict, quote: bool) -> list[str]:
    lines = []
    for name, value in shell_values(values).items():
        if quote:
            value = "'" + value.replace("'", "'\\''") + "'"
        lines.append(f"{name}={value}")
    return lines


def roles_block(values: dict) -> str:
    """The Roles and paths prompt block, without a final newline."""
    lines = _shell_lines(values, quote=False)
    return "\n".join(["## Roles and paths", "", "```bash", *lines, "```"])


def main(argv: list[str] | None = None) -> int:
    # --file works before or after the subcommand. The subcommand's copy
    # defaults to SUPPRESS, so that it does not hide the top-level value.
    sub_file = argparse.ArgumentParser(add_help=False)
    sub_file.add_argument("--file", type=Path, default=argparse.SUPPRESS)
    parser = argparse.ArgumentParser(
        prog="loop config", description="Read and check loop.toml."
    )
    parser.add_argument("--file", type=Path, default=None)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check", parents=[sub_file], help="check the file")
    get = commands.add_parser("get", parents=[sub_file], help="print one value")
    get.add_argument("key", help="table.key, for example coder.model")
    commands.add_parser("export", parents=[sub_file], help="print shell lines")
    commands.add_parser("roles", parents=[sub_file], help="print the prompt block")
    args = parser.parse_args(argv)

    try:
        path = args.file or config_path()
        values = load(path)
    except FileNotFoundError as error:
        # Only config_path raises it: no --file and no git repository.
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    except ConfigError as error:
        print(error, file=sys.stderr)
        return 1

    if args.command == "get":
        table, _, key = args.key.partition(".")
        if key not in SCHEMA.get(table, {}):
            print(f"{path.name}: {args.key}: unknown key", file=sys.stderr)
            return 1
        print(_get(values, args.key))
    elif args.command == "export":
        print("\n".join(_shell_lines(values, quote=True)))
    elif args.command == "roles":
        print(roles_block(values))
    return 0
