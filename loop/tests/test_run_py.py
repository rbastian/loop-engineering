"""loop/run.py: the loop in Python behind the run.sh launcher (lpe-bqq.2).

run.sh execs `uv run --quiet run.py`, and run.py keeps the interface of the
bash loop. These tests reuse the fakes of test_run_watchdog.py: a fake uv that
runs run.py with the Python of pytest, a fake bd with one bead in progress, a
fake claude, and a fake sleep that stops the loop at its first 30-second
pause and lists the loop's other children in children.txt.
"""

import errno
import io
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
import run
from _layout_helpers import FAKE_LSOF, FAKE_PS
from _loop_toml import RUN_SH, write_loop_toml
from test_harness_drift import LIB_SH, lib_sh, loop_project
from test_run_watchdog import (
    alive,
    claude_pid,
    loop_cmd,
    run_loop,
    setup_loop,
    start_loop,
    wait_for,
    write_exe,
)
from test_update import (
    advance_clone,
    assert_refused,
    make_clone,
    make_project,
    run_update,
    snapshot,
    stop,
)

# AC1: run.sh is a launcher.


def test_run_sh_is_a_small_launcher_of_run_py():
    text = RUN_SH.read_text()
    assert len(text.splitlines()) <= 30
    assert text.rstrip().endswith('exec uv run --quiet "$HARNESS_DIR/run.py" "$@"')


def test_without_uv_run_sh_prints_the_error_and_exits_1(tmp_path):
    env = setup_loop(tmp_path, "exit 0\n")
    (tmp_path / "bin/uv").unlink()
    result = run_loop(tmp_path, env)
    assert result.returncode == 1
    harness = tmp_path / ".loop"
    assert result.stdout == (
        f"ERROR: uv is required to read {harness}/loop.toml (brew install uv)\n"
    )
    assert not (tmp_path / "claude.pid").exists()


# AC3: the agent gets the environment that run.sh got.

# Variables that bash, macOS or Python set on their own.
MAY_DIFFER = {"PWD", "OLDPWD", "SHLVL", "_", "LC_CTYPE", "__CF_USER_TEXT_ENCODING"}


def env_of(path: Path) -> dict[str, str]:
    pairs = path.read_bytes().split(b"\0")[:-1]
    return dict(p.decode().split("=", 1) for p in pairs)


@pytest.mark.parametrize("ship", ["local", "pr"])
def test_the_agent_gets_the_environment_of_run_sh(tmp_path, ship):
    env = setup_loop(tmp_path, 'env -0 >"$WORK/agent.env"\n')
    if ship == "pr":
        write_loop_toml(
            tmp_path / ".loop/loop.toml",
            {"ship.mode": "pr", "ship.github_account": "rbastian"},
        )
        write_exe(tmp_path / "bin/gh", "echo gho_token42\n")
    env.update(
        {
            "MY_SETTING": "kept as it is",
            "TMPDIR": str(tmp_path),
            "TELEGRAM_BOT_TOKEN": "123:secret",
            "TELEGRAM_CHAT_ID": "42",
        }
    )

    result = run_loop(tmp_path, env)

    assert "claude exited with 0" in result.stdout, result.stdout + result.stderr
    got = env_of(tmp_path / "agent.env")
    expected = {k: v for k, v in env.items() if not k.startswith("TELEGRAM_")}
    expected.update(LOOP_ENGINE="claude", BEADS_ACTOR="Ralph")
    if ship == "pr":
        expected["GH_TOKEN"] = "gho_token42"
    drop = MAY_DIFFER.__contains__
    assert {k: v for k, v in got.items() if not drop(k)} == expected
    for name in ("VIRTUAL_ENV", "UV", "UV_RUN_RECURSION_DEPTH"):
        assert name not in got
    assert "fake-uv-env" not in got["PATH"]


# AC5: the bytes of the agent reach the log and stdout unchanged.

PAYLOAD = b"\xff\xfe\x00abc\n\x80"


