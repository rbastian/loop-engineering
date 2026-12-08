# Test suite speed investigation

Candidates:

- **A:** pytest-xdist with its default `load` distribution, scheduling individual tests.
- **B:** pytest-xdist with `--dist loadfile`, keeping each file on one worker.
- **C:** Keep tests serial and reduce repeated setup; no plugin.

Measurements were taken on macOS in the coder worktree on
`feat/test-suite-speed-h0t`, with 10 physical and 10 logical CPU cores and no
changes to the tests or project configuration. The serial baseline used
`uv run pytest -q -p no:cacheprovider`. Parallel runs used
`uv run --with pytest-xdist pytest -q -p no:cacheprovider -n <workers>`, adding
`--dist loadfile` for B. Each beside pair started two copies together, each
with its own `--basetemp` and log. A slash separates observations for copies
1 and 2, not necessarily in finish order. Times are from pytest's final
line, not shell elapsed times, so they exclude the initial plugin download.
Load averages are from `uptime` immediately before each invocation.

The first serial attempt, started as an asynchronous `nohup` job, had ten
subprocess timeouts. The foreground gate passed on the unmodified base and
so did the foreground repeat of the serial measurement. The report uses the
foreground repeat as the baseline and keeps the discarded attempt in the
appendix. The parallel runner explicitly restores normal signal dispositions
before invoking pytest, including for the two background copies of a pair.

## Baseline and worker-count sweep

| Candidate | Workers | Alone or beside | Wall time (s) | Passed | Failed | Errors | Load averages (1m 5m 15m) | Remark |
| --- | --- | --- | ---: | ---: | ---: | ---: | --- | --- |
| Serial baseline | 1 | Alone | 278.66 | 851 | 0 | 0 | 6.53 5.06 4.46 | — |
| A | 2 | Alone | 158.65 | 851 | 0 | 0 | 6.94 6.58 5.37 | — |
| A | 4 | Alone | 98.48 | 851 | 0 | 0 | 7.67 7.92 6.21 | — |
| A | 6 | Alone | 81.34 | 851 | 0 | 0 | 9.41 8.60 6.67 | — |
| A | auto | Alone | 74.44 | 851 | 0 | 0 | 10.01 9.25 7.11 | — |
| B | 2 | Alone | 137.53 | 851 | 0 | 0 | 11.19 10.00 7.59 | — |
| B | 4 | Alone | 90.31 | 851 | 0 | 0 | 6.82 8.77 7.45 | — |
| B | 6 | Alone | 77.37 | 851 | 0 | 0 | 7.27 8.50 7.49 | — |
| B | auto | Alone | 87.06 | 851 | 0 | 0 | 7.76 8.46 7.56 | — |
| A | 2 | Beside | 190.05 / 191.50 | 851 / 851 | 0 / 0 | 0 / 0 | 10.25 9.73 8.19 / 10.25 9.73 8.19 | — |
| A | 4 | Beside | 136.09 / 140.74 | 851 / 851 | 0 / 0 | 0 / 0 | 9.40 9.70 8.48 / 9.40 9.70 8.48 | — |
| A | 6 | Beside | 184.01 / 184.99 | 851 / 851 | 0 / 0 | 0 / 0 | 12.16 11.13 9.25 / 12.16 11.13 9.25 | — |
| A | auto | Beside | 215.24 / 214.39 | 843 / 845 | 8 / 6 | 0 / 0 | 16.63 14.26 10.96 / 16.63 14.26 10.96 | — |
| B | 2 | Beside | 267.79 / 267.57 | 851 / 851 | 0 / 0 | 0 / 0 | 24.97 22.49 15.44 / 24.97 22.49 15.44 | — |
| B | 4 | Beside | 233.29 / 232.16 | 851 / 851 | 0 / 0 | 0 / 0 | 11.35 16.13 14.47 / 11.35 16.13 14.47 | — |
| B | 6 | Beside | 221.81 / 221.46 | 850 / 850 | 1 / 1 | 0 / 0 | 14.43 15.86 14.80 / 14.43 15.86 14.80 | — |
| B | auto | Beside | 225.17 / 225.10 | 844 / 847 | 7 / 4 | 0 / 0 | 27.72 21.09 17.25 / 27.72 21.09 17.25 | — |

## Stability

I chose four workers for each candidate before running the stability trials.
For a pair, I compare the slower of the two pytest times: both gates are
finished only when the slower one finishes. I require both copies to pass,
then weigh pair time more heavily than solo time because the coder and
reviewer can be gating together.

