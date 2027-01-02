"""loop.run: the packaged `loop run <coder|reviewer>` loop (lpe-7zg.2).

Most tests run `python -m loop.cli run ...` as a child process with fakes on
PATH: a bd with one bead in progress, a gh that prints a token, an agent CLI,
and a sleep that stops the loop with TERM at its first 30-second pause. So a
loop that reached its pause exits 143. A fake date adds an offset from a file
to the real clock. The agent names are test-a and test-b, never the names of
the live loops.
"""

import contextlib
import errno
import importlib.metadata
import io
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from hypothesis import assume, given
from hypothesis import strategies as st

from loop import cli, resources
from loop import run as loop_run
from loop.watcher.core import Session
from loop.watcher.core import label as core_label

from ._loop_toml import toml_text

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "watch"
ENGINES = loop_run.ENGINES


def write_exe(path: Path, body: str) -> None:
    path.write_text("#!/bin/bash\n" + body)
    path.chmod(0o755)


def make_project(path: Path, **values: str | None) -> Path:
    """A primary checkout with a valid .loop/loop.toml and no project.md."""
    (path / ".loop").mkdir(parents=True, exist_ok=True)
    (path / ".loop/loop.toml").write_text(
        toml_text(
            {
                "project.primary": str(path),
                "coder.name": "test-a",
                "reviewer.name": "test-b",
                "ship.github_account": "tester",
                **values,
            }
        )
    )
    return path


