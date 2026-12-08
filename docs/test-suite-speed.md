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

Diagnostic runs (not used in the comparison):

Discarded serial baseline attempt

```text
10 failed, 841 passed in 448.85s (0:07:28)
```

Foreground base gate

```text
851 passed in 223.78s (0:03:43)
```