- **A:** Four workers took 98.48 s alone and 140.74 s for the slower paired
  copy. Six workers saved 17.14 s alone but cost 44.25 s in the pair. `auto`
  was fastest alone (74.44 s) but both copies failed beside each other. Two
  workers were slower than four in both cases.
- **B:** Four workers took 90.31 s alone and 233.29 s for the slower paired
  copy, faster than two in both cases. Six was faster alone (77.37 s) and
  ended the pair 11.48 s sooner, but both copies failed. Both `auto` copies
  failed beside each other too.

| Candidate | Workers | Trial | Wall time (s) | Passed | Failed | Errors | Load averages (1m 5m 15m) | Remark |
| --- | --- | ---: | ---: | ---: | ---: | ---: | --- | --- |
| A | 4 | 1 | 143.18 | 851 | 0 | 0 | 19.93 25.00 20.31 | — |
| A | 4 | 2 | 115.39 | 851 | 0 | 0 | 8.49 18.57 18.44 | — |
| A | 4 | 3 | 110.96 | 851 | 0 | 0 | 9.88 15.94 17.42 | — |
| B | 4 | 1 | 121.19 | 851 | 0 | 0 | 7.96 13.47 16.26 | — |
| B | 4 | 2 | 137.96 | 851 | 0 | 0 | 10.17 12.39 15.45 | — |
| B | 4 | 3 | 138.50 | 851 | 0 | 0 | 9.59 11.77 14.77 | — |

### Parallel failure tally

All observed parallel failures were in beside pairs; no parallel run reported
an error. Each row counts failed copies, not worker restarts or retries.
The probable causes apply to each test in the corresponding group:

- **`test_queue.py`:** `run_queue` gives `queue.sh` 10 seconds. The script
  repeatedly launches the fake `bd` (itself a Python process), and the watch
  tests do this across redraw cycles. Each copy has separate scenario and
  counter files. The timeouts point to contention for CPU and process startup,
  not shared counter files or a real `bd` database.
- **`test_run_agy.py`, `test_run_freehand.py`, `test_run_fw.py` and
  `test_run_watchdog.py`:** The watchdog successfully stopped its local fake
  session (`sleep 300`), but the subprocess startup, watchdog and signal
  handling took longer than the tests' 8-second bound. CPU scheduling and
  process-launch contention are more likely than a cross-test PID or fixed
  path collision for these elapsed-time assertions.

| Test node ID | Candidate / workers | Occurrences | Run IDs |
| --- | --- | ---: | --- |
| `loop/tests/test_queue.py::test_bd_no_work_messages_count_as_empty` | A / auto | 1 | `s3-A-auto-1` |
| `loop/tests/test_queue.py::test_bd_no_work_messages_count_as_empty` | B / auto | 1 | `s3-B-auto-1` |
| `loop/tests/test_queue.py::test_sections_states_ready_order_and_waiting_limit` | A / auto | 2 | `s3-A-auto-1`, `s3-A-auto-2` |
| `loop/tests/test_queue.py::test_watch_colors_bd_only_and_redraws_only_on_change` | A / auto | 2 | `s3-A-auto-1`, `s3-A-auto-2` |
| `loop/tests/test_queue.py::test_watch_colors_bd_only_and_redraws_only_on_change` | B / 6 | 2 | `s3-B-6-1`, `s3-B-6-2` |
| `loop/tests/test_queue.py::test_watch_colors_bd_only_and_redraws_only_on_change` | B / auto | 2 | `s3-B-auto-1`, `s3-B-auto-2` |
| `loop/tests/test_queue.py::test_watch_continues_after_a_bd_failure` | A / auto | 2 | `s3-A-auto-1`, `s3-A-auto-2` |
| `loop/tests/test_queue.py::test_watch_continues_after_a_bd_failure` | B / auto | 2 | `s3-B-auto-1`, `s3-B-auto-2` |
| `loop/tests/test_run_agy.py::test_the_watchdog_stops_an_agy_session_that_runs_too_long` | A / auto | 1 | `s3-A-auto-1` |
| `loop/tests/test_run_agy.py::test_the_watchdog_stops_an_agy_session_that_runs_too_long` | B / auto | 2 | `s3-B-auto-1`, `s3-B-auto-2` |
| `loop/tests/test_run_freehand.py::test_the_watchdog_stops_a_freehand_session_that_runs_too_long` | A / auto | 2 | `s3-A-auto-1`, `s3-A-auto-2` |
| `loop/tests/test_run_freehand.py::test_the_watchdog_stops_a_freehand_session_that_runs_too_long` | B / auto | 1 | `s3-B-auto-1` |
| `loop/tests/test_run_fw.py::test_the_watchdog_stops_an_fw_session_that_runs_too_long` | A / auto | 2 | `s3-A-auto-1`, `s3-A-auto-2` |
| `loop/tests/test_run_fw.py::test_the_watchdog_stops_an_fw_session_that_runs_too_long` | B / auto | 2 | `s3-B-auto-1`, `s3-B-auto-2` |
| `loop/tests/test_run_watchdog.py::test_the_watchdog_stops_a_session_that_runs_too_long` | A / auto | 2 | `s3-A-auto-1`, `s3-A-auto-2` |
| `loop/tests/test_run_watchdog.py::test_the_watchdog_stops_a_session_that_runs_too_long` | B / auto | 1 | `s3-B-auto-1` |

