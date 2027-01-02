"""Set up a project for the loop and create the agents' worktrees.

  loop init [PROJECT_DIR] --prefix PREFIX --github-account ACCOUNT [options]

PROJECT_DIR defaults to the current directory and is created when missing.
loop init is stack-agnostic: it writes no package, test or lint setup, and
copies no harness code into .loop/. It writes only these files:

  .loop/loop.toml     the local configuration (never overwritten)
  .loop/project.md    the project prose, from the bundled template, with
                      {{...}} placeholders to fill (never overwritten)
  .gitignore          the rules that keep .loop/ local except project.md
  CLAUDE.md AGENTS.md the interactive section, between its markers
  .claude/            the review-bead skill and its cold-reader agent

It runs `bd init`, `bd setup claude` and `bd setup codex`. Unless
--no-worktrees, it commits the setup files above (and nothing else), pushes
main to origin (unless --no-push), and creates the coder worktree on branch
`loop` and the reviewer worktree detached at main.

When .loop/loop.toml exists, its values win over the flags, so a re-run with
no flags does the same setup again. Every check runs before the first change.
"""

import argparse
import getpass
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from loop import config, resources

INTERACTIVE_BEGIN = "<!-- BEGIN LOOP INTERACTIVE -->"
INTERACTIVE_END = "<!-- END LOOP INTERACTIVE -->"
DOCS = ("CLAUDE.md", "AGENTS.md")
ENGINES = config.ALLOWED["coder.engine"]
GITIGNORE_RULES = (".loop/*", "!.loop/project.md")
SKILL_DEST = ".claude/skills/review-bead/SKILL.md"
AGENT_DEST = ".claude/agents/cold-reader.md"
MODEL_LINE = "model: {{CODER_MODEL}}"
# The files that loop init manages, the only ones it stages.
SETUP_FILES = (".gitignore", ".loop/project.md", *DOCS, SKILL_DEST, AGENT_DEST)

PREFIX_RE = re.compile(r"[a-z]([a-z0-9]|[-_][a-z0-9])*")
AGENT_RE = re.compile(r"[A-Za-z]+")
ACCOUNT_RE = re.compile(r"[A-Za-z0-9-]+")
MODEL_RE = re.compile(r"[][A-Za-z0-9._:/@-]*")

# flag dest -> key path in loop.toml
FLAG_KEYS = {
    "prefix": "project.bead_prefix",
    "github_account": "ship.github_account",
    "human": "project.human",
    "coder": "coder.name",
    "reviewer": "reviewer.name",
    "coder_engine": "coder.engine",
    "coder_model": "coder.model",
    "reviewer_engine": "reviewer.engine",
    "reviewer_model": "reviewer.model",
    "harness_version": "project.harness_version",
}


class InitError(Exception):
    """loop init cannot go on. The message says why."""


# --- checks -----------------------------------------------------------------


def check_prefix(prefix: str) -> str | None:
    if PREFIX_RE.fullmatch(prefix):
        return None
    return (
        "--prefix must be lowercase letters, digits, - and _, start with a "
        "letter, not end with - or _ and not have two of them in a row "
        f"(got: {prefix!r})"
    )


def check_github_account(account: str) -> str | None:
    if ACCOUNT_RE.fullmatch(account):
        return None
    return f"--github-account must be letters, digits and hyphens (got: {account!r})"


def check_model(model: str) -> str | None:
    if MODEL_RE.fullmatch(model):
        return None
    return f"a model must be letters, digits and . _ : / @ - [ ] (got: {model!r})"


def check_agents(coder: str, reviewer: str) -> list[str]:
    errors = [
        f"agent names must be letters only (got: {name!r})"
        for name in (coder, reviewer)
        if not AGENT_RE.fullmatch(name)
    ]
    if coder.lower() == reviewer.lower():
        errors.append(
            f"the coder and the reviewer need different names (got: {coder!r} "
            f"and {reviewer!r})"
        )
    return errors