def setup_loop(tmp_path: Path, agent_body: str = "exit 0\n", agent="claude"):
    """The fakes, a project, and the environment for `loop run`."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    make_project(tmp_path / "proj")
    write_exe(
        bin_dir / "bd",
        'echo "$*" >>"$WORK/bd.calls"\n'
        'case "$*" in\n'
        "  note*) exit 0 ;;\n"
        '  *--status=in_progress*--json*) echo \'[{"id":"lpe-x"}]\' ;;\n'
        "  *--json*) echo '[]' ;;\n"
        "esac\n",
    )
    write_exe(bin_dir / "gh", "echo gho_token42\n")
    write_exe(bin_dir / agent, 'echo $$ >"$WORK/agent.pid"\n' + agent_body)
    write_exe(
        bin_dir / "sleep",
        'if [ "$1" = 5 ]; then\n'
        "  exec /bin/sleep 0.1\n"
        "fi\n"
        'if [ "$1" = 30 ]; then\n'
        "  kill -TERM $PPID\n"
        "  exit 0\n"
        "fi\n"
        'exec /bin/sleep "$@"\n',
    )
    write_exe(
        bin_dir / "date",
        'if [ "$1" = +%s ]; then\n'
        '  echo $(( $(/bin/date +%s) + $(cat "$WORK/offset" 2>/dev/null || echo 0) ))\n'
        "else\n"
        '  exec /bin/date "$@"\n'
        "fi\n",
    )
    return {
        "PATH": f"{bin_dir}:/usr/bin:/bin:/usr/sbin:/sbin",
        "HOME": str(tmp_path),
        "WORK": str(tmp_path),
        "LOOP_OVERLAY": "none",
        "LOOP_LOG_DIR": str(tmp_path / "logs"),
        "GIT_CEILING_DIRECTORIES": str(tmp_path.parent),
    }


def loop_cmd(tmp_path: Path, role: str = "coder", *extra: str) -> list[str]:
    project = str(tmp_path / "proj")
    return [sys.executable, "-m", "loop.cli", "run", role, "--project", project, *extra]


def run_loop(cmd, env, cwd, timeout: float = 30) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        check=False,
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def start_loop(cmd, env, cwd) -> subprocess.Popen:
    return subprocess.Popen(
        cmd,
        cwd=cwd,
        env=env,
        start_new_session=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def kill_group(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.wait()


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def wait_for(path: Path, seconds: float = 10) -> None:
    deadline = time.monotonic() + seconds
    while not path.exists():
        assert time.monotonic() < deadline, f"{path.name} never appeared"
        time.sleep(0.05)


def agent_args(tmp_path: Path) -> list[str]:
    """The arguments of the fake agent, one per line in args.txt."""
    return (tmp_path / "args.txt").read_text().split("\0")[:-1]


RECORD_ARGS = 'for a in "$@"; do printf "%s\\0" "$a"; done >"$WORK/args.txt"\n'


# --- AC1: the CLI, and the discovery of the project ---------------------------


def test_cli_lists_the_run_command():
    assert cli.COMMANDS["run"] == ("loop.run", "Run the coder or reviewer agent loop")


def test_uv_run_loop_run_coder_prints_the_prompt(tmp_path):
    project = make_project(tmp_path / "proj")
    env = {**os.environ, "LOOP_PRINT_PROMPT": "1", "LOOP_OVERLAY": "none"}
    result = subprocess.run(
        ["uv", "run", "--quiet", "loop", "run", "coder", "--project", str(project)],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.startswith(resources.read_text("CODER.md").rstrip("\n"))
    assert "CODER=test-a\n" in result.stdout


@pytest.mark.parametrize("role", ["coder", "reviewer"])
def test_each_role_runs_one_session_with_its_name(tmp_path, role):
    env = setup_loop(tmp_path, 'echo "$BEADS_ACTOR $LOOP_ENGINE" >"$WORK/who"\n')
    if role == "reviewer":
        # The reviewer's default engine is codex in the test loop.toml.
        write_exe(
            tmp_path / "bin/codex", 'echo "$BEADS_ACTOR $LOOP_ENGINE" >"$WORK/who"\n'
        )
    result = run_loop(loop_cmd(tmp_path, role), env, tmp_path)
    assert result.returncode == 143, result.stdout + result.stderr
    name, engine = ("test-a", "claude") if role == "coder" else ("test-b", "codex")
    assert (tmp_path / "who").read_text() == f"{name} {engine}\n"
    assert f"=== {name} ({role}) ===" in result.stdout


def test_an_unknown_role_is_a_usage_error(capsys):
    assert cli.main(["run", "captain"]) == 2
    assert "invalid choice" in capsys.readouterr().err


def git(*args: str, cwd: Path) -> None:
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
    )


def primary_with_worktree(tmp_path: Path, **values: str) -> Path:
    """A git repository with a .loop/loop.toml, and a worktree of it at wt/.
    Returns the resolved primary checkout."""
    primary = tmp_path / "primary"
    primary.mkdir()
    git("init", "-q", cwd=primary)
    git("commit", "-q", "--allow-empty", "-m", "init", cwd=primary)
    git("worktree", "add", "-q", str(tmp_path / "wt"), cwd=primary)
    return make_project(primary.resolve(), **values)


PRINT_ENV = {"LOOP_PRINT_PROMPT": "1", "LOOP_OVERLAY": "none"}
LOOP_RUN_CODER = [sys.executable, "-m", "loop.cli", "run", "coder"]


def test_a_worktree_finds_the_primary_loop_toml(tmp_path):
    primary = primary_with_worktree(tmp_path)
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), **PRINT_ENV}
    result = run_loop(LOOP_RUN_CODER, env, tmp_path / "wt")
    assert result.returncode == 0, result.stdout + result.stderr
    assert f"PRIMARY={primary}\n" in result.stdout


def test_project_may_name_a_worktree_of_the_primary(tmp_path):
    primary_with_worktree(tmp_path, **{"coder.name": "x-1"})
    env = {"PATH": os.environ["PATH"], **PRINT_ENV}
    result = run_loop(
        [*LOOP_RUN_CODER, "--project", str(tmp_path / "wt")], env, tmp_path
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "CODER=x-1\n" in result.stdout


def test_outside_a_git_repository_the_loop_exits_1_without_a_traceback(tmp_path):
    env = {
        "PATH": os.environ["PATH"],
        "GIT_CEILING_DIRECTORIES": str(tmp_path.parent),
    }
    result = run_loop(LOOP_RUN_CODER, env, tmp_path)
    assert result.returncode == 1
    assert "ERROR: not inside a git repository" in result.stdout + result.stderr
    assert "Traceback" not in result.stderr


def test_an_invalid_loop_toml_stops_the_loop(tmp_path):
    env = setup_loop(tmp_path)
    (tmp_path / "proj/.loop/loop.toml").write_text("[coder]\n")
    result = run_loop(loop_cmd(tmp_path), env, tmp_path)
    assert result.returncode == 1
    assert "missing required key" in result.stderr
    assert not (tmp_path / "agent.pid").exists()


# --- AC2: the prompt ------------------------------------------------------


def print_prompt(tmp_path: Path, env: dict, *extra: str, role="coder"):
    env = {**env, "LOOP_PRINT_PROMPT": "1"}
    return run_loop(loop_cmd(tmp_path, role, *extra), env, tmp_path)


def roles_of(tmp_path: Path) -> str:
    from loop import config

    values = config.load(tmp_path / "proj/.loop/loop.toml")
    return config.roles_block(values)


@pytest.mark.parametrize("role", ["coder", "reviewer"])
def test_the_bundled_prompt_is_the_default(tmp_path, role):
    env = setup_loop(tmp_path)
    result = print_prompt(tmp_path, env, role=role)
    assert result.returncode == 0, result.stdout + result.stderr
    bundled = resources.read_text(f"{role.upper()}.md").rstrip("\n")
    assert result.stdout == f"{bundled}\n\n{roles_of(tmp_path)}\n"


def test_a_local_prompt_overrides_the_bundled_one(tmp_path):
    env = setup_loop(tmp_path)
    (tmp_path / "proj/.loop/CODER.md").write_text("local coder\n\n")
    result = print_prompt(tmp_path, env)
    assert result.stdout == f"local coder\n\n{roles_of(tmp_path)}\n"


def test_prompt_overrides_the_local_prompt(tmp_path):
    env = setup_loop(tmp_path)
    (tmp_path / "proj/.loop/CODER.md").write_text("local coder\n")
    (tmp_path / "mine.md").write_text("explicit\n")
    result = print_prompt(tmp_path, env, "--prompt", str(tmp_path / "mine.md"))
    assert result.stdout == f"explicit\n\n{roles_of(tmp_path)}\n"


@pytest.mark.parametrize("make", ["missing", "directory"])
def test_a_prompt_that_is_no_file_stops_the_loop(tmp_path, make):
    env = setup_loop(tmp_path)
    target = tmp_path / "mine.md"
    if make == "directory":
        target.mkdir()
    result = print_prompt(tmp_path, env, "--prompt", str(target))
    assert result.returncode == 1
    assert "ERROR:" in result.stdout
    assert "Traceback" not in result.stderr


def test_the_project_overlay_is_appended_by_default(tmp_path):
    env = setup_loop(tmp_path)
    del env["LOOP_OVERLAY"]
    (tmp_path / "proj/.loop/project.md").write_text("# Project\n\nfacts\n")
    (tmp_path / "proj/.loop/CODER.md").write_text("base\n")
    result = print_prompt(tmp_path, env)
    assert result.stdout == f"base\n\n# Project\n\nfacts\n\n{roles_of(tmp_path)}\n"


def test_a_missing_overlay_stops_the_loop(tmp_path):
    env = setup_loop(tmp_path)
    del env["LOOP_OVERLAY"]
    result = print_prompt(tmp_path, env)
    assert result.returncode == 1
    assert "project overlay" in result.stdout


def test_loop_overlay_names_another_overlay(tmp_path):
    env = setup_loop(tmp_path)
    (tmp_path / "other.md").write_text("other\n")
    (tmp_path / "proj/.loop/CODER.md").write_text("base\n")
    env["LOOP_OVERLAY"] = str(tmp_path / "other.md")
    result = print_prompt(tmp_path, env)
    assert result.stdout == f"base\n\nother\n\n{roles_of(tmp_path)}\n"


def test_the_prompt_is_read_again_before_each_session(tmp_path):
    project = make_project(tmp_path / "proj")
    roles = "## Roles and paths"
    first = loop_run.build_prompt(project, "coder", None, None, roles)
    assert first == resources.read_text("CODER.md").rstrip("\n") + f"\n\n{roles}\n"
    (project / ".loop/CODER.md").write_text("added\n")
    assert loop_run.build_prompt(project, "coder", None, None, roles) == (
        f"added\n\n{roles}\n"
    )
    (project / ".loop/CODER.md").unlink()
    assert loop_run.build_prompt(project, "coder", None, None, roles) == first


def test_the_agent_gets_the_prompt_that_print_prompt_prints(tmp_path):
    env = setup_loop(tmp_path, RECORD_ARGS)
    (tmp_path / "proj/.loop/CODER.md").write_text("base\n")
    printed = print_prompt(tmp_path, env).stdout
    result = run_loop(loop_cmd(tmp_path), env, tmp_path)
    assert result.returncode == 143, result.stdout + result.stderr
    args = agent_args(tmp_path)
    assert args[args.index("-p") + 1] == printed


# UTF-8 text: no surrogates, as a file that holds UTF-8 gives it.
TEXT = st.text(st.characters(exclude_categories=["Cs"]))


def strip(text: str) -> str:
    return text.replace("\0", "").rstrip("\n")


@given(
    explicit=st.none() | TEXT,
    local=st.none() | TEXT,
    overlay=st.none() | TEXT,
    role=st.sampled_from(["coder", "reviewer"]),
    roles=TEXT,
)
def test_prompt_precedence_and_assembly(explicit, local, overlay, role, roles):
    """--prompt, else the local .loop/<ROLE>.md, else the bundled prompt; then
    the overlay when there is one, then the Roles and paths block."""
    with tempfile.TemporaryDirectory() as tmp:
        project = Path(tmp)
        (project / ".loop").mkdir()
        role_file = f"{role.upper()}.md"
        prompt_file = overlay_file = None
        if explicit is not None:
            prompt_file = project / "explicit.md"
            prompt_file.write_text(explicit, encoding="utf-8")
        if local is not None:
            (project / ".loop" / role_file).write_text(local, encoding="utf-8")
        if overlay is not None:
            overlay_file = project / "overlay.md"
            overlay_file.write_text(overlay, encoding="utf-8")

        got = loop_run.build_prompt(project, role, prompt_file, overlay_file, roles)

    if explicit is not None:
        base = explicit
    elif local is not None:
        base = local
    else:
        base = resources.read_text(role_file)
    parts = [strip(base)]
    if overlay is not None:
        parts.append(strip(overlay))
    parts.append(roles.rstrip("\n"))
    assert got == "\n\n".join(parts) + "\n"
    assert "\0" not in got.replace(roles, "")


# --- AC3: engines, the account, the watchdog, signals and the log -----------


def run_engine(tmp_path: Path, engine: str, env_extra: dict, agent_body: str = ""):
    env = setup_loop(tmp_path, agent_body + RECORD_ARGS, agent=engine)
    env.update(env_extra)
    return run_loop(loop_cmd(tmp_path), env, tmp_path)


def test_claude_gets_its_flags_and_the_disallowed_tools(tmp_path):
    result = run_engine(tmp_path, "claude", {"LOOP_EFFORT": "high"})
    assert result.returncode == 143, result.stdout + result.stderr
    args = agent_args(tmp_path)
    assert args[0] == "-p"
    assert args[2:] == [
        "--model",
        "claude-opus-5-5",
        "--effort",
        "high",
        "--dangerously-skip-permissions",
        "--disallowedTools",
        "ScheduleWakeup",
        "CronCreate",
        "--verbose",
        "--output-format",
        "stream-json",
    ]


def test_codex_gets_its_flags(tmp_path):
    env_extra = {"LOOP_ENGINE": "codex", "LOOP_MODEL": "gpt-5.5", "LOOP_EFFORT": "low"}
    result = run_engine(tmp_path, "codex", env_extra)
    assert result.returncode == 143, result.stdout + result.stderr
    args = agent_args(tmp_path)
    assert args[:-1] == [
        "exec",
        "--json",
        "--dangerously-bypass-approvals-and-sandbox",
        "-m",
        "gpt-5.5",
        "-c",
        "model_reasoning_effort=low",
    ]


def test_agy_gets_its_flags(tmp_path):
    result = run_engine(tmp_path, "agy", {"LOOP_ENGINE": "agy"})
    assert result.returncode == 143, result.stdout + result.stderr
    args = agent_args(tmp_path)
    assert args[0] == "-p"
    assert args[2:] == [
        "--dangerously-skip-permissions",
        "--output-format",
        "stream-json",
    ]


def test_fw_is_checked_and_gets_the_model_before_the_separator(tmp_path):
    body = '[ "$3" = --check ] && { echo checked >>"$WORK/fw.checks"; exit 0; }\n'
    env_extra = {"LOOP_ENGINE": "fw", "LOOP_MODEL": "deepseek-flash-latest[1m]"}
    result = run_engine(tmp_path, "fw", env_extra, body)
    assert result.returncode == 143, result.stdout + result.stderr
    assert (tmp_path / "fw.checks").read_text() == "checked\n"
    args = agent_args(tmp_path)
    assert args[:4] == ["--model", "deepseek-flash-latest[1m]", "--", "-p"]
    assert args[5:] == [
        "--dangerously-skip-permissions",
        "--disallowedTools",
        "ScheduleWakeup",
        "CronCreate",
        "--verbose",
        "--output-format",
        "stream-json",
    ]


def test_a_failing_fw_check_stops_the_loop(tmp_path):
    body = '[ "$3" = --check ] && { echo "no key" >&2; exit 1; }\n'
    env_extra = {"LOOP_ENGINE": "fw", "LOOP_MODEL": "m"}
    result = run_engine(tmp_path, "fw", env_extra, body)
    assert result.returncode == 1
    assert "ERROR: fw --model m --check failed:\nno key\n" in result.stdout
    assert not (tmp_path / "args.txt").exists()


@pytest.mark.parametrize(
    "model, provider",
    [
        ("claude-opus-5-5", ["--provider", "anthropic"]),
        ("gpt-5.5", ["--provider", "openai-responses"]),
        (
            "gemini-4-hydrogen",
            [
                "--provider",
                "openai-chat",
                "--api-base",
                "https://generativelanguage.googleapis.com/v1beta/openai",
                "--api-key-env",
                "GEMINI_API_KEY",
            ],
        ),
    ],
)
def test_freehand_picks_the_provider_from_the_model(tmp_path, model, provider):
    env_extra = {"LOOP_ENGINE": "freehand", "LOOP_MODEL": model, "GEMINI_API_KEY": "k"}
    result = run_engine(tmp_path, "freehand", env_extra)
    assert result.returncode == 143, result.stdout + result.stderr
    args = agent_args(tmp_path)
    assert args[0] == "-p"
    assert args[2:] == ["--model", model, *provider, "--json"]


def test_freehand_with_gemini_needs_the_key(tmp_path):
    env_extra = {"LOOP_ENGINE": "freehand", "LOOP_MODEL": "gemini-4-hydrogen"}
    result = run_engine(tmp_path, "freehand", env_extra)
    assert result.returncode == 1
    assert "needs GEMINI_API_KEY" in result.stdout


def test_freehand_with_an_unknown_prefix_stops_the_loop(tmp_path):
    env_extra = {"LOOP_ENGINE": "freehand", "LOOP_MODEL": "llama-9"}
    result = run_engine(tmp_path, "freehand", env_extra)
    assert result.returncode == 1
    assert "cannot choose a provider" in result.stdout


@pytest.mark.parametrize("engine", ["fw", "freehand"])
def test_fw_and_freehand_need_a_model(tmp_path, engine):
    result = run_engine(tmp_path, engine, {"LOOP_ENGINE": engine})
    assert result.returncode == 1
    assert f"LOOP_ENGINE={engine} needs LOOP_MODEL" in result.stdout


def test_an_unknown_engine_stops_the_loop(tmp_path):
    result = run_engine(tmp_path, "claude", {"LOOP_ENGINE": "gpt"})
    assert result.returncode == 1
    assert "LOOP_ENGINE must be" in result.stdout


def test_an_invalid_effort_stops_the_loop(tmp_path):
    result = run_engine(tmp_path, "claude", {"LOOP_EFFORT": "max"})
    assert result.returncode == 1
    assert "LOOP_EFFORT must be" in result.stdout


def test_the_reviewer_keeps_its_model_on_its_own_engine(tmp_path):
    env = setup_loop(tmp_path, RECORD_ARGS, agent="codex")
    result = run_loop(loop_cmd(tmp_path, "reviewer"), env, tmp_path)
    assert result.returncode == 143, result.stdout + result.stderr
    args = agent_args(tmp_path)
    assert args[args.index("-m") + 1] == "gpt-5.5"


def test_the_reviewer_drops_its_model_when_loop_engine_switches(tmp_path):
    env = setup_loop(tmp_path, RECORD_ARGS)
    env["LOOP_ENGINE"] = "claude"
    result = run_loop(loop_cmd(tmp_path, "reviewer"), env, tmp_path)
    assert result.returncode == 143, result.stdout + result.stderr
    args = agent_args(tmp_path)
    assert args[args.index("--model") + 1] == "claude-sonnet-5-5"


MODELS = st.text(st.characters(exclude_categories=["Cs"]), max_size=20)


@given(
    role=st.sampled_from(["coder", "reviewer"]),
    role_engine=st.sampled_from(ENGINES),
    role_model=MODELS,
    env_engine=st.sampled_from(("", *ENGINES)),
    env_model=MODELS,
)
def test_engine_and_model_resolution(
    role, role_engine, role_model, env_engine, env_model
):
    engine = env_engine or role_engine
    try:
        got_engine, model = loop_run.resolve_engine_model(
            role, role_engine, role_model, env_engine, env_model
        )
    except loop_run.ResolveError as error:
        # Only fw and freehand refuse, and only when no model applies.
        assert engine in ("fw", "freehand")
        assert not env_model
        assert engine != role_engine or not role_model
        assert f"LOOP_ENGINE={engine} needs LOOP_MODEL" in str(error)
        return
    assert got_engine == engine
    if env_model:
        assert model == env_model
        return
    inherited = role_model if engine == role_engine else ""
    if engine != role_engine and role_model not in ("", loop_run.CLAUDE_MODELS[role]):
        # A model of one engine never leaks into another.
        assert model != role_model
    if inherited:
        assert model == inherited
    elif engine == "claude":
        assert model == loop_run.CLAUDE_MODELS[role]
    else:
        assert engine in ("codex", "agy")
        assert model == ""


def test_an_unknown_engine_is_a_resolve_error():
    with pytest.raises(loop_run.ResolveError, match="LOOP_ENGINE must be"):
        loop_run.resolve_engine_model("coder", "claude", "", "gpt", "")


def test_the_claude_defaults_per_role():
    assert loop_run.CLAUDE_MODELS == {
        "coder": "claude-opus-5-5",
        "reviewer": "claude-sonnet-5-5",
    }


# The GitHub account.


def ssh_project(tmp_path: Path, url: str) -> None:
    project = tmp_path / "proj"
    git("init", "-q", cwd=project)
    git("remote", "add", "origin", url, cwd=project)


def test_gh_token_of_the_account_is_exported(tmp_path):
    env = setup_loop(tmp_path, 'echo "$GH_TOKEN" >"$WORK/token"\n')
    write_exe(tmp_path / "bin/gh", 'echo "$*" >"$WORK/gh.args"\necho gho_pinned\n')
    result = run_loop(loop_cmd(tmp_path), env, tmp_path)
    assert result.returncode == 143, result.stdout + result.stderr
    assert (tmp_path / "gh.args").read_text() == "auth token --user tester\n"
    assert (tmp_path / "token").read_text() == "gho_pinned\n"
    assert "gho_pinned" not in result.stdout


def test_no_gh_token_stops_the_loop(tmp_path):
    env = setup_loop(tmp_path)
    write_exe(tmp_path / "bin/gh", "exit 1\n")
    result = run_loop(loop_cmd(tmp_path), env, tmp_path)
    assert result.returncode == 1
    assert "gh has no token for the GitHub account tester" in result.stdout


@pytest.mark.parametrize(
    "url, ssh_args",
    [
        ("git@github.com:o/r.git", ["-T", "-o", "BatchMode=yes"]),
        ("ssh://git@example.com:2222/o/r.git", ["-T", "-p", "2222", "-o"]),
    ],
)
def test_ssh_origin_of_the_project_must_greet_the_account(tmp_path, url, ssh_args):
    """From outside the project, --project still checks the project's origin."""
    env = setup_loop(tmp_path)
    ssh_project(tmp_path, url)
    write_exe(
        tmp_path / "bin/ssh",
        'echo "$*" >"$WORK/ssh.args"\necho "Hi tester! You have shell access."\n'
        "exit 1\n",
    )
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    result = run_loop(loop_cmd(tmp_path), env, outside)
    assert result.returncode == 143, result.stdout + result.stderr
    assert (tmp_path / "ssh.args").read_text().split()[: len(ssh_args)] == ssh_args


