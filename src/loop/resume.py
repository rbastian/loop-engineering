"""Hand a parked, escalated or blocked bead back to an agent with a decision.

  loop resume BEAD --to {coder,reviewer} --note "DECISION"
              [--project DIR] [--by-captain]

Every bd call runs in the project with BEADS_ACTOR set to project.human, so
the human's assignment never needs --force. It writes one decision note and
reassigns the bead. It never sets the loop state: the agent's Phase 0 reads
parked, escalated or blocked and handles the round and the routing itself.
"""

import argparse
import json
import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

from loop import config

RunBd = Callable[[list[str], Path, dict[str, str]], tuple[int, str]]

# role -> the loop states from which that role can take the bead back.
RESUMABLE = {
    "coder": {"parked", "escalated", "blocked"},
    "reviewer": {"parked", "escalated"},
}


class ResumeError(Exception):
    """The bead cannot be resumed. The message goes to stderr."""


def format_note(human: str, note: str, *, by_captain: bool = False) -> str:
    """The decision note that the agent reads when it resumes the bead."""
    text = note.strip()
    if not human.strip() or not text:
        raise ValueError("the human and the note must not be blank")
    if by_captain:
        return (
            f"Decision from {human} "
            f"(made by the Captain under {human}'s delegation): {text}"
        )
    return f"Decision from {human}: {text}"


def _default_run_bd(args: list[str], cwd: Path, env: dict[str, str]) -> tuple[int, str]:
    """Run bd. Return its stdout, with stderr added when it fails."""
    result = subprocess.run(
        ["bd", *args], cwd=cwd, env=env, capture_output=True, text=True, check=False
    )
    if result.returncode != 0:
        return result.returncode, (result.stdout + result.stderr).strip()
    return 0, result.stdout


def _project_dir(given: str | None) -> Path:
    if given is None:
        return config.find_project_dir()
    path = Path(given)
    if (path / ".loop" / "loop.toml").is_file():
        return path.resolve()
    return config.find_project_dir(path)


def _read_bead(bead_id: str, bd: Callable[[list[str]], tuple[int, str]]) -> dict:
    code, output = bd(["show", bead_id, "--json"])
    if code != 0:
        raise ResumeError(f"bd show {bead_id} failed: {output.strip()}")
    try:
        data = json.loads(output)
    except ValueError:
        raise ResumeError(f"bd show {bead_id} printed no JSON: {output!r}") from None
    if isinstance(data, list) and len(data) == 1:
        data = data[0]
    if not isinstance(data, dict):
        raise ResumeError(f"bd show {bead_id} printed no single bead: {output!r}")
    return data


def _is_unset(value: str) -> bool:
    # bd state prints "(no loop state set)" for a bead without the dimension.
    return value in ("", "none") or value.startswith("(no ")


def _loop_state(bead_id: str, bead: dict, bd) -> str:
    """The bead's loop state, or "" when it has none."""
    code, output = bd(["state", bead_id, "loop"])
    if code != 0:
        raise ResumeError(f"bd state {bead_id} loop failed: {output.strip()}")
    state = output.strip()
    if not _is_unset(state):
        return state
    labels = bead.get("labels")
    for label in labels if isinstance(labels, list) else []:
        if isinstance(label, str) and label.startswith("loop:"):
            value = label.removeprefix("loop:").strip()
            return "" if _is_unset(value) else value
    return ""


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="loop resume",
        description="Resume a parked, escalated or blocked bead with a decision.",
    )
    parser.add_argument("bead", help="the bead ID")
    parser.add_argument("--to", required=True, choices=("coder", "reviewer"))
    parser.add_argument("--note", required=True, help="the decision for the agent")
    parser.add_argument("--project", help="the project directory (default: here)")
    parser.add_argument(
        "--by-captain",
        action="store_true",
        help="the Captain made the decision under the human's delegation",
    )
    return parser


def _resume(args: argparse.Namespace, run_bd: RunBd) -> str:
    """Resume the bead. Return the confirmation line."""
    try:
        project = _project_dir(args.project)
        values = config.load(config.config_path(project))
    except FileNotFoundError as error:
        raise ResumeError(str(error)) from None
    except config.ConfigError as error:
        raise ResumeError(str(error)) from None
    human = values["project"]["human"]
    agent = values[args.to]["name"]
    env = {**os.environ, "BEADS_ACTOR": human}

    def bd(bd_args: list[str]) -> tuple[int, str]:
        try:
            return run_bd(bd_args, project, env)
        except FileNotFoundError:
            raise ResumeError("bd not found on PATH") from None

    bead_id = args.bead.strip()
    bead = _read_bead(bead_id, bd)
    if bead.get("status") == "closed":
        raise ResumeError(f"{bead_id} is closed: nothing to resume")
    state = _loop_state(bead_id, bead, bd)
    if state not in RESUMABLE[args.to]:
        allowed = ", ".join(sorted(RESUMABLE[args.to]))
        raise ResumeError(
            f"{bead_id} is in loop state {state or '(unset)'}: "
            f"only {allowed} can go to the {args.to}"
        )
    note = format_note(human, args.note, by_captain=args.by_captain)
    for step in (["note", bead_id, note], ["update", bead_id, f"--assignee={agent}"]):
        code, output = bd(step)
        if code != 0:
            raise ResumeError(f"bd {step[0]} {bead_id} failed: {output.strip()}")
    return f"Resumed {bead_id} -> {agent} (state {state} unchanged)"


def main(argv: list[str] | None = None, *, run_bd: RunBd | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    for value, name in ((args.bead, "the bead ID"), (args.note, "--note")):
        if not value.strip():
            print(parser.format_usage().rstrip(), file=sys.stderr)
            print(f"loop resume: error: {name} must not be blank", file=sys.stderr)
            return 2
    try:
        print(_resume(args, run_bd or _default_run_bd))
    except ResumeError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
