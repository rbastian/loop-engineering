"""A valid .loop/loop.toml for the tests, with values on top."""

import json

DEFAULTS = {
    "project.primary": "/work/project",
    "project.bead_prefix": "lpe",
    "project.human": "Rob Bastian",
    "ship.github_account": "rbastian",
    "coder.name": "Ralph",
    "coder.engine": "claude",
    "coder.model": "claude-opus-5-5",
    "coder.worktree": "/work/project-ralph",
    "reviewer.name": "Alice",
    "reviewer.engine": "codex",
    "reviewer.model": "gpt-5.5",
    "reviewer.worktree": "/work/project-alice",
}


def toml_string(value: str) -> str:
    """VALUE as a TOML basic string. JSON's escapes are TOML's, but TOML also
    escapes DEL and takes other characters as they are."""
    return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007f")


def toml_text(values: dict[str, str | None]) -> str:
    """The text of a loop.toml: DEFAULTS with VALUES on top. None drops a key."""
    tables: dict[str, list[str]] = {}
    for path, value in {**DEFAULTS, **values}.items():
        table, key = path.split(".")
        lines = tables.setdefault(table, [])
        if value is not None:
            lines.append(f"{key} = {toml_string(value)}")
    return "\n".join(f"[{t}]\n" + "\n".join(ls) + "\n" for t, ls in tables.items())
