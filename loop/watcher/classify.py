"""Command classification: one tool call to a (phase, label, detail) line."""

import re
from typing import NamedTuple

# (phase, label, pattern) against a Bash command string, first match wins.
# Phases mirror .loop/CODER.md; ordering matters because a single command can
# chain several steps (`bd update --claim && git checkout -b ...`), and the
# earlier, more specific rule is the one worth reporting.
BASH_RULES = [
    ("0", "guard", r"rev-parse --show-toplevel"),
    ("0", "resume check", r"bd list .*in_progress"),
    ("1", "find work", r"bd ready"),
    ("1", "read spec", r"bd show"),
    ("1", "claim + branch", r"--claim"),
    ("1", "branch", r"checkout -b"),
    ("3", "MERGE", r"git -C .*merge --no-ff"),
    ("3", "merge abort", r"merge --abort"),
    ("3", "rebase", r"git rebase"),
    ("3", "check primary", r"git -C .*(status|rev-parse --abbrev-ref)"),
    ("3", "close bead", r"bd close"),
    ("3", "cleanup branch", r"branch -[dD]"),
    ("2", "format", r"^(?:uv run )?ruff format"),
    ("2", "lint", r"^(?:uv run )?ruff check"),
    ("2", "run tests", r"^(?:uv run )?pytest\b"),
    ("1", "checkpoint", r'commit -m ["\']?wip'),
    ("3", "commit", r"git commit"),
    ("-", "note", r"bd note"),
    ("-", "READ", r"^(sed -n|cat|head|tail|wc -l)\b"),
    ("-", "search", r"^(grep|rg)\b"),
    ("-", "explore", r"^(ls|find|tree)\b"),
    ("-", "file a bead", r"bd create"),
    ("-", "diff", r"git (diff|log|status|branch)"),
    ("-", "shell", r"."),
]


PATH_RE = re.compile(
    r"(?:[\w.\-]+/)+[\w.\-]+\.\w+|\b\w[\w.\-]*\.(?:py|md|toml|yaml|yml|json|sh|sql)\b"
)
RANGE_RE = re.compile(r"'(\d+),(\d+)p'|-n\s*(\d+)")


def _targets(command: str) -> str:
    """The file paths a command mentions, deduplicated in order.

    What distinguishes one read from the next is the file, not the flags, so
    this is what a reader needs on the line.
    """
    seen = dict.fromkeys(PATH_RE.findall(command))
    return ", ".join(seen)


def _read_detail(command: str) -> str:
    """Files being read, with a line range when there is one."""
    files = _targets(command) or command[:60]
    if match := RANGE_RE.search(command):
        low, high, single = match.groups()
        return f"{files}:{low}-{high}" if low else f"{files}:{single}"
    return files


# The verb a file tool shows. A tool not named here shows its own name.
FILE_VERBS = {
    "Read": "read",
    "Edit": "edit",
    "MultiEdit": "edit",
    "Write": "write",
    "NotebookEdit": "write",
    "read_file": "read",
    "view_file": "read",
    "edit_file": "edit",
    "replace_file_content": "edit",
    "multi_replace_file_content": "edit",
    "sed_file": "edit",
    "write_file": "write",
    "write_to_file": "write",
    "notebook_edit": "write",
}
# The file tools that change a file, so move the phase.
CHANGE_TOOLS = {
    "Edit",
    "MultiEdit",
    "Write",
    "NotebookEdit",
    "edit_file",
    "replace_file_content",
    "multi_replace_file_content",
    "sed_file",
    "write_file",
    "write_to_file",
    "notebook_edit",
}
AGY_EXIT_RE = re.compile(r"Command exited with code (\d+)\.")

# A skill call, and Codex's `codex exec review`, are the protocol's own steps:
# the default review method and the /simplify pass (--tui only). Styled by
# where the line comes from, not by its label, so /simplify keeps REVIEW.
# Bold rather than italic, because italic marks the agent's own words.
SKILL_STYLE = "bold #af87ff"


def _classify_file(name: str, path: str, cwd: str) -> tuple[str, str, str]:
    root = cwd.rstrip("/") + "/"
    rel = path.removeprefix(root) if cwd else path
    verb = FILE_VERBS.get(name, name.lower())
    if rel.startswith("tests/"):
        kind = "tests"
    elif rel.startswith(("src/", "scripts/")):
        kind = "code"
    else:
        kind = "file"
    # Only a change moves the phase. A read, like a shell read, does not.
    phase = "1" if name in CHANGE_TOOLS and kind != "file" else "-"
    return phase, f"{verb} {kind}", rel


def classify_agy_tool(name: str, params: dict, cwd: str) -> tuple[str, str, str]:
    """(phase, label, detail) for one Antigravity tool step."""
    if name == "run_command":
        command = " ".join((params.get("CommandLine") or "").split())
        if not command:
            return "-", "shell", ""
        return classify_command(command)
    for key in ("Path", "TargetFile", "AbsolutePath"):
        if path := params.get(key):
            return _classify_file(name, str(path), cwd)
    detail = str(
        params.get("Query")
        or params.get("DirectoryPath")
        or params.get("Pattern")
        or ""
    )
    return "-", name.lower(), detail[:96]