def check_new(args: argparse.Namespace) -> list[str]:
    """The errors in the flags of a project that has no loop.toml yet."""
    errors = []
    if args.prefix is None:
        errors.append("--prefix is required when .loop/loop.toml does not exist")
    elif problem := check_prefix(args.prefix):
        errors.append(problem)
    if args.github_account is None:
        errors.append(
            "--github-account is required when .loop/loop.toml does not exist"
        )
    elif problem := check_github_account(args.github_account):
        errors.append(problem)
    errors += check_agents(args.coder, args.reviewer)
    human = args.human
    if not human.strip() or "{{" in human or "\n" in human or "\r" in human:
        errors.append(
            f"--human must not be empty or hold {{{{ or a newline (got: {human!r})"
        )
    for role in ("coder", "reviewer"):
        engine = getattr(args, f"{role}_engine")
        model = getattr(args, f"{role}_model")
        if engine not in ENGINES:
            errors.append(
                f"--{role}-engine must be one of {', '.join(ENGINES)} (got: {engine!r})"
            )
        elif engine in ("fw", "freehand") and not model:
            errors.append(f"--{role}-engine {engine} needs --{role}-model")
    version = args.harness_version
    if any(c.isspace() for c in version) or "{{" in version:
        errors.append(
            f"--harness-version must not hold whitespace or {{{{ (got: {version!r})"
        )
    return errors


def unclosed_marker(text: str) -> bool:
    """True when TEXT has a BEGIN marker line with no END marker line after."""
    inside = False
    for line in text.split("\n"):
        if not inside and line == INTERACTIVE_BEGIN:
            inside = True
        elif inside and line == INTERACTIVE_END:
            inside = False
    return inside


# --- values and files -------------------------------------------------------


def new_values(
    *,
    project: Path,
    prefix: str,
    github_account: str,
    human: str,
    coder: str,
    reviewer: str,
    coder_engine: str,
    coder_model: str,
    reviewer_engine: str,
    reviewer_model: str,
    harness_version: str,
) -> dict:
    """The values of a new loop.toml, in the shape that config.load returns.
    Each worktree is <parent>/<repo>-<lowercase agent name>."""

    def tree(name: str) -> str:
        return str(project.parent / f"{project.name}-{name.lower()}")

    return {
        "project": {
            "primary": str(project),
            "bead_prefix": prefix,
            "human": human,
            "harness_version": harness_version,
        },
        "ship": {"github_account": github_account},
        "coder": {
            "name": coder,
            "engine": coder_engine,
            "model": coder_model,
            "worktree": tree(coder),
        },
        "reviewer": {
            "name": reviewer,
            "engine": reviewer_engine,
            "model": reviewer_model,
            "worktree": tree(reviewer),
        },
    }


def _toml_string(value: str) -> str:
    """VALUE as a TOML basic string. JSON's escapes are TOML's; TOML also
    escapes DEL, and ensure_ascii=False keeps characters outside the BMP out of
    JSON's surrogate pairs, which TOML does not allow."""
    return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007f")


def render_loop_toml(values: dict) -> str:
    """The text of loop.toml. harness_version is written only when set."""
    tables = []
    for table, keys in values.items():
        lines = [f"[{table}]"]
        for key, value in keys.items():
            if not (table == "project" and key == "harness_version" and not value):
                lines.append(f"{key} = {_toml_string(value)}")
        tables.append("\n".join(lines) + "\n")
    return "\n".join(tables)


def render_interactive(coder: str, reviewer: str, human: str) -> str:
    """The interactive section, markers included, with the names filled."""
    text = resources.read_text("interactive.template.md")
    for name, value in (("CODER", coder), ("REVIEWER", reviewer), ("HUMAN", human)):
        text = text.replace("{{" + name + "}}", value)
    return text


def render_cold_reader(engine: str, model: str) -> str:
    """cold-reader.md on the coder's model when the coder runs on claude with
    a model, else with no model line, so it runs on the session's model."""
    text = resources.read_text("review-bead/agents/cold-reader.md")
    lines = text.split("\n")
    if engine == "claude" and model:
        lines = [f"model: {model}" if x == MODEL_LINE else x for x in lines]
    else:
        lines = [x for x in lines if x != MODEL_LINE]
    return "\n".join(lines)


def _lines(text: str) -> list[str]:
    """TEXT split after each newline only, each line with its newline."""
    parts = text.split("\n")
    lines = [part + "\n" for part in parts[:-1]]
    return lines + [parts[-1]] if parts[-1] else lines


def _bare(line: str) -> str:
    return line.removesuffix("\n")