First failure lines per occurrence (`<worktree>` replaces the checkout path):

`s3-A-auto-1`

```text
loop/tests/test_run_agy.py::test_the_watchdog_stops_an_agy_session_that_runs_too_long
E       assert (1046530.642938791 - 1046522.410245125) < 8
loop/tests/test_queue.py::test_sections_states_ready_order_and_waiting_limit
E           subprocess.TimeoutExpired: Command '['<worktree>/skills/dev-env-setup/scripts/queue.sh', 'Ralph']' timed out after 10 seconds
loop/tests/test_run_fw.py::test_the_watchdog_stops_an_fw_session_that_runs_too_long
E       assert (1046564.576209208 - 1046555.75579325) < 8
loop/tests/test_run_freehand.py::test_the_watchdog_stops_a_freehand_session_that_runs_too_long
E       assert (1046573.258769375 - 1046564.563614583) < 8
loop/tests/test_queue.py::test_bd_no_work_messages_count_as_empty
E           subprocess.TimeoutExpired: Command '['<worktree>/skills/dev-env-setup/scripts/queue.sh', 'Alice']' timed out after 10 seconds
loop/tests/test_queue.py::test_watch_colors_bd_only_and_redraws_only_on_change
E           subprocess.TimeoutExpired: Command '['<worktree>/skills/dev-env-setup/scripts/queue.sh', '--watch', 'Ralph']' timed out after 10 seconds
loop/tests/test_run_watchdog.py::test_the_watchdog_stops_a_session_that_runs_too_long
E       AssertionError: the watchdog sleeps no longer than the time left
E       assert (1046610.805179791 - 1046602.497984041) < 8
loop/tests/test_queue.py::test_watch_continues_after_a_bd_failure
E           subprocess.TimeoutExpired: Command '['<worktree>/skills/dev-env-setup/scripts/queue.sh', '--watch', 'Ralph']' timed out after 10 seconds
```

`s3-A-auto-2`

```text
loop/tests/test_run_fw.py::test_the_watchdog_stops_an_fw_session_that_runs_too_long
E       assert (1046563.165930458 - 1046552.17047175) < 8
loop/tests/test_queue.py::test_sections_states_ready_order_and_waiting_limit
E           subprocess.TimeoutExpired: Command '['<worktree>/skills/dev-env-setup/scripts/queue.sh', 'Ralph']' timed out after 10 seconds
loop/tests/test_run_freehand.py::test_the_watchdog_stops_a_freehand_session_that_runs_too_long
E       assert (1046582.068216166 - 1046573.280171708) < 8
loop/tests/test_queue.py::test_watch_colors_bd_only_and_redraws_only_on_change
E           subprocess.TimeoutExpired: Command '['<worktree>/skills/dev-env-setup/scripts/queue.sh', '--watch', 'Ralph']' timed out after 10 seconds
loop/tests/test_queue.py::test_watch_continues_after_a_bd_failure
E           subprocess.TimeoutExpired: Command '['<worktree>/skills/dev-env-setup/scripts/queue.sh', '--watch', 'Ralph']' timed out after 10 seconds
loop/tests/test_run_watchdog.py::test_the_watchdog_stops_a_session_that_runs_too_long
E       AssertionError: the watchdog sleeps no longer than the time left
E       assert (1046624.88285675 - 1046614.320571) < 8
```

