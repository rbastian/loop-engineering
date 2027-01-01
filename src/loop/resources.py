"""The data files bundled in the package: the prompts, templates and prices.

Each reader takes a path relative to loop/data/, with / between its parts,
for example "review-bead/SKILL.md". A path that is empty, absolute or
contains a ".." part raises ValueError, so no caller reads outside loop/data/.
A path that names no file raises FileNotFoundError.
"""

from contextlib import AbstractContextManager
from importlib import resources
from importlib.resources.abc import Traversable
from pathlib import Path


def _file(relative_path: str) -> Traversable:
    """The bundled file at RELATIVE_PATH, after the checks above."""
    if not relative_path:
        raise ValueError("a data path must not be empty")
    if "\x00" in relative_path:
        raise ValueError(f"a data path must not contain NUL (got: {relative_path!r})")
    if relative_path.startswith("/"):
        raise ValueError(f"a data path must be relative (got: {relative_path})")
    parts = relative_path.split("/")
    if ".." in parts:
        raise ValueError(f"a data path must not contain '..' (got: {relative_path})")
    target = resources.files("loop.data").joinpath(*[p for p in parts if p])
    if not target.is_file():
        raise FileNotFoundError(f"no bundled data file: {relative_path}")
    return target


def read_text(relative_path: str) -> str:
    """The UTF-8 text of one bundled data file."""
    return _file(relative_path).read_text(encoding="utf-8")


def as_path(relative_path: str) -> AbstractContextManager[Path]:
    """A context manager that yields a file system path to one bundled file."""
    return resources.as_file(_file(relative_path))
