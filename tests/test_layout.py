"""loop.layout: `loop layout [project_dir]` (lpe-7zg.3).

Most tests run `python -m loop.cli layout` as a child process with a PATH
that holds only fakes: a rex that records its calls as JSON lines, and a ps
and an lsof that print fixed text. So no test sees the real processes of this
computer, and no jq is on PATH. The agent names are test-a and test-b, never
the names of the live loops.
"""

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from hypothesis import assume, given
from hypothesis import strategies as st

from loop import config, layout

from ._loop_toml import toml_text

ROOT = Path(__file__).resolve().parents[1]

FAKE_REX = """
import json, os, sys
args = sys.argv[1:]
with open(os.environ["REX_OPS_LOG"], "a") as log:
    log.write(json.dumps(args) + "\\n")
key = " ".join(args[:2]) if args[0] in ("window", "block") else args[0]
if os.environ.get("FAKE_REX_FAIL") == key:
    sys.stderr.write("boom\\n")
    sys.exit(3)
if os.environ.get("FAKE_REX_BAD") == key:
    print("not json")
    sys.exit(0)
if key == "window ls":
    print(open(os.environ["REX_WINDOWS"]).read())
elif key == "block ls":
    print(open(os.environ["REX_BLOCKS"]).read())
elif key == "window new":
    empty = os.environ.get("FAKE_NO_ID") == "window"
    print(json.dumps({"window_id": "w-loop", "block_ids": [] if empty else ["b0"]}))
elif args[0] == "split":
    counter = os.environ["REX_OPS_LOG"] + ".n"
    n = int(open(counter).read()) + 1 if os.path.exists(counter) else 1
    open(counter, "w").write(str(n))
    empty = os.environ.get("FAKE_NO_ID") == "split"
    print(json.dumps({"block_ids": [] if empty else [f"b{n}"]}))
"""

FAKE_CAT = """
import os, sys
sys.stdout.write(open(os.environ[{var!r}]).read())
"""


def write_py(path: Path, body: str) -> None:
    path.write_text(f"#!{sys.executable}\n{body}")
    path.chmod(0o755)


def make_project(tmp_path: Path, name: str = "proj", **values: str) -> Path:
    """A primary checkout with a valid .loop/loop.toml and both worktrees."""
    project = tmp_path / name
    (project / ".loop").mkdir(parents=True)
    trees = {}
    for role, agent in (("coder", "a"), ("reviewer", "b")):
        tree = tmp_path / f"{name}-{agent}"
        tree.mkdir()
        (tree / ".git").write_text("gitdir: x\n")
        trees[f"{role}.worktree"] = str(tree)
    (project / ".loop/loop.toml").write_text(
        toml_text(
            {
                "project.primary": str(project),
                "project.bead_prefix": "demo",
                "coder.name": "test-a",
                "coder.engine": "claude",
                "coder.model": "",
                "reviewer.name": "test-b",
                "reviewer.engine": "claude",
                "reviewer.model": "",
                **trees,
                **values,
            }
        )
    )
    return project


