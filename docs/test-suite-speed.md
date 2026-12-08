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

Diagnostic runs (not used in the comparison):

Discarded serial baseline attempt

```text
10 failed, 841 passed in 448.85s (0:07:28)
```

Foreground base gate

```text
851 passed in 223.78s (0:03:43)
```