`s3-B-6-1`

```text
loop/tests/test_queue.py::test_watch_colors_bd_only_and_redraws_only_on_change
E           subprocess.TimeoutExpired: Command '['<worktree>/skills/dev-env-setup/scripts/queue.sh', '--watch', 'Ralph']' timed out after 10 seconds
```

`s3-B-6-2`

```text
loop/tests/test_queue.py::test_watch_colors_bd_only_and_redraws_only_on_change
E           subprocess.TimeoutExpired: Command '['<worktree>/skills/dev-env-setup/scripts/queue.sh', '--watch', 'Ralph']' timed out after 10 seconds
```

`s3-B-auto-1`

```text
loop/tests/test_run_watchdog.py::test_the_watchdog_stops_a_session_that_runs_too_long
E       AssertionError: the watchdog sleeps no longer than the time left
E       assert (1047438.154863583 - 1047429.565791833) < 8
loop/tests/test_run_freehand.py::test_the_watchdog_stops_a_freehand_session_that_runs_too_long
E       assert (1047509.307220833 - 1047500.974321041) < 8
loop/tests/test_queue.py::test_bd_no_work_messages_count_as_empty
E           subprocess.TimeoutExpired: Command '['<worktree>/skills/dev-env-setup/scripts/queue.sh', 'Alice']' timed out after 10 seconds
loop/tests/test_run_agy.py::test_the_watchdog_stops_an_agy_session_that_runs_too_long
E       assert (1047541.61297675 - 1047530.902420833) < 8
loop/tests/test_queue.py::test_watch_colors_bd_only_and_redraws_only_on_change
E           subprocess.TimeoutExpired: Command '['<worktree>/skills/dev-env-setup/scripts/queue.sh', '--watch', 'Ralph']' timed out after 10 seconds
loop/tests/test_queue.py::test_watch_continues_after_a_bd_failure
E           subprocess.TimeoutExpired: Command '['<worktree>/skills/dev-env-setup/scripts/queue.sh', '--watch', 'Ralph']' timed out after 10 seconds
loop/tests/test_run_fw.py::test_the_watchdog_stops_an_fw_session_that_runs_too_long
E       assert (1047565.574232666 - 1047555.440500208) < 8
```

`s3-B-auto-2`

```text
loop/tests/test_run_agy.py::test_the_watchdog_stops_an_agy_session_that_runs_too_long
E       assert (1047541.625687958 - 1047530.87306075) < 8
loop/tests/test_queue.py::test_watch_colors_bd_only_and_redraws_only_on_change
E           subprocess.TimeoutExpired: Command '['<worktree>/skills/dev-env-setup/scripts/queue.sh', '--watch', 'Ralph']' timed out after 10 seconds
loop/tests/test_queue.py::test_watch_continues_after_a_bd_failure
E           subprocess.TimeoutExpired: Command '['<worktree>/skills/dev-env-setup/scripts/queue.sh', '--watch', 'Ralph']' timed out after 10 seconds
loop/tests/test_run_fw.py::test_the_watchdog_stops_an_fw_session_that_runs_too_long
E       assert (1047577.663244125 - 1047566.581058291) < 8
```

## Candidate C: Faster serial tests

The serial timing run took 334.11 s: 851 passed, 0 failed, 0 errors. Load averages: 7.91 10.42 13.76.

Command: `uv run pytest -q -p no:cacheprovider --durations=0 -vv`.
The table sums the printed setup, call and teardown rows, sorted by total.
With `-q -vv`, pytest 9.2.0 hid 2,124 rows below 0.005 s. Each would
print as 0.00 s at the table's precision. For each file, `Hidden rows`
counts the omitted phases (three per test minus the number printed); the
unrounded hidden time is less than 0.005 s times that count. The summed
phase times need not match the run wall time, which includes work outside
those phases, such as collection, and is not a sum of rounded values.