def test_ssh_as_another_account_stops_the_loop(tmp_path):
    env = setup_loop(tmp_path)
    ssh_project(tmp_path, "git@github.com:o/r.git")
    write_exe(tmp_path / "bin/ssh", 'echo "Hi someone! ok"\nexit 1\n')
    result = run_loop(loop_cmd(tmp_path), env, tmp_path)
    assert result.returncode == 1
    assert "over SSH as 'someone', but GITHUB_ACCOUNT is 'tester'" in result.stdout
    assert not (tmp_path / "agent.pid").exists()


def test_an_https_origin_needs_no_ssh_check(tmp_path):
    env = setup_loop(tmp_path)
    ssh_project(tmp_path, "https://github.com/o/r.git")
    write_exe(tmp_path / "bin/ssh", ': >"$WORK/ssh.called"\nexit 1\n')
    result = run_loop(loop_cmd(tmp_path), env, tmp_path)
    assert result.returncode == 143, result.stdout + result.stderr
    assert not (tmp_path / "ssh.called").exists()


# The watchdog.


def test_the_watchdog_stops_a_session_that_runs_too_long(tmp_path):
    env = setup_loop(tmp_path, "exec /bin/sleep 300\n")
    env["LOOP_SESSION_TIMEOUT"] = "1s"
    start = time.monotonic()
    result = run_loop(loop_cmd(tmp_path), env, tmp_path)
    assert "claude session timed out after 1s" in result.stdout, result.stderr
    assert time.monotonic() - start < 10
    assert not alive(int((tmp_path / "agent.pid").read_text()))