def install_section(text: str, section: str, *, replace: bool) -> str:
    """TEXT with SECTION, the interactive section, put in.

    A TEXT with a section keeps it, or with REPLACE gets each BEGIN..END block
    replaced; every byte outside the blocks stays. A TEXT without one gets it
    after its first H1 outside a ``` or ~~~ fence and before any
    <!-- BEGIN BEADS line, or at the top when there is none. The blank lines
    right after that H1 become one blank line on each side of the section.
    """
    lines = _lines(text)
    if any(_bare(x) == INTERACTIVE_BEGIN for x in lines):
        if not replace:
            return text
        out, inside = [], False
        for line in lines:
            if not inside and _bare(line) == INTERACTIVE_BEGIN:
                out.append(section)
                inside = True
            elif inside:
                inside = _bare(line) != INTERACTIVE_END
            else:
                out.append(line)
        return "".join(out)

    h1, fence = None, False
    for i, line in enumerate(map(_bare, lines)):
        if line.startswith(("```", "~~~")):
            fence = not fence
        elif not fence and line.startswith("<!-- BEGIN BEADS"):
            break
        elif not fence and line.startswith("# "):
            h1 = i
            break
    if h1 is None:
        return section + "\n" + text
    head = "".join(lines[: h1 + 1])
    if not head.endswith("\n"):
        head += "\n"
    rest = lines[h1 + 1 :]
    while rest and rest[0] == "\n":
        rest.pop(0)
    return head + "\n" + section + ("\n" + "".join(rest) if rest else "")


# --- running ----------------------------------------------------------------


def _step(text: str) -> None:
    print(f"\n==> {text}", flush=True)


def _run(cmd: list[str], cwd: Path) -> str:
    """Run CMD in CWD and return its stdout. A failure raises InitError."""
    try:
        result = subprocess.run(
            cmd, cwd=cwd, capture_output=True, text=True, check=False
        )
    except OSError as error:
        raise InitError(f"{' '.join(cmd)}: {error}") from None
    if result.returncode != 0:
        output = (result.stderr or result.stdout).strip()
        raise InitError(
            f"{' '.join(cmd)} failed in {cwd} (exit {result.returncode})"
            + (f":\n{output}" if output else "")
        )
    return result.stdout


def _ok(cmd: list[str], cwd: Path) -> bool:
    return (
        subprocess.run(cmd, cwd=cwd, capture_output=True, check=False).returncode == 0
    )


def _project_dir(arg: str | None) -> Path:
    project = Path(os.path.abspath(os.path.expanduser(arg or ".")))
    if not project.name:
        raise InitError(f"the project directory must not be {project}")
    if project.exists() and not project.is_dir():
        raise InitError(f"the project directory is not a directory: {project}")
    return project


def _values(args: argparse.Namespace, project: Path, toml: Path) -> dict:
    """The values to set up with: loop.toml's when it exists, else the flags'.
    Raises InitError with every problem."""
    if toml.exists():
        try:
            values = config.load(toml)
        except config.ConfigError as error:
            raise InitError(str(error)) from None
        for dest, path in FLAG_KEYS.items():
            given = getattr(args, dest)
            table, key = path.split(".")
            if given is not None and given != values[table][key]:
                print(
                    f"WARNING: --{dest.replace('_', '-')} {given!r} differs from "
                    f"{path} in .loop/loop.toml; keeping .loop/loop.toml",
                    file=sys.stderr,
                )
        errors = []
    else:
        args.human = args.human if args.human is not None else _default_human()
        for dest, default in (
            ("coder", "Ralph"),
            ("reviewer", "Alice"),
            ("coder_engine", "claude"),
            ("coder_model", ""),
            ("reviewer_engine", "claude"),
            ("reviewer_model", ""),
            ("harness_version", ""),
        ):
            if getattr(args, dest) is None:
                setattr(args, dest, default)
        errors = check_new(args)
        if errors:
            raise InitError("\n".join(errors))
        values = new_values(project=project, **{d: getattr(args, d) for d in FLAG_KEYS})
    # A model goes into cold-reader.md's YAML, so check it in both cases.
    for role in ("coder", "reviewer"):
        if problem := check_model(values[role]["model"]):
            errors.append(f"{role}.model: {problem}")
    if errors:
        raise InitError("\n".join(errors))
    return values


def _default_human() -> str:
    return os.environ.get("USER") or getpass.getuser()


