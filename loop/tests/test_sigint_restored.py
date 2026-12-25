"""The test suite works when pytest starts with SIGINT ignored (lpe-rci).

A shell starts a background job with SIGINT ignored, and every child process
inherits that. bash cannot trap a signal that was ignored when it started, so
the watchdog and Ctrl+C tests of run.sh time out. conftest.py restores the
default SIGINT handler. This test runs one Ctrl+C test in a pytest that starts
with SIGINT ignored.
"""

import signal
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def test_ctrl_c_test_passes_when_pytest_starts_with_sigint_ignored():
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            "loop/tests/test_run_pause.py::test_ctrl_c_stops_the_loop",
        ],
        cwd=REPO,
        preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_IGN),
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr
