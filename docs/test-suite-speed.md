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

## Appendix: Last line of each pytest run

Run IDs are in table order. S1 is the baseline; S2 is alone; S3 is beside
(suffix `1` or `2` is the copy); S4 is stability (suffix is the trial); S5
is the serial timing run. Lines are copied from the captured output.

`s1`

```text
851 passed in 278.66s (0:04:38)
```

Diagnostic runs (not used in the comparison):

Discarded serial baseline attempt

```text
10 failed, 841 passed in 448.85s (0:07:28)
```

Foreground base gate

```text
851 passed in 223.78s (0:03:43)
```