def test_bytes_that_are_not_utf_8_reach_the_log_and_stdout(tmp_path):
    env = setup_loop(tmp_path, "printf '\\377\\376\\000abc\\n\\200'\n")
    env["LOOP_STREAM_LOG"] = "1"
    env["LOOP_LOG_DIR"] = str(tmp_path / "logs")

    result = subprocess.run(
        loop_cmd(tmp_path),
        check=False,
        cwd=tmp_path,
        env=env,
        capture_output=True,
        timeout=30,
    )

    assert b"claude exited with 0" in result.stdout, result.stdout + result.stderr
    assert PAYLOAD + b"claude exited with 0\n" in result.stdout
    log = (tmp_path / "logs/current.jsonl").read_bytes()
    first, rest = log.split(b"\n", 1)
    assert first.startswith(b'{"type":"loop.session","engine":"claude",')
    assert rest == PAYLOAD


def test_the_session_line_has_the_bytes_of_jq():
    line = run.session_line("claude", 'möd"el', "2026-12-31T10:00:00+0100")
    assert (
        line
        == (
            '{"type":"loop.session","engine":"claude","model":"möd\\"el",'
            '"started":"2026-12-31T10:00:00+0100"}\n'
        ).encode()
    )


# AC6: exit codes of a session.


def test_a_session_that_a_signal_killed_reports_128_plus_n(tmp_path):
    env = setup_loop(tmp_path, "kill -KILL $$\n")
    result = run_loop(tmp_path, env)
    assert "claude exited with 137" in result.stdout, result.stdout + result.stderr


def test_a_missing_agent_reports_127_and_the_loop_goes_on(tmp_path):
    env = setup_loop(tmp_path, "exit 0\n")
    (tmp_path / "bin/claude").unlink()
    write_exe(
        tmp_path / "bin/sleep",
        '[ "$1" = 30 ] || exec /bin/sleep "$@"\n'
        'n=$(( $(cat "$WORK/pauses" 2>/dev/null || echo 0) + 1 ))\n'
        'echo "$n" >"$WORK/pauses"\n'
        '[ "$n" -lt 2 ] || kill -TERM $PPID\n',
    )
    result = run_loop(tmp_path, env)
    assert result.stdout.count("claude exited with 127") == 2, result.stdout
    assert result.returncode == 143


# AC7: TERM and HUP during a session stop the agent's process group.


@pytest.mark.parametrize("signum, code", [(signal.SIGTERM, 143), (signal.SIGHUP, 129)])
def test_term_and_hup_stop_the_session_group(tmp_path, signum, code):
    # bash starts a background child with INT ignored, so the child sets INT
    # back to its default: the group then stops on INT without the KILL grace.
    env = setup_loop(
        tmp_path,
        "perl -e '$SIG{INT} = \"DEFAULT\"; sleep 300' &\nexec /bin/sleep 301\n",
    )
    with start_loop(
        tmp_path, env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    ) as proc:
        wait_for(tmp_path / "claude.pid")
        group = claude_pid(tmp_path)
        os.kill(proc.pid, signum)
        assert proc.wait(timeout=20) == code
    with pytest.raises(ProcessLookupError):
        os.killpg(group, 0)


# AC8: the end of a session is noticed at once.


def test_the_end_of_a_session_is_noticed_at_once(tmp_path):
    env = setup_loop(tmp_path, '/bin/sleep 1\n: >"$WORK/claude.done"\nexit 3\n')
    env["LOOP_SESSION_TIMEOUT"] = "2h"
    with start_loop(
        tmp_path, env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
    ) as proc:
        wait_for(tmp_path / "claude.done")
        ended = time.monotonic()
        for line in proc.stdout:
            if line.startswith("claude exited with"):
                break
        assert line == "claude exited with 3\n"
        assert time.monotonic() - ended < 2
        proc.wait(timeout=20)
    children = (tmp_path / "children.txt").read_text()
    assert children.strip() == "", f"left running: {children}"
    assert not alive(claude_pid(tmp_path))