def run_layout(
    tmp_path: Path,
    project: Path | None = None,
    env: dict[str, str] | None = None,
    *,
    rex: bool = True,
    windows: list | None = None,
    blocks: list | None = None,
    ps: str = "",
    lsof: str = "",
    binaries: tuple[str, ...] = ("codex", "agy", "fw", "freehand"),
    git: bool = False,
    args: list[str] | None = None,
    cwd: Path | None = None,
) -> subprocess.CompletedProcess:
    project = project or make_project(tmp_path)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    if rex:
        write_py(bin_dir / "rex", FAKE_REX)
    write_py(bin_dir / "ps", FAKE_CAT.format(var="FAKE_PS_OUT"))
    write_py(bin_dir / "lsof", FAKE_CAT.format(var="FAKE_LSOF_OUT"))
    for name in binaries:
        write_py(bin_dir / name, "")
    if git and not (bin_dir / "git").exists():
        (bin_dir / "git").symlink_to(shutil.which("git"))
    files = {
        "REX_WINDOWS": json.dumps({"windows": windows or []}),
        "REX_BLOCKS": json.dumps(
            {"blocks": [{"block_id": "caller", "label": "sh", "window_id": "wc"}]}
            if blocks is None
            else {"blocks": blocks}
        ),
        "FAKE_PS_OUT": ps,
        "FAKE_LSOF_OUT": lsof,
    }
    full_env = {
        "PATH": str(bin_dir),
        "HOME": str(tmp_path),
        "REX_OPS_LOG": str(tmp_path / "rex-ops.log"),
        "REX_BLOCK": "caller",
    }
    for var, text in files.items():
        path = tmp_path / f"{var.lower()}.txt"
        path.write_text(text)
        full_env[var] = str(path)
    full_env.update(env or {})
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "loop.cli",
            "layout",
            *(args if args is not None else [str(project)]),
        ],
        env=full_env,
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )


def rex_calls(tmp_path: Path) -> list[list[str]]:
    log = tmp_path / "rex-ops.log"
    if not log.exists():
        return []
    return [json.loads(line) for line in log.read_text().splitlines()]


def option(call: list[str], name: str) -> str:
    """The value of --NAME=value, --NAME value or -NAME value in CALL."""
    for i, word in enumerate(call):
        if word.startswith(f"{name}="):
            return word.split("=", 1)[1]
        if word == name:
            return call[i + 1]
    raise KeyError(name)


def printed_blocks(stdout: str) -> dict[str, list[str]]:
    blocks, lines = {}, None
    for line in stdout.splitlines():
        if line.startswith("==> "):
            lines = blocks.setdefault(line[4:], [])
        elif lines is not None and line:
            lines.append(line)
    return blocks


# --- Rex mode ---------------------------------------------------------------


def test_rex_opens_all_panes_in_order_without_jq(tmp_path):
    result = run_layout(tmp_path)
    assert result.returncode == 0, result.stderr
    assert shutil.which("jq", path=str(tmp_path / "bin")) is None
    project = str(tmp_path / "proj")
    calls = rex_calls(tmp_path)
    assert all(option(c, "-s") == "caller" for c in calls)

    new = [c for c in calls if c[:2] == ["window", "new"]]
    assert len(new) == 1
    assert new[0][-1] == "proj loop"
    assert option(new[0], "--cwd") == str(tmp_path / "proj-a")
    assert option(new[0], "--focus") == "false"
    assert ["block", "rename", "-s", "caller", "b0", "test-a"] in calls
    # -s follows the command words: rex window ls -s ..., rex split -s ...
    assert all(c[1 if c[0] in ("split", "send", "focus") else 2] == "-s" for c in calls)

    splits = [
        (
            option(c, "-b"),
            option(c, "--split"),
            option(c, "--ratio"),
            option(c, "--cwd"),
            option(c, "--label"),
            option(c, "--focus"),
        )
        for c in calls
        if c[0] == "split"
    ]
    assert splits == [
        ("b0", "right", "50", str(tmp_path / "proj-b"), "test-b", "false"),
        ("b0", "above", "33", project, "test-a queue", "false"),
        ("b1", "above", "33", project, "test-b queue", "false"),
        ("caller", "above", "33", project, "test-a watcher", "false"),
        ("b4", "right", "50", project, "test-b watcher", "false"),
        ("caller", "right", "33", project, "Beads", "false"),
    ]
    assert ["focus", "-s", "caller", "caller"] in calls
    focus_at = calls.index(["focus", "-s", "caller", "caller"])
    assert [c[0] for c in calls[focus_at + 1 :]] == ["split"] + ["send"] * 7

    sends = [(option(c, "-b"), c[-1]) for c in calls if c[0] == "send"]
    assert all("--submit" in c for c in calls if c[0] == "send")
    assert [pane for pane, _ in sends] == ["b4", "b5", "b6", "b2", "b3", "b0", "b1"]
    words = {pane: shlex.split(text) for pane, text in sends}
    assert words["b4"] == [
        "LOOP_LOG_DIR=/tmp/proj-test-a-sessions",
        "loop",
        "watch",
        "--agent",
        "test-a",
        "--prefix",
        "demo",
        "--tui",
    ]
    assert words["b5"][4] == "test-b"
    assert sends[2][1] == layout.BEADS_LOOP
    assert words["b2"] == ["loop", "queue", "--watch", "test-a"]
    assert words["b3"] == ["loop", "queue", "--watch", "test-b"]
    assert words["b0"] == [
        "LOOP_ENGINE=claude",
        "LOOP_MODEL=claude-opus-5-5",
        "LOOP_STREAM_LOG=1",
        "LOOP_SHOW_BEAD=1",
        "LOOP_LOG_DIR=/tmp/proj-test-a-sessions",
        "loop",
        "run",
        "coder",
        "--project",
        project,
    ]
    assert words["b1"][1] == "LOOP_MODEL=claude-sonnet-5-5"
    assert words["b1"][-4:] == ["run", "reviewer", "--project", project]

    assert result.stdout.splitlines() == [
        "opened tab 'proj loop'",
        "  test-a queue: b2   test-b queue: b3",
        "  test-a: b0 (claude)   test-b: b1 (claude)",
        "watchers in this tab",
        "  test-a watcher: b4   test-b watcher: b5   Beads: b6",
    ]