| Test file | Tests | Setup (s) | Call (s) | Teardown (s) | Total (s) | Hidden rows |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `loop/tests/test_harness_drift.py` | 28 | 0.00 | 55.03 | 0.00 | 55.03 | 59 |
| `loop/tests/test_update.py` | 24 | 0.00 | 50.49 | 0.00 | 50.49 | 49 |
| `loop/tests/test_layout_engines.py` | 30 | 0.00 | 21.23 | 0.00 | 21.23 | 60 |
| `loop/tests/test_run_watchdog.py` | 22 | 0.00 | 20.00 | 0.00 | 20.00 | 44 |
| `loop/tests/test_review_bead.py` | 17 | 0.00 | 18.90 | 0.00 | 18.90 | 40 |
| `loop/tests/test_run_notify.py` | 15 | 0.00 | 16.59 | 0.00 | 16.59 | 31 |
| `loop/tests/test_ignore_harness.py` | 7 | 0.00 | 15.81 | 0.00 | 15.81 | 14 |
| `loop/tests/test_run_freehand.py` | 19 | 0.00 | 12.70 | 0.00 | 12.70 | 38 |
| `loop/tests/test_update_migration.py` | 6 | 0.00 | 11.77 | 0.00 | 11.77 | 13 |
| `loop/tests/test_queue.py` | 8 | 0.00 | 8.47 | 0.00 | 8.47 | 17 |
| `loop/tests/test_run_agy.py` | 9 | 0.00 | 8.39 | 0.00 | 8.39 | 18 |
| `loop/tests/test_run_busy_primary.py` | 9 | 0.00 | 8.25 | 0.00 | 8.25 | 18 |
| `loop/tests/test_run_startup_block.py` | 17 | 0.00 | 8.23 | 0.00 | 8.23 | 34 |
| `loop/tests/test_reply.py` | 56 | 0.06 | 5.88 | 2.24 | 8.18 | 86 |
| `loop/tests/test_bootstrap_interactive.py` | 10 | 0.00 | 7.49 | 0.00 | 7.49 | 23 |
| `loop/tests/test_bootstrap_loop_toml.py` | 4 | 0.00 | 6.15 | 0.00 | 6.15 | 8 |
| `loop/tests/test_bootstrap_dot_loop.py` | 4 | 0.01 | 5.91 | 0.00 | 5.92 | 7 |
| `loop/tests/test_metrics.py` | 12 | 0.00 | 5.84 | 0.00 | 5.84 | 25 |
| `loop/tests/test_bootstrap_engines.py` | 13 | 0.00 | 5.70 | 0.00 | 5.70 | 27 |
| `loop/tests/test_run_fw.py` | 7 | 0.00 | 5.30 | 0.00 | 5.30 | 14 |
| `loop/tests/test_notify.py` | 99 | 0.12 | 4.03 | 1.08 | 5.23 | 243 |
| `loop/tests/test_run_github_account.py` | 7 | 0.00 | 4.54 | 0.00 | 4.54 | 14 |
| `loop/tests/test_bootstrap_prefix.py` | 12 | 0.00 | 4.09 | 0.00 | 4.09 | 24 |
| `loop/tests/test_run_disallowed_tools.py` | 4 | 0.00 | 3.37 | 0.00 | 3.37 | 8 |
| `loop/tests/test_layout_queue_panes.py` | 3 | 0.00 | 1.93 | 0.00 | 1.93 | 6 |
| `loop/tests/test_run_loop_toml.py` | 7 | 0.00 | 1.68 | 0.00 | 1.68 | 15 |
| `loop/tests/test_worktrees.py` | 4 | 0.00 | 1.55 | 0.00 | 1.55 | 8 |
| `loop/tests/test_run_pause.py` | 2 | 0.00 | 1.31 | 0.00 | 1.31 | 4 |
| `loop/tests/test_run_prefix.py` | 1 | 0.00 | 0.90 | 0.00 | 0.90 | 2 |
| `loop/tests/test_config.py` | 71 | 0.00 | 0.69 | 0.00 | 0.69 | 209 |
| `loop/tests/test_fw.py` | 11 | 0.00 | 0.21 | 0.00 | 0.21 | 31 |
| `loop/tests/test_watch_tui.py` | 23 | 0.02 | 0.12 | 0.00 | 0.14 | 67 |
| `loop/tests/test_layout_beads_pane.py` | 1 | 0.00 | 0.12 | 0.00 | 0.12 | 2 |
| `loop/tests/test_watch.py` | 216 | 0.00 | 0.01 | 0.00 | 0.01 | 647 |
| `loop/tests/test_acceptance_evidence.py` | 8 | 0.00 | 0.00 | 0.00 | 0.00 | 24 |
| `loop/tests/test_bead_scope.py` | 3 | 0.00 | 0.00 | 0.00 | 0.00 | 9 |
| `loop/tests/test_coder_self_review.py` | 4 | 0.00 | 0.00 | 0.00 | 0.00 | 12 |
| `loop/tests/test_layout_panes.py` | 4 | 0.00 | 0.00 | 0.00 | 0.00 | 12 |
| `loop/tests/test_layout_watchers.py` | 2 | 0.00 | 0.00 | 0.00 | 0.00 | 6 |
| `loop/tests/test_pr_markdown.py` | 13 | 0.00 | 0.00 | 0.00 | 0.00 | 39 |
| `loop/tests/test_queue_docs.py` | 4 | 0.00 | 0.00 | 0.00 | 0.00 | 12 |
| `loop/tests/test_remote_allow_list.py` | 4 | 0.00 | 0.00 | 0.00 | 0.00 | 12 |
| `loop/tests/test_reply_docs.py` | 7 | 0.00 | 0.00 | 0.00 | 0.00 | 21 |
| `loop/tests/test_review_method.py` | 11 | 0.00 | 0.00 | 0.00 | 0.00 | 33 |
| `loop/tests/test_routing_state.py` | 13 | 0.00 | 0.00 | 0.00 | 0.00 | 39 |
| **Total** | 851 | 0.21 | 322.68 | 3.32 | 326.21 | 2124 |