def test_the_watchdog_counts_time_the_clock_jumped(tmp_path):
    env = setup_loop(tmp_path, "exec /bin/sleep 300\n")
    env["LOOP_SESSION_TIMEOUT"] = "1h"
    proc = subprocess.Popen(
        loop_cmd(tmp_path),
        cwd=tmp_path,
        env=env,
        start_new_session=True,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        wait_for(tmp_path / "agent.pid")
        (tmp_path / "offset").write_text("3700\n")
        out, _ = proc.communicate(timeout=20)
    finally:
        kill_group(proc)
    assert "claude session timed out after 1h" in out


ORPHAN = (
    "perl -e 'use POSIX; if (!fork) { POSIX::setsid();"
    ' open F, ">$ENV{WORK}/orphan.pid"; print F $$; close F;'
    ' open STDERR, ">/dev/null"; exec "/bin/sleep", "300" }\'\n'
)


@pytest.mark.parametrize("agent", ["exits at once", "hangs as well"])
def test_the_limit_ends_a_session_whose_stdout_a_setsid_child_holds(tmp_path, agent):
    body = ORPHAN + (
        "exit 0\n" if agent == "exits at once" else "exec /bin/sleep 301\n"
    )
    env = setup_loop(tmp_path, body)
    env["LOOP_SESSION_TIMEOUT"] = "1s"
    try:
        result = run_loop(loop_cmd(tmp_path), env, tmp_path)
    finally:
        orphan = tmp_path / "orphan.pid"
        if orphan.exists():
            try:
                os.kill(int(orphan.read_text()), signal.SIGKILL)
            except ProcessLookupError:
                pass
    assert "claude session timed out after 1s\n" in result.stdout, result.stderr
    assert result.returncode == 143


@pytest.mark.parametrize("value", ["0", "0s", "0h"])
def test_a_zero_timeout_means_no_limit(tmp_path, value):
    env = setup_loop(tmp_path)
    env["LOOP_SESSION_TIMEOUT"] = value
    result = run_loop(loop_cmd(tmp_path), env, tmp_path)
    assert result.returncode == 143
    assert "timeout  none\n" in result.stdout


def test_an_invalid_timeout_stops_the_loop(tmp_path):
    env = setup_loop(tmp_path)
    env["LOOP_SESSION_TIMEOUT"] = "1.5h"
    result = run_loop(loop_cmd(tmp_path), env, tmp_path)
    assert result.returncode == 1
    assert "LOOP_SESSION_TIMEOUT" in result.stdout


# Signals.


@pytest.mark.parametrize(
    "signum, code, group",
    [
        (signal.SIGINT, 130, True),
        (signal.SIGTERM, 143, False),
        (signal.SIGHUP, 129, False),
    ],
)
def test_signals_stop_the_session_group_with_their_code(tmp_path, signum, code, group):
    env = setup_loop(
        tmp_path,
        'perl -e \'$SIG{INT} = "DEFAULT";'
        ' open F, ">$ENV{WORK}/perl.ready"; close F; sleep 300\' &\n'
        "exec /bin/sleep 301\n",
    )
    proc = start_loop(loop_cmd(tmp_path), env, tmp_path)
    try:
        wait_for(tmp_path / "perl.ready")
        session = int((tmp_path / "agent.pid").read_text())
        # Ctrl-C reaches the loop's group, not the session's own group.
        if group:
            os.killpg(proc.pid, signum)
        else:
            os.kill(proc.pid, signum)
        assert proc.wait(timeout=20) == code
    finally:
        kill_group(proc)
    with pytest.raises(ProcessLookupError):
        os.killpg(session, 0)


def test_main_restores_the_signal_handlers(tmp_path, monkeypatch, capsys):
    project = make_project(tmp_path / "proj")
    for name in ("LOOP_ENGINE", "BEADS_ACTOR"):
        monkeypatch.setenv(name, "")
    monkeypatch.setenv("LOOP_PRINT_PROMPT", "1")
    monkeypatch.setenv("LOOP_OVERLAY", "none")
    before = {s: signal.getsignal(s) for s in loop_run.EXIT_CODES}
    loop_run.STOP_CODE = 130  # left over from an earlier run in this process
    assert loop_run.main(["coder", "--project", str(project)]) == 0
    assert loop_run.main(["coder", "--project", str(project)]) == 0
    assert {s: signal.getsignal(s) for s in loop_run.EXIT_CODES} == before
    assert capsys.readouterr().out.count("CODER=test-a") == 2


def test_main_works_with_string_streams(tmp_path, monkeypatch):
    project = make_project(tmp_path / "proj")
    for name in ("LOOP_ENGINE", "BEADS_ACTOR"):
        monkeypatch.setenv(name, "")
    monkeypatch.setenv("LOOP_PRINT_PROMPT", "1")
    monkeypatch.setenv("LOOP_OVERLAY", "none")
    out = io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(sys, "stderr", io.StringIO())
    assert loop_run.main(["coder", "--project", str(project)]) == 0
    assert "CODER=test-a" in out.getvalue()


# The log.


def test_a_log_folder_that_is_not_writable_does_not_stop_the_loop(tmp_path):
    env = setup_loop(tmp_path, "echo hello\nexit 3\n")
    logs = tmp_path / "logs"
    logs.mkdir()
    logs.chmod(0o555)
    env["LOOP_LOG_DIR"] = str(logs)
    try:
        result = run_loop(loop_cmd(tmp_path), env, tmp_path)
    finally:
        logs.chmod(0o755)
    assert "hello\nclaude exited with 3\n" in result.stdout, result.stderr
    assert "Permission denied" in result.stderr
    assert result.returncode == 143


def test_the_stream_log_starts_with_the_session_line(tmp_path):
    env = setup_loop(tmp_path, "printf '\\377abc\\n'\n")
    result = subprocess.run(
        loop_cmd(tmp_path),
        check=False,
        cwd=tmp_path,
        env=env,
        capture_output=True,
        timeout=30,
    )
    assert b"\xffabc\nclaude exited with 0\n" in result.stdout, result.stderr
    first, rest = (tmp_path / "logs/current.jsonl").read_bytes().split(b"\n", 1)
    assert first.startswith(b'{"type":"loop.session","engine":"claude",')
    assert rest == b"\xffabc\n"


class FullDisk(io.RawIOBase):
    """A file on a full disk: every write fails with ENOSPC."""

    def writable(self) -> bool:
        return True

    def write(self, _data) -> int:
        raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))