def classify(block: dict, cwd: str) -> tuple[str, str, str]:
    """(phase, label, detail) for one tool_use block."""
    name = block.get("name", "?")
    args = block.get("input") or {}

    if path := args.get("file_path"):
        return _classify_file(name, path, cwd)

    if skill := args.get("skill"):
        return (
            ("2", "REVIEW", f"/{skill}")
            if skill == "simplify"
            else ("-", "skill", f"/{skill}")
        )

    command = " ".join((args.get("command") or "").split())
    if not command:
        return "-", name.lower(), ""
    return classify_command(command)


def classify_command(command: str) -> tuple[str, str, str]:
    """(phase, label, detail) for a shell command, whichever engine ran it.

    Split out of `classify` because a Codex `command_execution` item is a bare
    command with none of a Claude tool_use block around it, and the phase map
    is the part both engines share.
    """
    # Strip a leading env assignment so `PRIMARY=... sed -n ...` classifies as
    # the read it is rather than falling through to the catch-all.
    bare = re.sub(r"^(\w+=\S+;?\s*)+", "", command)
    # Each rule sees both the whole line and its individual commands, so an
    # anchored pattern still matches `cd x && uv run pytest -q` while an
    # unanchored word inside a grep argument no longer masquerades as one.
    segments = [bare, *(part.strip() for part in re.split(r"&&|\|\||;|\|", bare))]
    for phase, label, pattern in BASH_RULES:
        if any(re.search(pattern, segment) for segment in segments):
            detail = (
                _read_detail(bare)
                if label in ("READ", "search", "explore")
                else bare[:96]
            )
            return phase, label, detail
    return "-", "shell", bare[:96]


# --- bead detection ---------------------------------------------------------
# The part of a bead ID after its prefix: a hash of 3 to 8 characters (bd
# makes hashes longer as a database grows), and child numbers to any depth, as
# in lpe-3or.1.2.
HASH = r"-[a-z0-9]{3,8}(?:\.\d+)*"
# The prefix when --prefix does not name it. bd accepts prefixes such as my-app,
# my_app and app2, so the prefix takes as much as it can and the hash is the
# last segment. A hyphenated word before an ID can still be read as part of
# it, which is why watch.py warns when no --prefix is given (lpe-7fn).
ANY_PREFIX = r"[a-z][a-z0-9_-]*"
# A git commit that starts a command: at its start, or after `&&`, `;` or a
# line break. One that follows a quote or a paren is text inside a string — a
# heredoc edit of the watcher's own tests is full of them (agents-ejc).
COMMIT_START_RE = re.compile(r"(?:^|&&|;|\n)\s*git commit\b")


class BeadPatterns(NamedTuple):
    """The three patterns that name a bead, for one prefix or for any."""

    claim: re.Pattern
    review: re.Pattern
    tag: re.Pattern


def bead_patterns(prefix: str | None) -> BeadPatterns:
    bead = (re.escape(prefix) if prefix else ANY_PREFIX) + HASH
    return BeadPatterns(
        # Ralph's claim, read from the ID argument of `bd update`. A wide hash
        # also matches hyphenated words such as re-review, so a search over
        # the whole command can return a word that comes before the ID
        # (lpe-708).
        claim=re.compile(rf"bd update\s+({bead})\b"),
        # Alice's first write on every review (.loop/REVIEWER.md). Matched down
        # to the marker text and the bead's position as `bd note`'s argument:
        # she also writes notes that quote OTHER beads, and those must not move
        # the header. A round that the human resumes after `Review not run` is
        # `restarted`. A session after a rebase, a merge-wait or an escalation
        # decision keeps the round and writes a `resumed` note (lpe-kls).
        review=re.compile(
            rf"""bd note\s+({bead})\s+["']?Review round \d+ (?:started|restarted|resumed)"""
        ),
        # Ralph's commit tag, read from between the brackets rather than from
        # anywhere in the command. A commit subject carries ordinary hyphenated
        # words — mid-log, set-up, add-on — and a bead pattern matches those
        # too, so a search over the whole command returns the first one of them
        # instead of the tag (agents-8vr).
        tag=re.compile(rf"\[({bead})\]"),
    )


def bead_in(command: str, patterns: BeadPatterns) -> str | None:
    """The bead a command names, where it names one beyond doubt.

    Three commands qualify, one per agent-shaped moment: Ralph's claim, the tag
    on his git commit, and Alice's review-round note. Everything else that mentions a
    bead — `bd show`, a filed bug, a finding that cites another issue — is a
    guess, and a wrong bead in the header is worse than none.

    The claim is read before the tag because Ralph chains it with the writes
    that follow, and one of those may quote an unrelated bead in brackets. The
    bead he claimed is the session's, whatever else the chain goes on to name.
    """
    if found := patterns.review.search(command):
        return found.group(1)
    if "--claim" in command and (found := patterns.claim.search(command)):
        return found.group(1)
    if (start := COMMIT_START_RE.search(command)) and (
        found := patterns.tag.search(command, start.start())
    ):
        return found.group(1)
    return None