# AC9: project_loops finds a loop in the new form.


def project_loops(tmp_path: Path, project: Path, ps: list[str], lsof: str = ""):
    bin_dir = tmp_path / "ps-bin"
    bin_dir.mkdir(exist_ok=True)
    (tmp_path / "ps.out").write_text("".join(f"{line}\n" for line in ps))
    (tmp_path / "lsof.out").write_text(lsof)
    write_exe(bin_dir / "ps", FAKE_PS)
    write_exe(bin_dir / "lsof", FAKE_LSOF)
    return subprocess.run(
        ["/bin/bash", "-c", 'source "$0"; project_loops "$1" .loop', LIB_SH, project],
        env={
            "PATH": f"{bin_dir}:/usr/bin:/bin",
            "HOME": str(tmp_path),
            "FAKE_PS_OUT": str(tmp_path / "ps.out"),
            "FAKE_LSOF_OUT": str(tmp_path / "lsof.out"),
        },
        check=True,
        capture_output=True,
        text=True,
    ).stdout.splitlines()


PYTHONS = [
    "/Users/me/.cache/uv/environments-v2/run-1a2b/bin/python",
    "/opt/homebrew/bin/python3.13",
    "/Library/Frameworks/Python.framework/Versions/3.13/Resources/Python.app/Contents/MacOS/Python",
]


@pytest.mark.parametrize("python", PYTHONS)
def test_project_loops_finds_a_new_form_loop_once(tmp_path, python):
    project = tmp_path / "proj"
    project.mkdir()
    args = f"{project}/.loop/run.py Bob {project}/.loop/CODER.md"
    ps = [f"4242 uv run --quiet {args}", f"4243 {python} {args}"]
    assert project_loops(tmp_path, project, ps) == [f"  PID 4243: {python} {args}"]


def test_project_loops_finds_an_old_form_loop_once(tmp_path):
    project = tmp_path / "proj"
    project.mkdir()
    line = f"777 /bin/bash {project}/.loop/run.sh Carol {project}/.loop/REVIEWER.md"
    assert project_loops(tmp_path, project, [line]) == [
        f"  PID 777: {line.split(' ', 1)[1]}"
    ]


def test_project_loops_skips_other_projects_and_the_projects_own_run_py(tmp_path):
    project = tmp_path / "proj"
    project.mkdir()
    other = tmp_path / "other"
    other.mkdir()
    ps = [
        f"888 {PYTHONS[0]} {other}/.loop/run.py Bob {other}/.loop/CODER.md",
        f"999 {PYTHONS[1]} {project}/loop/run.py Bob {project}/.loop/CODER.md",
        f"1000 bash {project}/.loop/run.py Bob",
    ]
    assert project_loops(tmp_path, project, ps, lsof=f"p888\nn{other}\n") == []


def test_update_sh_refuses_while_a_new_form_loop_runs(tmp_path):
    clone = make_clone(tmp_path)
    project = make_project(tmp_path, clone)
    advance_clone(clone)
    before = snapshot(project)
    stub = tmp_path / "stub/.loop/run.py"
    stub.parent.mkdir(parents=True)
    stub.write_text("import time\ntime.sleep(60)\n")
    proc = subprocess.Popen(
        [sys.executable, str(stub), "Bob", f"{project}/.loop/CODER.md"],
        cwd=tmp_path,
    )
    try:
        result = run_update(tmp_path, clone, project)
    finally:
        stop(proc)
    assert_refused(result, before, project)
    assert str(proc.pid) in result.stdout


# AC10: run.py and lib.sh give the same paths and the same drift line.

COMMENTED_LIST = (
    "# The harness files.\n\n  CODER.md  \n#run.sh\n\tconfig.py\nREVIEWER.md"
)