@pytest.mark.parametrize("buffer_size", [8, io.DEFAULT_BUFFER_SIZE])
def test_a_full_disk_during_the_log_does_not_stop_the_session(
    tmp_path, monkeypatch, capfd, buffer_size
):
    log = io.BufferedWriter(FullDisk(), buffer_size=buffer_size)
    monkeypatch.setattr(loop_run, "open_log", lambda _path: log)
    loop = SimpleNamespace(session_limit=60)
    cmd = ["/bin/sh", "-c", "printf 'hello, full disk\\n'; exit 3"]

    code = loop_run.Loop.run_session(loop, cmd, str(tmp_path / "session.jsonl"))

    assert code == 3
    assert log.closed
    out, err = capfd.readouterr()
    assert out == "hello, full disk\n"
    assert os.strerror(errno.ENOSPC) in err


# The startup block.


def test_the_startup_block_names_the_bundled_prompt_and_the_version(tmp_path):
    env = setup_loop(tmp_path)
    result = run_loop(loop_cmd(tmp_path), env, tmp_path)
    version = importlib.metadata.version("loop-engineering")
    assert "=== test-a (coder) ===\n" in result.stdout
    assert "harness  cc/claude-opus-5-5\n" in result.stdout
    assert "ship     pr, as tester\n" in result.stdout
    assert "prompt   bundled CODER.md + no overlay\n" in result.stdout
    assert f"version  {version}\n" in result.stdout