@pytest.mark.parametrize(
    "kwargs, message",
    [
        (
            {"windows": [{"window_id": "w9", "label": "proj loop"}]},
            "a window named 'proj loop' already exists",
        ),
        (
            {
                "blocks": [
                    {"block_id": "caller", "label": "sh", "window_id": "wc"},
                    {"block_id": "x", "label": "test-a watcher", "window_id": "wc"},
                ]
            },
            "already has watcher or Beads panes",
        ),
        (
            {
                "blocks": [
                    {"block_id": "caller", "label": None, "window_id": "wc"},
                    {"block_id": "x", "label": "Beads", "window_id": "wc"},
                ]
            },
            "already has watcher or Beads panes",
        ),
        (
            {
                "blocks": [
                    {"block_id": "caller", "label": "sh", "window_id": "wc"},
                    {"block_id": "x", "label": "Old queue", "window_id": "w9"},
                ]
            },
            "a pane named 'Old queue' already exists",
        ),
    ],
)
def test_rex_refuses_when_the_layout_exists(tmp_path, kwargs, message):
    result = run_layout(tmp_path, **kwargs)
    assert result.returncode == 1
    assert result.stderr.startswith("ERROR: ")
    assert message in result.stderr
    assert "Traceback" not in result.stderr
    calls = rex_calls(tmp_path)
    assert not any(
        c[0] in ("split", "send") or c[:2] == ["window", "new"] for c in calls
    )


@pytest.mark.parametrize(
    "blocks",
    [
        # A watcher in another window of the session does not count.
        [
            {"block_id": "caller", "label": "sh", "window_id": "wc"},
            {"block_id": "x", "label": "test-a watcher", "window_id": "w9"},
        ],
        # The caller's window is unknown: a window_id of None never matches.
        [
            {"block_id": "caller", "label": "sh", "window_id": None},
            {"block_id": "x", "label": "Beads", "window_id": None},
        ],
        [{"block_id": "x", "label": "Beads"}],
    ],
)
def test_rex_ignores_watchers_outside_the_callers_window(tmp_path, blocks):
    result = run_layout(tmp_path, blocks=blocks)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    "env, message",
    [
        ({"FAKE_NO_ID": "window"}, "rex returned no pane ID for the window"),
        ({"FAKE_NO_ID": "split"}, "rex returned no pane ID for the split"),
        ({"FAKE_REX_BAD": "block ls"}, "rex block ls returned malformed JSON"),
        ({"FAKE_REX_BAD": "window new"}, "rex window new returned malformed JSON"),
        ({"FAKE_REX_FAIL": "window ls"}, "rex window ls failed: boom"),
    ],
)
def test_rex_errors_stop_cleanly(tmp_path, env, message):
    result = run_layout(tmp_path, env=env)
    assert result.returncode == 1
    assert f"ERROR: {message}" in result.stderr
    assert "Traceback" not in result.stderr
    assert not [c for c in rex_calls(tmp_path) if c[0] == "send"]