@pytest.mark.parametrize("listing", ["no list", "comments, no final newline"])
@pytest.mark.parametrize("behind", ["0", "1", "2", "no stamp"])
def test_run_py_and_lib_sh_agree_on_the_drift(tmp_path, listing, behind):
    clone, harness = loop_project(tmp_path)
    if listing == "no list":
        (harness / "harness-files").unlink()
    else:
        (harness / "harness-files").write_text(COMMENTED_LIST)
    stamp = harness / "HARNESS_VERSION"
    if behind == "no stamp":
        stamp.unlink()
    else:
        for _ in range(int(behind)):
            advance_clone(clone)

    paths = run.harness_paths(str(harness))
    assert paths == lib_sh("harness_paths", str(harness))
    line = run.drift_line(str(stamp), paths)
    assert line == lib_sh("drift_line", str(stamp), harness_paths=paths)
    expected = {
        "0": "",
        "1": "harness is 1 commit behind loop-engineering; run update.sh",
        "2": "harness is 2 commits behind loop-engineering; run update.sh",
        "no stamp": "",
    }
    assert line == expected[behind]


# AC14: the limit ends a session while a process outside the agent's group
# holds its stdout open.

# A child in its own session (setsid) that keeps the agent's stdout open. Its
# stderr goes to /dev/null, so that it does not hold the test's pipe open.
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
    env["LOOP_STREAM_LOG"] = "1"
    env["LOOP_LOG_DIR"] = str(tmp_path / "logs")
    env["LOOP_SESSION_TIMEOUT"] = "2s"
    try:
        result = run_loop(tmp_path, env, timeout=30)
    finally:
        orphan = tmp_path / "orphan.pid"
        if orphan.exists():
            try:
                os.kill(int(orphan.read_text()), signal.SIGKILL)
            except ProcessLookupError:
                pass
    assert "claude session timed out after 2s\n" in result.stdout, (
        result.stdout + result.stderr
    )
    # The loop goes on to its next pause, where the fake sleep stops it.
    assert result.returncode == 143
    assert not alive(claude_pid(tmp_path))


# AC15: a problem with the session log never stops the loop.


def test_a_log_folder_that_is_not_writable_does_not_stop_the_loop(tmp_path):
    env = setup_loop(tmp_path, "echo hello\nexit 3\n")
    logs = tmp_path / "logs"
    logs.mkdir()
    logs.chmod(0o555)
    env["LOOP_STREAM_LOG"] = "1"
    env["LOOP_LOG_DIR"] = str(logs)
    try:
        result = run_loop(tmp_path, env)
    finally:
        logs.chmod(0o755)
    assert "hello\nclaude exited with 3\n" in result.stdout, (
        result.stdout + result.stderr
    )
    assert "Permission denied" in result.stderr
    assert result.returncode == 143


class FullDisk(io.RawIOBase):
    """A file on a full disk: every write fails with ENOSPC."""

    def writable(self) -> bool:
        return True

    def write(self, _data) -> int:
        raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))


# With a small buffer the write fails. With the default buffer the write
# succeeds, the flush fails, and the close fails again, because the buffer still
# holds the bytes of the failed flush.
@pytest.mark.parametrize("buffer_size", [8, io.DEFAULT_BUFFER_SIZE])
def test_a_full_disk_during_the_log_does_not_stop_the_session(
    tmp_path, monkeypatch, capfd, buffer_size
):
    log = io.BufferedWriter(FullDisk(), buffer_size=buffer_size)
    monkeypatch.setattr(run, "open_log", lambda _path: log)
    loop = SimpleNamespace(session_limit=60)
    cmd = ["/bin/sh", "-c", "printf 'hello, full disk\\n'; exit 3"]

    code = run.Loop.run_session(loop, cmd, str(tmp_path / "session.jsonl"))

    assert code == 3
    assert log.closed
    out, err = capfd.readouterr()
    assert out == "hello, full disk\n"
    assert os.strerror(errno.ENOSPC) in err