def test_the_startup_block_names_a_local_prompt(tmp_path):
    env = setup_loop(tmp_path)
    del env["LOOP_OVERLAY"]
    (tmp_path / "proj/.loop/CODER.md").write_text("local\n")
    (tmp_path / "proj/.loop/project.md").write_text("facts\n")
    result = run_loop(loop_cmd(tmp_path), env, tmp_path)
    assert "prompt   .loop/CODER.md + .loop/project.md\n" in result.stdout


@pytest.mark.parametrize("log_dir", [None, ""])
def test_the_log_dir_defaults_to_tmp_loop_sessions(
    tmp_path, monkeypatch, capsys, log_dir
):
    env = setup_loop(tmp_path)
    for name in ("LOOP_ENGINE", "BEADS_ACTOR", "GH_TOKEN"):
        monkeypatch.setenv(name, "")
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    if log_dir is None:
        monkeypatch.delenv("LOOP_LOG_DIR")
    else:
        monkeypatch.setenv("LOOP_LOG_DIR", log_dir)
    loop = loop_run.Loop("coder", tmp_path / "proj")
    loop.startup()
    assert loop.log_dir == "/tmp/loop-sessions"
    out = capsys.readouterr().out
    assert "logs     /tmp/loop-sessions\n" in out
    assert "logs     off" not in out


def test_the_startup_block_always_names_the_log_dir(tmp_path):
    env = setup_loop(tmp_path)
    result = run_loop(loop_cmd(tmp_path), env, tmp_path)
    assert f"logs     {tmp_path / 'logs'}\n" in result.stdout
    assert "logs     off" not in result.stdout
    assert (tmp_path / "logs/current.jsonl").is_symlink()


# --- AC4: the cost note ---------------------------------------------------


COST_LOOP = SimpleNamespace(agent="Ralph", values={"BEAD_PREFIX": "lpe"})