def test_rex_missing_from_path_is_an_error(tmp_path):
    result = run_layout(tmp_path, rex=False)
    assert result.returncode == 1
    assert "ERROR: rex failed to start" in result.stderr
    assert "Traceback" not in result.stderr


# --- printed mode -----------------------------------------------------------


@pytest.mark.parametrize("rex_block", ["", "   "])
def test_printed_mode_lists_seven_blocks_in_start_order(tmp_path, rex_block):
    # Only the fakes are on PATH: no uvx, loop, bd or rex is needed.
    result = run_layout(tmp_path, env={"REX_BLOCK": rex_block}, rex=False)
    assert result.returncode == 0, result.stderr
    assert result.stdout.startswith("No terminal manager found (REX_BLOCK is empty).")
    blocks = printed_blocks(result.stdout)
    assert list(blocks) == [
        "test-a watcher",
        "test-b watcher",
        "Beads",
        "test-a queue",
        "test-b queue",
        "test-a",
        "test-b",
    ]
    project = str(tmp_path / "proj")
    for heading, lines in blocks.items():
        assert len(lines) == 2
        want = {"test-a": "proj-a", "test-b": "proj-b"}.get(heading)
        assert (
            lines[0] == f"cd {shlex.quote(str(tmp_path / want) if want else project)}"
        )
    assert blocks["Beads"][1] == layout.BEADS_LOOP
    assert not rex_calls(tmp_path)


