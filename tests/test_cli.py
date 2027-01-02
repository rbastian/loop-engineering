"""loop.cli: the `loop` command and its subcommands (lpe-7zg.1)."""

import importlib
import importlib.metadata
import os
import re
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from loop import cli

from ._loop_toml import toml_text

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "watch"
ENGINES = ("claude", "fw", "codex", "agy", "freehand")
SUBCOMMANDS = ("config", "init", "layout", "queue", "resume", "run", "watch")
LOGS = [name for engine in ENGINES for name in (engine, f"{engine}-crash")]


def uv_loop(*args: str, **kwargs) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["uv", "run", "--quiet", "loop", *args],
        cwd=kwargs.pop("cwd", ROOT),
        capture_output=True,
        text=True,
        check=False,
        **kwargs,
    )


# --- the dispatcher -----------------------------------------------------------


def test_version(capsys):
    assert cli.main(["--version"]) == 0
    version = importlib.metadata.version("loop-engineering")
    assert capsys.readouterr().out == f"loop {version}\n"


@pytest.mark.parametrize("flag", ["--help", "-h"])
def test_help(flag, capsys):
    assert cli.main([flag]) == 0
    out = capsys.readouterr().out
    listed = re.findall(r"^  (\w+)  ", out, re.MULTILINE)
    assert sorted(listed) == list(SUBCOMMANDS)


def test_uv_run_loop_help_lists_every_subcommand():
    result = uv_loop("--help")
    assert result.returncode == 0, result.stderr
    usage = re.search(r"\{([a-z,]+)\}", result.stdout).group(1)
    assert sorted(usage.split(",")) == list(SUBCOMMANDS)


def test_no_subcommand_is_a_usage_error(capsys):
    assert cli.main([]) == 2
    assert "usage" in capsys.readouterr().err.lower()


def test_an_unknown_subcommand_is_a_usage_error(capsys):
    assert cli.main(["frobnicate"]) == 2
    err = capsys.readouterr().err
    assert "usage" in err.lower()
    assert "frobnicate" in err


@pytest.mark.parametrize(
    ("command", "module"),
    [("config", "loop.config"), ("watch", "loop.watch"), ("queue", "loop.queue")],
)
def test_a_subcommand_gets_the_rest_untouched(command, module, monkeypatch):
    target = importlib.import_module(module)
    seen = []
    monkeypatch.setattr(target, "main", lambda argv: seen.append(argv) or 7)
    assert cli.main([command, "--help", "--file", "x", "y"]) == 7
    assert seen == [["--help", "--file", "x", "y"]]


def test_ctrl_c_exits_130(monkeypatch):
    from loop import queue

    def interrupted(argv):
        raise KeyboardInterrupt

    monkeypatch.setattr(queue, "main", interrupted)
    assert cli.main(["queue", "Ralph"]) == 130


def test_a_broken_pipe_exits_0(monkeypatch):
    from loop import queue

    def broken(argv):
        raise BrokenPipeError

    monkeypatch.setattr(queue, "main", broken)
    monkeypatch.setattr(cli, "_silence_stdout", lambda: None)
    assert cli.main(["queue", "Ralph"]) == 0


def test_a_subcommands_help_exit_code_is_returned(capsys):
    assert cli.main(["queue", "--help"]) == 0
    assert "--interval" in capsys.readouterr().out


# --- the installed command ----------------------------------------------------


def test_uv_run_loop_version_and_help():
    version = uv_loop("--version")
    assert version.returncode == 0, version.stderr
    assert version.stdout.startswith("loop ")
    help_ = uv_loop("--help")
    assert help_.returncode == 0, help_.stderr


def test_uv_run_loop_config_check(tmp_path):
    path = tmp_path / "loop.toml"
    path.write_text(toml_text({}))
    good = uv_loop("config", "--file", str(path), "check")
    assert (good.returncode, good.stderr) == (0, "")
    path.write_text(path.read_text().replace('"Alice"', '"Ralph"'))
    bad = uv_loop("config", "--file", str(path), "check")
    assert bad.returncode == 1
    assert "reviewer.name: must differ from coder.name" in bad.stderr


def test_uv_run_loop_config_check_outside_a_repo_exits_1(tmp_path):
    result = subprocess.run(
        ["uv", "run", "--quiet", "--project", str(ROOT), "loop", "config", "check"],
        cwd=tmp_path,
        env={**os.environ, "GIT_CEILING_DIRECTORIES": str(tmp_path)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1
    assert result.stderr.startswith("ERROR: ")
    assert "Traceback" not in result.stderr


# --- loop watch --summary -----------------------------------------------------


@pytest.fixture
def golden_env(tmp_path) -> dict:
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    return {
        **os.environ,
        "TZ": "UTC",
        "NO_COLOR": "1",
        "COLUMNS": "120",
        "LOOP_LOG_DIR": str(log_dir),
        "PATH": f"{FIXTURES / 'bin'}{os.pathsep}{os.environ['PATH']}",
    }


@pytest.mark.parametrize("name", LOGS)
def test_loop_watch_summary_matches_the_golden_file(golden_env, name):
    log = f"tests/fixtures/watch/{name}.jsonl"
    result = subprocess.run(
        [
            "uv",
            "run",
            "--quiet",
            "loop",
            "watch",
            "--summary",
            log,
            "--agent",
            "Ralph",
            "--prefix",
            "lpe",
        ],
        cwd=ROOT,
        env=golden_env,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr.decode()
    assert result.stdout == (FIXTURES / f"{name}.summary.json").read_bytes()


def test_watch_summary_loads_neither_rich_nor_the_renderer(tmp_path, golden_env):
    stub = tmp_path / "stub"
    (stub / "rich").mkdir(parents=True)
    (stub / "rich" / "__init__.py").write_text("raise ImportError('rich stub')\n")
    script = textwrap.dedent(
        f"""\
        import sys
        sys.path.insert(0, {str(stub)!r})
        from loop import cli
        code = cli.main(["watch", "--summary", {str(FIXTURES / "claude.jsonl")!r},
                         "--agent", "Ralph", "--prefix", "lpe"])
        loaded = [m for m in ("rich", "loop.watcher.render") if m in sys.modules]
        print("RESULT", code, loaded, file=sys.stderr)
        """
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        env=golden_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert "RESULT 0 []" in result.stderr, result.stderr
    assert result.stdout == (FIXTURES / "claude.summary.json").read_text()