@pytest.fixture
def fake_bd(tmp_path, monkeypatch) -> Path:
    """A bd and a uv on PATH that record their calls. Returns bd.calls."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    write_exe(bin_dir / "bd", 'printf "%s\\n" "$*" >>"$WORK/bd.calls"\n')
    write_exe(bin_dir / "uv", ': >"$WORK/uv.called"\nexit 1\n')
    monkeypatch.setenv("PATH", f"{bin_dir}:/usr/bin:/bin")
    monkeypatch.setenv("WORK", str(tmp_path))
    return tmp_path / "bd.calls"


def test_the_cost_note_is_written_in_process(tmp_path, fake_bd, capsys):
    loop_run.Loop.record_cost(COST_LOOP, str(FIXTURES / "claude.jsonl"), [])

    note = (
        "Session cost: Ralph, cc/claude-opus-5-5, $1.23 est., 7m05s wall, 9 turns,"
        " 2.4k out, 0.3k think, 17k ctx"
    )
    assert fake_bd.read_text() == f"note lpe-abc {note}\n"
    assert not (tmp_path / "uv.called").exists()
    assert f"Cost note on lpe-abc: {note}" in capsys.readouterr().out


def test_the_cost_note_falls_back_to_the_one_held_bead(tmp_path, fake_bd):
    from loop.watcher.summary import summarize

    log = tmp_path / "s.jsonl"
    # A claude log that names no bead: every line that names one is dropped.
    lines = (FIXTURES / "claude.jsonl").read_text().splitlines()
    log.write_text("\n".join(x for x in lines if "lpe-" not in x) + "\n")
    summary = summarize(log, "Ralph", prefix="lpe")
    assert summary["note"] is not None
    assert summary["bead"] is None

    loop_run.Loop.record_cost(COST_LOOP, str(log), ["lpe-held"])
    assert fake_bd.read_text().startswith("note lpe-held ")

    fake_bd.unlink()
    loop_run.Loop.record_cost(COST_LOOP, str(log), ["lpe-a", "lpe-b"])
    assert not fake_bd.exists()


def test_a_summary_that_raises_only_warns(tmp_path, monkeypatch, capsys):
    from loop.watcher import summary

    def boom(*_args, **_kw):
        raise RuntimeError("bad log")

    monkeypatch.setattr(summary, "summarize", boom)
    loop_run.Loop.record_cost(COST_LOOP, str(tmp_path / "s.jsonl"), ["lpe-x"])
    assert "WARNING:" in capsys.readouterr().out


def test_a_streamed_session_gets_a_cost_note(tmp_path):
    fixture = FIXTURES / "claude.jsonl"
    # The fixture's own session line is skipped: the loop writes its own.
    env = setup_loop(tmp_path, f"tail -n +2 '{fixture}'\n")
    result = run_loop(loop_cmd(tmp_path), env, tmp_path)
    assert result.returncode == 143, result.stdout + result.stderr
    calls = (tmp_path / "bd.calls").read_text().splitlines()
    notes = [c for c in calls if c.startswith("note ")]
    assert len(notes) == 1
    assert re.fullmatch(
        r"note lpe-abc Session cost: test-a, cc/claude-opus-5-5, .*", notes[0]
    )


# --- AC5: properties of duration_seconds and copy_output --------------------

MULT = {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}


@given(st.integers(0, 10**12), st.sampled_from(sorted(MULT)))
def test_duration_seconds_parses_each_form(number, suffix):
    assert loop_run.duration_seconds(f"{number}{suffix}") == number * MULT[suffix]


@given(st.text())
def test_duration_seconds_rejects_anything_else(text):
    assume(re.fullmatch(r"[0-9]+[smhd]?", text) is None)
    assert loop_run.duration_seconds(text) is None


class Chunks:
    """A source whose read1 returns one chunk per call, then b""."""

    def __init__(self, chunks: list[bytes]) -> None:
        self.chunks = list(chunks)

    def read1(self, _size: int) -> bytes:
        return self.chunks.pop(0) if self.chunks else b""


class Breaks(io.BytesIO):
    """A sink that fails with ENOSPC from write number N on."""

    name = "broken-sink"

    def __init__(self, n: int) -> None:
        super().__init__()
        self.n = n

    def write(self, data) -> int:
        self.n -= 1
        if self.n < 0:
            raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
        return super().write(data)


@given(st.lists(st.binary(min_size=1)), st.integers(0, 20))
def test_copy_output_copies_every_byte_to_every_working_sink(chunks, breaks_at):
    good, other, broken = io.BytesIO(), io.BytesIO(), Breaks(breaks_at)
    stderr = io.StringIO()
    with contextlib.redirect_stderr(stderr):
        loop_run.copy_output(Chunks(chunks), [good, broken, other])
    data = b"".join(chunks)
    assert good.getvalue() == data
    assert other.getvalue() == data
    assert broken.getvalue() == b"".join(chunks[:breaks_at])
    assert ("broken-sink" in stderr.getvalue()) == (len(chunks) > breaks_at)


# --- AC6: the package reads no legacy harness file ---------------------------


def test_the_package_runs_no_watch_py_and_reads_no_harness_stamp():
    text = (ROOT / "src/loop/run.py").read_text()
    assert "watch.py" not in text
    assert "HARNESS_VERSION" not in text


# --- keep-awake, pauses, exit codes, labels and engine flags ------------------


def counting_sleep(tmp_path: Path, on_pause: str) -> None:
    """A fake sleep that counts its 30-second pauses in $WORK/pauses, with $n
    as the count, and then runs ON_PAUSE. Other sleeps run for real."""
    write_exe(
        tmp_path / "bin/sleep",
        '[ "$1" = 30 ] || exec /bin/sleep "$@"\n'
        'n=$(( $(cat "$WORK/pauses" 2>/dev/null || echo 0) + 1 ))\n'
        'echo "$n" >"$WORK/pauses"\n' + on_pause,
    )


def test_keep_awake_runs_the_session_under_caffeinate(tmp_path):
    env = setup_loop(tmp_path)
    write_exe(
        tmp_path / "bin/caffeinate",
        'echo "$@" >"$WORK/caffeinate.args"\nshift\nexec "$@"\n',
    )
    env["LOOP_KEEP_AWAKE"] = "1"
    result = run_loop(loop_cmd(tmp_path), env, tmp_path)
    assert "claude exited with 0" in result.stdout, result.stdout + result.stderr
    args = (tmp_path / "caffeinate.args").read_text().split()
    assert args[:3] == ["-i", "claude", "-p"]


def test_keep_awake_without_caffeinate_warns_and_continues(tmp_path):
    env = setup_loop(tmp_path)
    # /usr/bin holds caffeinate, so link every other tool it holds.
    usr_bin = tmp_path / "usr-bin"
    usr_bin.mkdir()
    for tool in Path("/usr/bin").iterdir():
        if tool.name != "caffeinate":
            (usr_bin / tool.name).symlink_to(tool)
    env["PATH"] = f"{tmp_path / 'bin'}:{usr_bin}:/bin"
    if shutil.which("caffeinate", path=env["PATH"]):
        pytest.skip("caffeinate is on the reduced PATH on this machine")
    env["LOOP_KEEP_AWAKE"] = "1"
    result = run_loop(loop_cmd(tmp_path), env, tmp_path)
    assert result.stdout.count("WARNING: caffeinate not found") == 1
    assert "claude exited with 0" in result.stdout


def test_keep_awake_is_off_by_default(tmp_path):
    env = setup_loop(tmp_path)
    write_exe(tmp_path / "bin/caffeinate", 'touch "$WORK/caffeinate.args"\n')
    result = run_loop(loop_cmd(tmp_path), env, tmp_path)
    assert "claude exited with 0" in result.stdout
    assert not (tmp_path / "caffeinate.args").exists()


def test_a_killed_sleep_does_not_end_the_loop(tmp_path):
    env = setup_loop(tmp_path)
    write_exe(tmp_path / "bin/bd", "echo '[]'\n")
    # The first pause kills itself with SIGKILL, the third stops the loop.
    counting_sleep(
        tmp_path, 'case "$n" in\n  1) kill -9 $$ ;;\n  3) kill -TERM $PPID ;;\nesac\n'
    )
    result = run_loop(loop_cmd(tmp_path), env, tmp_path)
    assert (tmp_path / "pauses").read_text() == "3\n"
    assert result.stdout.count("No beads for test-a") == 3
    assert result.returncode == 143


def test_a_session_that_a_signal_killed_reports_128_plus_n(tmp_path):
    env = setup_loop(tmp_path, "kill -KILL $$\n")
    result = run_loop(loop_cmd(tmp_path), env, tmp_path)
    assert "claude exited with 137" in result.stdout, result.stdout + result.stderr


@pytest.mark.parametrize("engine", ["claude", "codex", "agy"])
def test_a_missing_agent_reports_127_and_the_loop_goes_on(tmp_path, engine):
    env = setup_loop(tmp_path, agent=engine)
    env["LOOP_ENGINE"] = engine
    (tmp_path / "bin" / engine).unlink()
    counting_sleep(tmp_path, '[ "$n" -lt 2 ] || kill -TERM $PPID\n')
    result = run_loop(loop_cmd(tmp_path), env, tmp_path)
    assert result.stdout.count(f"{engine} exited with 127") == 2, result.stdout
    assert result.returncode == 143


@pytest.mark.parametrize(
    "engine, model, message",
    [
        ("fw", "m", "ERROR: LOOP_ENGINE=fw needs fw on PATH"),
        (
            "freehand",
            "claude-opus-5-5",
            (
                "ERROR: LOOP_ENGINE=freehand needs freehand on PATH "
                "(install it with: uv tool install freehand-ai)"
            ),
        ),
    ],
)
def test_fw_or_freehand_not_on_path_stops_the_loop_at_start(
    tmp_path, engine, model, message
):
    env = setup_loop(tmp_path, agent=engine)
    env.update(LOOP_ENGINE=engine, LOOP_MODEL=model)
    (tmp_path / "bin" / engine).unlink()
    result = run_loop(loop_cmd(tmp_path), env, tmp_path)
    assert result.returncode == 1
    assert message in result.stdout
    assert "session starts" not in result.stdout


def test_the_session_line_escapes_quotes_and_keeps_non_ascii():
    line = loop_run.session_line("claude", 'möd"el', "2026-12-31T10:00:00+0100")
    assert (
        line
        == (
            '{"type":"loop.session","engine":"claude","model":"möd\\"el",'
            '"started":"2026-12-31T10:00:00+0100"}\n'
        ).encode()
    )


LABELS = [
    ("claude", "claude-opus-5-5", "cc/claude-opus-5-5"),
    ("codex", "gpt-5.5", "codex/gpt-5.5"),
    ("codex", "", "codex/codex default"),
    ("agy", "gemini-4-neon-high", "agy/gemini-4-neon-high"),
    ("agy", "", "agy/agy default"),
    ("fw", "deepseek-flash-latest[1m]", "cc@fw/deepseek-flash-latest[1m]"),
    ("freehand", "claude-opus-5-5", "fh/claude-opus-5-5"),
]


@pytest.mark.parametrize("engine, model, expected", LABELS)
def test_the_loop_and_the_watcher_give_the_same_label(engine, model, expected):
    session = Session()
    session.engine, session.model = engine, model
    assert session.label == expected
    assert core_label(engine, model) == expected
    assert loop_run.label is core_label


@pytest.mark.parametrize(
    "engine, model, expected", [row for row in LABELS if row[0] in ("codex", "agy")]
)
def test_the_startup_block_prints_the_watcher_label(tmp_path, engine, model, expected):
    env = setup_loop(tmp_path, agent=engine)
    env.update(LOOP_ENGINE=engine, LOOP_MODEL=model)
    result = run_loop(loop_cmd(tmp_path), env, tmp_path)
    assert f"harness  {expected}\n" in result.stdout, result.stdout + result.stderr
    assert f"on {expected}: session starts" in result.stdout


def test_agy_gets_the_model_and_the_effort(tmp_path):
    env_extra = {"LOOP_ENGINE": "agy", "LOOP_MODEL": "gemini-4-neon"}
    env_extra["LOOP_EFFORT"] = "medium"
    result = run_engine(tmp_path, "agy", env_extra)
    assert result.returncode == 143, result.stdout + result.stderr
    args = agent_args(tmp_path)
    assert args[2:] == [
        "--dangerously-skip-permissions",
        "--model",
        "gemini-4-neon",
        "--effort",
        "medium",
        "--output-format",
        "stream-json",
    ]


@pytest.mark.parametrize("effort", ["high", ""])
def test_freehand_gets_effort_only_when_set_and_json_always(tmp_path, effort):
    env_extra = {"LOOP_ENGINE": "freehand", "LOOP_MODEL": "gpt-6.2-sol"}
    if effort:
        env_extra["LOOP_EFFORT"] = effort
    result = run_engine(tmp_path, "freehand", env_extra)
    assert result.returncode == 143, result.stdout + result.stderr
    expected = ["--model", "gpt-6.2-sol", "--provider", "openai-responses"]
    if effort:
        expected += ["--effort", effort]
    expected.append("--json")
    assert agent_args(tmp_path)[2:] == expected


def test_fw_gets_the_effort_before_the_claude_flags(tmp_path):
    body = '[ "$3" = --check ] && exit 0\n'
    env_extra = {"LOOP_ENGINE": "fw", "LOOP_MODEL": "m", "LOOP_EFFORT": "low"}
    result = run_engine(tmp_path, "fw", env_extra, body)
    assert result.returncode == 143, result.stdout + result.stderr
    assert agent_args(tmp_path)[5:8] == [
        "--effort",
        "low",
        "--dangerously-skip-permissions",
    ]