def _preflight(args: argparse.Namespace, project: Path, values: dict) -> None:
    """Every check that needs no change: tools, branch, origin and markers."""
    tools = ["git", "bd", "gh"]
    for role in ("coder", "reviewer"):
        if values[role]["engine"] not in tools:
            tools.append(values[role]["engine"])
    missing = [tool for tool in tools if shutil.which(tool) is None]
    if missing:
        raise InitError(f"not found on PATH: {', '.join(missing)}")

    git_dir = project / ".git"
    if git_dir.exists():
        if not git_dir.is_dir():
            raise InitError(f"{project} is not a primary git checkout (.git is a file)")
        result = subprocess.run(
            ["git", "symbolic-ref", "--short", "-q", "HEAD"],
            cwd=project,
            capture_output=True,
            text=True,
            check=False,
        )
        branch = result.stdout.strip() if result.returncode == 0 else "detached HEAD"
        if branch != "main":
            raise InitError(f"{project} is on {branch}; the loop needs it on main")
    if not args.no_worktrees and not args.no_push:
        if not git_dir.exists():
            raise InitError(
                f"{project} has no git repository, so it has no origin remote to "
                "push main to; add one first, or pass --no-push or --no-worktrees"
            )
        if not _ok(["git", "remote", "get-url", "origin"], project):
            raise InitError(
                f"{project} has no origin remote; add one (gh repo create, or git "
                "remote add origin <url>), or pass --no-push or --no-worktrees"
            )

    for doc in DOCS:
        path = project / doc
        if path.is_file() and unclosed_marker(
            path.read_text(encoding="utf-8", newline="")
        ):
            raise InitError(
                f"{doc} has a {INTERACTIVE_BEGIN} line with no "
                f"{INTERACTIVE_END} line after it; fix it by hand"
            )


def _write_gitignore(project: Path) -> None:
    path = project / ".gitignore"
    text = path.read_text(encoding="utf-8", newline="") if path.exists() else ""
    lines = text.split("\n")
    if all(rule in lines for rule in GITIGNORE_RULES):
        print(".gitignore has the .loop/ rules")
        return
    if text and not text.endswith("\n"):
        text += "\n"
    if text:
        text += "\n"
    text += "# Loop local configuration; only project.md is shared\n"
    text += "".join(rule + "\n" for rule in GITIGNORE_RULES)
    path.write_text(text, encoding="utf-8", newline="")
    print("added the .loop/ rules to .gitignore")


def _write_loop_toml(toml: Path, values: dict) -> None:
    if toml.exists():
        print(".loop/loop.toml exists; keeping it")
        return
    try:
        toml.write_text(render_loop_toml(values), encoding="utf-8")
        config.load(toml)
    except (OSError, UnicodeError, config.ConfigError) as error:
        toml.unlink(missing_ok=True)
        raise InitError(f"wrote no .loop/loop.toml: {error}") from None
    print("wrote .loop/loop.toml")


def _write_docs(project: Path, values: dict, replace: bool) -> None:
    section = render_interactive(
        values["coder"]["name"], values["reviewer"]["name"], values["project"]["human"]
    )
    for doc in DOCS:
        path = project / doc
        if not path.exists():
            path.write_text(section, encoding="utf-8")
            print(f"wrote {doc} with the interactive section")
            continue
        text = path.read_text(encoding="utf-8", newline="")
        new = install_section(text, section, replace=replace)
        if new == text:
            print(f"{doc} holds the interactive section; keeping it")
        else:
            path.write_text(new, encoding="utf-8", newline="")
            print(f"put the interactive section in {doc}")


def _write_review_bead(project: Path, values: dict) -> None:
    coder = values["coder"]
    files = {
        SKILL_DEST: resources.read_text("review-bead/SKILL.md"),
        AGENT_DEST: render_cold_reader(coder["engine"], coder["model"]),
    }
    for dest, text in files.items():
        path = project / dest
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        print(f"wrote {dest}")