def test_printed_mode_through_uv_run(tmp_path):
    project = make_project(tmp_path)
    env = {k: v for k, v in os.environ.items() if k != "REX_BLOCK"}
    env.update(CODER_ENGINE="", REVIEWER_ENGINE="", CODER_MODEL="", REVIEWER_MODEL="")
    result = subprocess.run(
        [
            "uv",
            "run",
            "--quiet",
            "--project",
            str(ROOT),
            "loop",
            "layout",
            str(project),
        ],
        env=env,
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    # A loop of this tmp project cannot be running, so only the output counts.
    assert result.returncode == 0, result.stderr
    assert "No terminal manager found" in result.stdout
    assert len(printed_blocks(result.stdout)) == 7


def test_cli_lists_layout():
    assert "layout" in __import__("loop.cli").cli.COMMANDS
    result = subprocess.run(
        [sys.executable, "-m", "loop.cli", "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert re.search(r"^  layout\s+Open the loop", result.stdout, re.MULTILINE)


# --- harness_version --------------------------------------------------------


def loop_words(tmp_path, project, env=None):
    result = run_layout(tmp_path, project, {"REX_BLOCK": "", **(env or {})})
    assert result.returncode == 0, result.stderr
    return {
        h: shlex.split(lines[1]) for h, lines in printed_blocks(result.stdout).items()
    }


def test_harness_version_launches_through_uvx(tmp_path):
    project = make_project(tmp_path, **{"project.harness_version": "v2.0.0"})
    words = loop_words(tmp_path, project)
    uvx = [
        "uvx",
        "--from",
        "git+https://github.com/rbastian/loop-engineering@v2.0.0",
        "loop",
    ]
    assert words["test-a queue"][:4] == uvx
    assert words["test-a watcher"][1:5] == uvx
    assert words["test-b"][5:9] == uvx
    assert words["test-b"][9:11] == ["run", "reviewer"]


@pytest.mark.parametrize(
    "repo, url",
    [
        ("https://example.com/fork", "git+https://example.com/fork@v2.0.0"),
        ("git+ssh://git@example.com/fork", "git+ssh://git@example.com/fork@v2.0.0"),
    ],
)
def test_loop_repo_url_overrides_the_repository(tmp_path, repo, url):
    project = make_project(tmp_path, **{"project.harness_version": "v2.0.0"})
    words = loop_words(tmp_path, project, {"LOOP_REPO_URL": repo, "LOOP_BIN": "x"})
    assert words["test-a queue"][:4] == ["uvx", "--from", url, "loop"]


def test_default_and_loop_bin(tmp_path):
    project = make_project(tmp_path)
    assert loop_words(tmp_path, project)["test-a queue"][0] == "loop"
    words = loop_words(tmp_path, project, {"LOOP_BIN": "/opt/my bin/loop"})
    assert words["test-a queue"][:2] == ["/opt/my bin/loop", "queue"]


# --- engines and models -----------------------------------------------------


def loop_env(words: list[str]) -> dict[str, str]:
    env = {}
    for word in words:
        if not re.match(r"[A-Z_]+=", word):
            break
        key, value = word.split("=", 1)
        env[key] = value
    return env


@pytest.mark.parametrize(
    "values, env, want",
    [
        # Claude defaults: a different model for the reviewer.
        ({}, {}, (("claude", "claude-opus-5-5"), ("claude", "claude-sonnet-5-5"))),
        # The environment overrides the engine and the model.
        (
            {},
            {"CODER_ENGINE": "codex", "REVIEWER_MODEL": "claude-x"},
            (("codex", ""), ("claude", "claude-x")),
        ),
        # A model in loop.toml stays with the engine in loop.toml.
        (
            {"coder.engine": "fw", "coder.model": "deepseek[1m]"},
            {"CODER_ENGINE": "claude"},
            (("claude", "claude-opus-5-5"), ("claude", "claude-sonnet-5-5")),
        ),
        (
            {"reviewer.engine": "codex", "reviewer.model": "gpt-5.5"},
            {},
            (("claude", "claude-opus-5-5"), ("codex", "gpt-5.5")),
        ),
        (
            {"reviewer.engine": "codex", "reviewer.model": "gpt-5.5"},
            {"REVIEWER_ENGINE": "codex"},
            (("claude", "claude-opus-5-5"), ("codex", "gpt-5.5")),
        ),
        (
            {"coder.engine": "agy"},
            {"CODER_ENGINE": "freehand", "CODER_MODEL": "m1"},
            (("freehand", "m1"), ("claude", "claude-sonnet-5-5")),
        ),
    ],
)
def test_engine_and_model_resolution(tmp_path, values, env, want):
    project = make_project(tmp_path, **values)
    words = loop_words(tmp_path, project, env)
    for heading, (engine, model) in zip(("test-a", "test-b"), want, strict=True):
        assigns = loop_env(words[heading])
        assert (assigns["LOOP_ENGINE"], assigns["LOOP_MODEL"]) == (engine, model)


@pytest.mark.parametrize(
    "env, binaries, message",
    [
        ({"CODER_ENGINE": "gpt"}, (), "CODER_ENGINE must be one of: claude codex fw"),
        ({"REVIEWER_MODEL": "a b"}, (), "REVIEWER_MODEL must be letters"),
        ({"CODER_ENGINE": "fw"}, ("fw",), "CODER_ENGINE=fw needs CODER_MODEL"),
        (
            {"REVIEWER_ENGINE": "freehand"},
            ("freehand",),
            "REVIEWER_ENGINE=freehand needs REVIEWER_MODEL",
        ),
        (
            {"CODER_ENGINE": "codex"},
            (),
            "CODER_ENGINE=codex, but codex is not installed",
        ),
        (
            {"REVIEWER_ENGINE": "fw", "REVIEWER_MODEL": "m"},
            (),
            "REVIEWER_ENGINE=fw, but fw is not on PATH",
        ),
    ],
)
def test_engine_errors(tmp_path, env, binaries, message):
    result = run_layout(tmp_path, env=env, binaries=binaries)
    assert result.returncode == 1
    assert f"ERROR: {message}" in result.stderr
    assert not rex_calls(tmp_path)


# --- project and worktrees --------------------------------------------------


def test_project_dir_defaults_to_the_current_directory(tmp_path):
    project = make_project(tmp_path)
    result = run_layout(tmp_path, project, {"REX_BLOCK": ""}, args=[], cwd=project)
    assert result.returncode == 0, result.stderr
    assert "cd " + str(project) in result.stdout


def test_project_dir_outside_git_is_an_error(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    result = run_layout(tmp_path, env={"REX_BLOCK": ""}, args=[], cwd=outside, git=True)
    assert result.returncode == 1
    assert result.stderr.startswith("ERROR: not inside a git repository")
    assert "Traceback" not in result.stderr


@pytest.mark.parametrize("arg", ["missing-dir", "/"])
def test_project_dir_must_be_a_named_directory(tmp_path, arg):
    result = run_layout(tmp_path, args=[arg], cwd=tmp_path)
    assert result.returncode == 1
    assert result.stderr.startswith("ERROR: not a project directory")


def test_invalid_loop_toml_is_an_error(tmp_path):
    project = make_project(tmp_path)
    (project / ".loop/loop.toml").write_text("[project]\n")
    result = run_layout(tmp_path, project)
    assert result.returncode == 1
    assert "loop.toml: project.primary: missing required key" in result.stderr
    assert not rex_calls(tmp_path)


def test_missing_worktree_is_an_error(tmp_path):
    project = make_project(tmp_path)
    (tmp_path / "proj-b/.git").unlink()
    result = run_layout(tmp_path, project)
    assert result.returncode == 1
    assert f"ERROR: {tmp_path / 'proj-b'} missing" in result.stderr
    assert not rex_calls(tmp_path)


# --- double start -----------------------------------------------------------


@pytest.mark.parametrize(
    "ps",
    [
        "  101 loop run coder --project {p}\n",
        "  102 /usr/local/bin/Python3.13 /x/.venv/bin/loop run reviewer --project {p}\n",
        "  103 python3 -m loop run coder --project {p}\n",
        "  104 /usr/bin/python3 {p}/.loop/run.py Ralph {p}/.loop/CODER.md\n",
        "  105 /bin/bash {p}/.loop/run.sh Ralph {p}/.loop/CODER.md\n",
    ],
)
def test_running_loop_refuses(tmp_path, ps):
    project = make_project(tmp_path)
    result = run_layout(tmp_path, project, ps=ps.format(p=project))
    assert result.returncode == 1
    assert "ERROR: loops of this project are running" in result.stderr
    assert "  PID 10" in result.stderr
    assert not rex_calls(tmp_path)


def test_loop_in_a_worktree_refuses_through_lsof(tmp_path):
    project = make_project(tmp_path)
    subprocess.run(["git", "init", "-q", str(project)], check=True)
    subprocess.run(
        ["git", "-C", str(project), "commit", "-q", "--allow-empty", "-m", "x"],
        check=True,
        env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
             "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"},
    )  # fmt: skip
    tree = tmp_path / "wt"
    subprocess.run(
        ["git", "-C", str(project), "worktree", "add", "-q", str(tree)], check=True
    )
    real = os.path.realpath(tree)
    ps = "  201 loop run coder\n  202 loop run reviewer\n"
    lsof = f"p201\nfcwd\nn{real}/src\np202\nfcwd\nn{real}-other\n"
    result = run_layout(tmp_path, project, ps=ps, lsof=lsof, git=True)
    assert result.returncode == 1
    assert f"  PID 201 in {real}/src: loop run coder" in result.stderr
    assert "PID 202" not in result.stderr


def test_sibling_project_loop_does_not_refuse(tmp_path):
    project = make_project(tmp_path)
    ps = f"  301 loop run coder --project {project}-other\n  302 vim {project}\n"
    result = run_layout(tmp_path, project, {"REX_BLOCK": ""}, ps=ps, git=True)
    assert result.returncode == 0, result.stderr


# --- properties -------------------------------------------------------------

TEXT = st.text(
    st.characters(exclude_categories=("Cs",), exclude_characters="\x00"),
    min_size=1,
    max_size=12,
)
SEGMENT = TEXT.filter(lambda s: "/" not in s and s not in (".", ".."))
MODEL = st.text("abcXYZ019._:/@-[]", max_size=12)
VERSION = st.text(
    st.characters(exclude_categories=("Cs", "Zs", "Zl", "Zp", "Cc")), max_size=10
).filter(lambda s: not any(c.isspace() for c in s))


@given(
    project_name=SEGMENT,
    coder=TEXT.filter(str.strip),
    reviewer=TEXT.filter(str.strip),
    prefix=TEXT.filter(str.strip),
    coder_tree=SEGMENT,
    reviewer_tree=SEGMENT,
    engines=st.tuples(
        st.sampled_from(layout.ENGINES), MODEL, st.sampled_from(layout.ENGINES), MODEL
    ),
    version=VERSION,
    repo=st.one_of(st.none(), TEXT),
    loop_bin=st.one_of(st.none(), TEXT),
)
def test_every_pane_command_parses_and_round_trips(
    project_name, coder, reviewer, prefix, coder_tree, reviewer_tree, engines,
    version, repo, loop_bin,
):  # fmt: skip
    project = Path("/work") / project_name
    data = {
        "project": {
            "primary": str(project),
            "bead_prefix": prefix,
            "human": "h",
            "harness_version": version,
        },
        "ship": {"github_account": "g"},
        "coder": {"name": coder, "worktree": f"/trees/a/{coder_tree}"},
        "reviewer": {"name": reviewer, "worktree": f"/trees/b/{reviewer_tree}"},
    }
    values, errors = config._validate(data)
    assume(not errors)
    env = {k: v for k, v in (("LOOP_REPO_URL", repo), ("LOOP_BIN", loop_bin)) if v}
    chosen = {"coder": engines[:2], "reviewer": engines[2:]}
    panes = layout.pane_commands(project, values, chosen, env)
    prefix_words = layout.launcher_prefix(values, env)
    assert len(panes) == 7

    script = []
    for heading, cwd, command in panes:
        cd = shlex.split(f"cd {shlex.quote(cwd)}")
        assert cd == ["cd", cwd]
        words = shlex.split(command)
        assigns = loop_env(words)
        for name in assigns:
            assert command.count(f"{name}=") >= 1
        rest = words[len(assigns) :]
        if heading == "Beads":
            continue
        assert rest[: len(prefix_words)] == prefix_words
        sub = rest[len(prefix_words) :]
        script += [f"cd {shlex.quote(cwd)}", command]
        if sub[0] == "watch":
            agent = sub[2]
            assert sub == ["watch", "--agent", agent, "--prefix", prefix, "--tui"]
            assert assigns == {"LOOP_LOG_DIR": layout.log_dir(project, agent)}
        elif sub[0] == "queue":
            assert sub[:2] == ["queue", "--watch"] and sub[2] in (coder, reviewer)
        else:
            role = sub[1]
            assert sub == ["run", role, "--project", str(project)]
            engine, model = chosen[role]
            assert assigns == {
                "LOOP_ENGINE": engine,
                "LOOP_MODEL": model,
                "LOOP_STREAM_LOG": "1",
                "LOOP_SHOW_BEAD": "1",
                "LOOP_LOG_DIR": layout.log_dir(project, values[role]["name"]),
            }
            assert cwd == values[role]["worktree"]
        # Every leading VAR= is bare, so the pane shell reads an assignment.
        for name in assigns:
            assert re.search(rf"(^| ){name}=", command)
    script.append(layout.BEADS_LOOP)
    check = subprocess.run(
        ["bash", "-n"],
        input="\n".join(script),
        capture_output=True,
        text=True,
        check=False,
    )
    assert check.returncode == 0, check.stderr


NAME = st.text("abcdefghij0123456789._-", min_size=1, max_size=8).filter(
    lambda s: s[0].isalnum()
)

# How a process names its project: (args suffix template, owned by P?).
ARG_FORMS = [
    ("--project {p}", True),
    ("--project {p}/", True),
    ("--prompt {p}/.loop/CODER.md", True),
    ("--project {p}-other", False),
    ("--project {p}x/sub", False),
    ("--project /elsewhere", False),
    ("", False),
]
# How a process starts: (args template with {rest}, is a loop?).
COMMANDS = [
    ("loop run coder {rest}", True),
    ("/opt/bin/loop run reviewer {rest}", True),
    ("/Library/Frameworks/Python.framework/Python /v/bin/loop run coder {rest}", True),
    ("python3.13 -m loop run reviewer {rest}", True),
    ("/usr/bin/python3 {p}/.loop/run.py A {rest}", None),
    ("/usr/bin/python3 {p}-other/.loop/run.py A {rest}", True),
    ("bash run.sh A {rest}", True),
    ("-bash /x/run.sh A {rest}", True),
    ("/x/.loop/run.sh A {rest}", True),
    ("loop watch {rest}", False),
    ("vim {rest}", False),
    ("python3 -m loop queue {rest}", False),
]
# Where a process runs, relative to P: (cwd template or None, owned by P?).
CWD_FORMS = [
    (None, False),
    ("{p}", True),
    ("{p}/src", True),
    ("{p}-a", True),
    ("{p}-a/x", True),
    ("{p}-other", False),
    ("{p}-a-other", False),
    ("/elsewhere", False),
]


@given(
    name=NAME,
    procs=st.lists(
        st.tuples(
            st.sampled_from(range(len(COMMANDS))),
            st.sampled_from(range(len(ARG_FORMS))),
            st.sampled_from(range(len(CWD_FORMS))),
        ),
        max_size=6,
    ),
)
def test_running_loops_never_match_sibling_projects(name, procs):
    project = Path("/work") / name
    p = str(project)
    ps_lines, lsof, want = [], [], set()
    for i, (cmd, arg, cwd) in enumerate(procs):
        pid = 1000 + i
        template, is_loop = COMMANDS[cmd]
        rest, arg_owned = ARG_FORMS[arg]
        cwd_template, cwd_owned = CWD_FORMS[cwd]
        if is_loop is None:  # a legacy run.py inside P names P by itself
            is_loop, arg_owned = True, True
        ps_lines.append(f"{pid:>6} {template.format(p=p, rest=rest.format(p=p))}")
        if cwd_template:
            lsof += [f"p{pid}", "fcwd", f"n{cwd_template.format(p=p)}"]
        if is_loop and (arg_owned or cwd_owned):
            want.add(pid)
    ps_lines.append(f"  999 loop run coder --project {p}")  # the caller itself
    porcelain = f"worktree {p}\nHEAD 0\n\nworktree {p}-a\nHEAD 0\nbranch x\n"
    lines = layout.find_running_loops(
        project,
        ps_text="\n".join(ps_lines) + "\n",
        cwds=layout.parse_lsof("\n".join(lsof)),
        trees=layout.parse_worktrees(porcelain),
        own_pid=999,
    )
    got = {int(re.match(r"  PID (\d+)", line).group(1)) for line in lines}
    assert got == want