### Where serial changes might help

The first five files account for 165.65 s of the 326.21 s of printed
phase times. Much of the setup is inside the test bodies, so it appears in
**Call**, not **Setup**. To separate helper cost from the operations under
test, I timed 12 direct invocations of the existing helpers in scratch
space on the same machine, without running more pytest cases or building
new fixtures. Median times were 0.214 s for `make_clone`, 0.078 s to copy
its committed tree (including `.git`), and 0.218 s for `make_project`.
That suggests a saving of about 0.136 s per reused clone with an immutable
seed and a separate writable copy for each test.

| Top-five file | Printed total | Repeated work and estimated saving |
| --- | ---: | --- |
| `test_harness_drift.py` | 55.03 s | 25 cases create a clone; 22 also create an installed project, often through `loop_project`, which sets up the run script and local-mode config. `make_clone` copies the harness and review skill and runs Git init/add/commit/rev-parse; `make_project` initializes another repo, copies and renders the install, writes a stamp and commits it. A shared clone seed saves roughly **3.3 s** after charging this file for creating the seed once. Keep each case's divergent commits, config and `run.sh`/layout/bootstrap invocation separate. |
| `test_update.py` | 50.49 s | 23 cases build the same clone and project skeleton (including two legacy installations), then customize the repo or start a fake loop before calling the updater. Reusing the clone seed saves roughly **3.1 s**. Leave actual updates, migrations, commits under test and process stubs in isolated scratch directories. |
| `test_layout_engines.py` | 21.23 s | `_layout_helpers.run_layout` recreates a small project and two fake worktrees, writes path-specific TOML, provisions fake `uv` and `herdr`, links `jq`, and writes engine stubs and pane input before invoking Bash. `write_uv` alone took a median 0.00051 s. Even allowing 10 ms per case to reuse all invariant stub assets gives only **0.3 s** across 30 cases. It would not remove layout's actual Bash, config-Python or pane command work. |
| `test_run_watchdog.py` | 20.00 s | `setup_loop` copies `run.sh` and `config.py`, writes TOML and a prompt, and installs fake `uv`, `bd`, session, sleep and date commands. The entire helper took a median 0.00365 s; eliminating all of it across 22 cases would save only about **0.08 s** at that rate. The 5.80 s clock-jump case and the 2.72 s session-timeout case exercise real waiting and signaling, which sharing files does not remove. |
| `test_review_bead.py` | 18.90 s | Six update/drift cases recreate a clone and project through `make_clone`/`make_project` or `loop_project`; a shared clone seed saves about **0.8 s**. Five other cases create CLI stubs and bootstrap a fresh project to check model-specific output. Sharing stub text would not remove those bootstraps or the update and drift checks. |

Caching the clone seed in those three files could save **about 7 s**
(53 avoided fresh clones at about 0.136 s net each). A project seed also
has some potential: a raw project copy took 0.074 s median versus 0.218 s
fresh, about 7 s across 51 projects *before* rebinding the stamp and TOML
paths, accounting for the legacy layout, and updating the Git index or
commit as needed. If half of that gross difference survives, it adds
about 4 s. Budget **roughly 7–11 s** for clone and project reuse in these
files, not the full 165.65 s: the shell commands and scenario-specific
state remain. These are estimates, not measured end-to-end savings.