def _worktrees(project: Path, values: dict, push: bool) -> None:
    coder, reviewer = values["coder"], values["reviewer"]
    _step("commit")
    files = [f for f in SETUP_FILES if (project / f).exists()]
    _run(["git", "add", "--", *files], project)
    if _ok(["git", "diff", "--cached", "--quiet", "--", *files], project):
        print("nothing to commit")
    else:
        if _ok(["git", "rev-parse", "--verify", "-q", "HEAD"], project):
            message = f"Set up the {coder['name']} and {reviewer['name']} loop"
        else:
            message = "Initial commit: beads and .loop/ configuration"
        # The pathspec commits only the setup files, even when other files
        # were staged before loop init ran.
        _run(["git", "commit", "-q", "-m", message, "--", *files], project)
        print(message)

    if push:
        _step("push main")
        _run(["git", "push", "-q", "-u", "origin", "main"], project)

    _step(f"{coder['name']}'s worktree")
    tree = Path(coder["worktree"])
    if (tree / ".git").exists():
        print(f"exists: {tree}")
    elif _ok(["git", "show-ref", "--verify", "-q", "refs/heads/loop"], project):
        _run(["git", "worktree", "add", "-q", str(tree), "loop"], project)
    else:
        _run(["git", "worktree", "add", "-q", "-b", "loop", str(tree), "main"], project)

    _step(f"{reviewer['name']}'s worktree")
    tree = Path(reviewer["worktree"])
    if (tree / ".git").exists():
        print(f"exists: {tree}")
    else:
        _run(["git", "worktree", "add", "-q", "--detach", str(tree), "main"], project)

    _step("check")
    for role in (coder, reviewer):
        _run(["bd", "list", "--json"], Path(role["worktree"]))
        print(f"bd works from {Path(role['worktree']).name}")


def init(args: argparse.Namespace) -> None:
    project = _project_dir(args.project_dir)
    toml = project / ".loop" / "loop.toml"
    values = _values(args, project, toml)
    _preflight(args, project, values)

    _step("git")
    project.mkdir(parents=True, exist_ok=True)
    if (project / ".git").exists():
        print("already a git repository")
    else:
        _run(["git", "init", "-q", "-b", "main"], project)
        print(f"created a git repository in {project}")

    _step("beads")
    prefix = values["project"]["bead_prefix"]
    _run(
        ["bd", "init", "--prefix", prefix, "--non-interactive", "--init-if-missing"],
        project,
    )
    _run(["bd", "setup", "claude"], project)
    _run(["bd", "setup", "codex"], project)

    _step("configuration")
    _write_gitignore(project)
    toml.parent.mkdir(exist_ok=True)
    _write_loop_toml(toml, values)
    project_md = project / ".loop" / "project.md"
    if project_md.exists():
        print(".loop/project.md exists; keeping it")
    else:
        project_md.write_text(
            resources.read_text("project.template.md"), encoding="utf-8"
        )
        print("wrote .loop/project.md; fill its {{...}} placeholders")

    _step("interactive section")
    _write_docs(project, values, args.update_interactive)

    _step("review-bead skill")
    _write_review_bead(project, values)

    if not args.no_worktrees:
        _worktrees(project, values, push=not args.no_push)

    print(f"\nloop init done: {project}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="loop init",
        description="Initialize a project for the loop CLI and create agent worktrees.",
    )
    parser.add_argument(
        "project_dir", nargs="?", help="the primary checkout (default: .)"
    )
    # Every value flag defaults to None, so that a re-run can tell an omitted
    # flag from a given one. The defaults of a new project are in _values.
    parser.add_argument("--prefix", help="the bead prefix (required when new)")
    parser.add_argument(
        "--github-account", help="the agents' GitHub account (required when new)"
    )
    parser.add_argument("--human", help="the human's bd name (default: $USER)")
    parser.add_argument("--coder", help="the coder's name (default: Ralph)")
    parser.add_argument("--reviewer", help="the reviewer's name (default: Alice)")
    for role in ("coder", "reviewer"):
        parser.add_argument(
            f"--{role}-engine", help=f"one of {', '.join(ENGINES)} (default: claude)"
        )
        parser.add_argument(f"--{role}-model", help="the model (default: the engine's)")
    parser.add_argument(
        "--harness-version", help="the loop version that uvx pins (default: newest)"
    )
    parser.add_argument(
        "--no-worktrees", action="store_true", help="skip commit, push and worktrees"
    )
    parser.add_argument(
        "--no-push", action="store_true", help="commit and create worktrees, no push"
    )
    parser.add_argument(
        "--update-interactive",
        action="store_true",
        help="replace an existing interactive section in CLAUDE.md and AGENTS.md",
    )
    args = parser.parse_args(argv)
    try:
        init(args)
    except InitError as error:
        print(f"loop init: error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
