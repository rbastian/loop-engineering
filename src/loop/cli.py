"""The `loop` command: one entry point for the subcommands of the loop.

  loop --version
  loop config ...   read and check .loop/loop.toml
  loop watch ...    follow or summarize an agent's session log
  loop queue ...    print one agent's beads
  loop run ...      run the coder or reviewer agent loop
  loop layout ...   open the loop and watcher panes in Rex, or print them
  loop init ...     set up a project for the loop and create the worktrees
  loop resume ...   resume a parked, escalated or blocked bead with a decision

Each subcommand's module is imported only when it runs, so that, for example,
`loop watch --summary` loads no display code. Everything after the
subcommand, --help included, goes to that subcommand untouched.
"""

import importlib
import importlib.metadata
import os
import sys

# subcommand -> (module, one-line help)
COMMANDS = {
    "config": ("loop.config", "read and check .loop/loop.toml"),
    "watch": ("loop.watch", "follow or summarize an agent's session log"),
    "queue": ("loop.queue", "print one agent's beads"),
    "run": ("loop.run", "Run the coder or reviewer agent loop"),
    "layout": (
        "loop.layout",
        "Open the loop and watcher panes in Rex, or print their commands",
    ),
    "init": (
        "loop.init",
        "Initialize a project for the loop CLI and create agent worktrees",
    ),
    "resume": (
        "loop.resume",
        "Resume a parked, escalated or blocked bead with a decision",
    ),
}

USAGE = "usage: loop [--version] [--help] {" + ",".join(COMMANDS) + "} ..."


def _help() -> str:
    width = max(map(len, COMMANDS))
    lines = [USAGE, "", "The command line of the coder and reviewer loop.", ""]
    lines += ["commands:"]
    lines += [f"  {name:<{width}}  {text}" for name, (_, text) in COMMANDS.items()]
    lines += ["", "Run loop COMMAND --help for the options of one command."]
    return "\n".join(lines)


def _silence_stdout() -> None:
    """Point stdout at /dev/null, so that the interpreter's last flush into a
    closed pipe does not report a second BrokenPipeError."""
    os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())


def _dispatch(argv: list[str]) -> int:
    if not argv:
        print(USAGE, file=sys.stderr)
        print("loop: error: a command is required", file=sys.stderr)
        return 2
    first, rest = argv[0], argv[1:]
    if first in ("-h", "--help"):
        print(_help())
        return 0
    if first == "--version":
        print(f"loop {importlib.metadata.version('loop-engineering')}")
        return 0
    if first not in COMMANDS:
        print(USAGE, file=sys.stderr)
        print(f"loop: error: unknown command: {first}", file=sys.stderr)
        return 2
    module = importlib.import_module(COMMANDS[first][0])
    try:
        return module.main(rest)
    except SystemExit as exit_:
        # argparse exits on --help (0) and on a usage error (2).
        code = exit_.code
        if code is None or isinstance(code, int):
            return code or 0
        print(code, file=sys.stderr)
        return 1


def main(argv: list[str] | None = None) -> int:
    try:
        return _dispatch(sys.argv[1:] if argv is None else argv)
    except KeyboardInterrupt:
        # A subcommand has already restored the terminal.
        return 130
    except BrokenPipeError:
        # Downstream closed: piped to head, or run.sh's session ended.
        _silence_stdout()
        return 0


if __name__ == "__main__":
    sys.exit(main())