## Recommendation

Use **candidate A with four workers**: set `addopts = "-n 4"` in this
repository in the follow-up, keeping xdist's default test-level
distribution. Both A and B at four workers passed their initial solo run,
both beside copies and all three stability runs. B was 8.17 s faster in
the initial solo sweep, but A had a lower stability median (115.39 s vs.
137.96 s) and the faster observed pair (140.74 s vs. 233.29 s for the slower
copy). The pairs started at different loads (1-minute averages 9.40 and
11.35), so the 92.55 s difference is not a controlled estimate of the
scheduler effect. A's three additional solo runs took 110.96–143.18 s,
versus 278.66 s for the serial baseline. Neither four-worker pair had the
failures seen in the `auto` pairs on this ten-core machine.

Do **not** open a separate candidate C bead for gate speed now. The largest
identified reuse is worth about 7–11 s serial in the five costliest files,
with fixture changes that must preserve Git history and process isolation.
That is small beside the observed parallel improvement.

## Appendix: Last line of each pytest run

Run IDs are in table order. S1 is the baseline; S2 is alone; S3 is beside
(suffix `1` or `2` is the copy); S4 is stability (suffix is the trial); S5
is the serial timing run. Lines are copied from the captured output.

`s1`

```text
851 passed in 278.66s (0:04:38)
```

`s2-A-2`

```text
851 passed in 158.65s (0:02:38)
```

`s2-A-4`

```text
851 passed in 98.48s (0:01:38)
```

`s2-A-6`

```text
851 passed in 81.34s (0:01:21)
```

`s2-A-auto`

```text
851 passed in 74.44s (0:01:14)
```

`s2-B-2`

```text
851 passed in 137.53s (0:02:17)
```

`s2-B-4`

```text
851 passed in 90.31s (0:01:30)
```

`s2-B-6`

```text
851 passed in 77.37s (0:01:17)
```

`s2-B-auto`

```text
851 passed in 87.06s (0:01:27)
```

`s3-A-2-1`

```text
851 passed in 190.05s (0:03:10)
```

`s3-A-2-2`

```text
851 passed in 191.50s (0:03:11)
```

`s3-A-4-1`

```text
851 passed in 136.09s (0:02:16)
```

`s3-A-4-2`

```text
851 passed in 140.74s (0:02:20)
```

`s3-A-6-1`

```text
851 passed in 184.01s (0:03:04)
```

`s3-A-6-2`

```text
851 passed in 184.99s (0:03:04)
```

`s3-A-auto-1`

```text
8 failed, 843 passed in 215.24s (0:03:35)
```

`s3-A-auto-2`

```text
6 failed, 845 passed in 214.39s (0:03:34)
```

`s3-B-2-1`

```text
851 passed in 267.79s (0:04:27)
```

`s3-B-2-2`

```text
851 passed in 267.57s (0:04:27)
```

`s3-B-4-1`

```text
851 passed in 233.29s (0:03:53)
```

`s3-B-4-2`

```text
851 passed in 232.16s (0:03:52)
```

`s3-B-6-1`

```text
1 failed, 850 passed in 221.81s (0:03:41)
```

`s3-B-6-2`

```text
1 failed, 850 passed in 221.46s (0:03:41)
```

`s3-B-auto-1`

```text
7 failed, 844 passed in 225.17s (0:03:45)
```

`s3-B-auto-2`

```text
4 failed, 847 passed in 225.10s (0:03:45)
```

`s4-A-4-1`

```text
851 passed in 143.18s (0:02:23)
```

`s4-A-4-2`

```text
851 passed in 115.39s (0:01:55)
```

`s4-A-4-3`

```text
851 passed in 110.96s (0:01:50)
```

`s4-B-4-1`

```text
851 passed in 121.19s (0:02:01)
```

`s4-B-4-2`

```text
851 passed in 137.96s (0:02:17)
```

`s4-B-4-3`

```text
851 passed in 138.50s (0:02:18)
```

`s5`

```text
======================= 851 passed in 334.11s (0:05:34) ========================
```

Diagnostic runs (not used in the comparison):

Discarded serial baseline attempt (load averages: 4.06 3.56 4.02)

```text
10 failed, 841 passed in 448.85s (0:07:28)
```

Foreground base gate (load averages: 4.88 4.11 4.05)

```text
851 passed in 223.78s (0:03:43)
```
