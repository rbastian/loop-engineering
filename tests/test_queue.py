"""loop.queue: one agent's beads, from bd's output, without jq (lpe-7zg.1)."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from loop import queue

HEADINGS = ["In progress", "Ready next", "Waiting"]


def replies(*outputs: tuple[int, str]):
    """A run_bd that returns OUTPUTS in order and records its calls."""
    calls: list[list[str]] = []
    pending = list(outputs)

    def run_bd(args: list[str]) -> tuple[int, str]:
        calls.append(args)
        return pending.pop(0) if pending else (0, "[]")

    run_bd.calls = calls
    return run_bd


def ok(data) -> tuple[int, str]:
    return 0, json.dumps(data)


def bead(number: str, **extra) -> dict:
    return {"id": number, "title": f"Title {number}", "labels": [], **extra}


def sections(text: str) -> dict[str, list[str]]:
    lines = text.split("\n")
    starts = [lines.index(h) for h in HEADINGS]
    ends = starts[1:] + [len(lines)]
    return {h: lines[s + 1 : e] for h, s, e in zip(HEADINGS, starts, ends)}


def test_sections_states_ready_order_and_waiting_limit():
    waiting = [bead(f"w-{n}") for n in range(1, 5)]
    run_bd = replies(
        ok(
            [
                bead("progress-1", labels=["loop:returned", "round:2"]),
                bead("progress-2", labels=["loop:review"]),
            ]
        ),
        (0, "○ ready-2 P2 Second\n○ ready-1 P1 First\n"),
        ok([bead("not-blocked"), *waiting]),
        ok(
            [
                {"id": "other", "title": "Not mine", "blocked_by": ["x"]},
                *[
                    {**w, "blocked_by": [f"blocker-{i}", "shared"]}
                    for i, w in enumerate(waiting, start=1)
                ],
            ]
        ),
    )

    text = queue.render_queue("Ralph", run_bd=run_bd)

    assert sections(text) == {
        "In progress": [
            "  progress-1 [loop:returned] Title progress-1",
            "  progress-2 [loop:review] Title progress-2",
        ],
        "Ready next": ["○ ready-2 P2 Second", "○ ready-1 P1 First"],
        "Waiting": [
            "4 beads",
            "  w-1 (blocked by: blocker-1, shared) Title w-1",
            "  w-2 (blocked by: blocker-2, shared) Title w-2",
            "  w-3 (blocked by: blocker-3, shared) Title w-3",
            "  ... and 1 more",
        ],
    }
    assert run_bd.calls == [
        ["list", "--assignee=Ralph", "--status=in_progress", "--json"],
        ["ready", "--assignee=Ralph"],
        ["list", "--assignee=Ralph", "--json"],
        ["blocked", "--json"],
    ]


@pytest.mark.parametrize(
    "ready",
    [
        "",
        "No issues found.\n",
        "\x1b[32m✨ No ready work found (all issues have blocking dependencies)\x1b[0m",
    ],
)
def test_empty_sections_print_none(ready):
    text = queue.render_queue(
        "Alice", run_bd=replies(ok([]), (0, ready), ok([]), ok([]))
    )
    assert text == "In progress\n(none)\nReady next\n(none)\nWaiting\n(none)"


def test_null_and_empty_json_count_as_no_beads():
    run_bd = replies((0, "null"), (0, ""), (0, ""), (0, "null"))
    assert sections(queue.render_queue("A", run_bd=run_bd))["Waiting"] == ["(none)"]


def test_errors_stay_in_their_sections_and_do_not_stop_the_report():
    run_bd = replies(
        (1, "progress database error\n"),
        (0, "○ ready-1 P1 Still shown"),
        (1, "assigned database error"),
        ok([{"id": "foreign", "blocked_by": ["x"]}]),
    )
    parts = sections(queue.render_queue("Ralph", run_bd=run_bd))
    assert parts["In progress"] == ["progress database error"]
    assert parts["Ready next"] == ["○ ready-1 P1 Still shown"]
    assert parts["Waiting"] == ["assigned database error"]


def test_malformed_json_is_printed_in_its_section():
    run_bd = replies((0, "{not json"), (0, ""), ok([]), (0, '{"id": 1}'))
    parts = sections(queue.render_queue("Ralph", run_bd=run_bd))
    assert parts["In progress"] == ["{not json"]
    assert parts["Waiting"] == ['{"id": 1}']


def test_ansi_codes_around_json_are_ignored():
    colored = "\x1b[0m" + json.dumps([bead("c-1", labels=["loop:coding"])]) + "\x1b[0m"
    run_bd = replies((0, colored), (0, ""), ok([]), ok([]))
    parts = sections(queue.render_queue("Ralph", run_bd=run_bd))
    assert parts["In progress"] == ["  c-1 [loop:coding] Title c-1"]


def test_missing_and_null_fields_do_not_raise():
    run_bd = replies(
        ok([{"labels": None}, {"id": "x", "labels": [3, "loop:review"]}, "junk"]),
        (0, ""),
        ok([{"id": "b-1"}, {"title": "no id"}]),
        ok([{"id": "b-1", "blocked_by": None}]),
    )
    parts = sections(queue.render_queue("Ralph", run_bd=run_bd))
    assert parts["In progress"] == ["  ? ", "  x [loop:review] "]
    assert parts["Waiting"] == ["1 beads", "  b-1 (blocked by: ) "]


# --- properties ---------------------------------------------------------------

json_values = st.recursive(
    st.none() | st.booleans() | st.integers() | st.text(),
    lambda inner: (
        st.lists(inner, max_size=3)
        | st.dictionaries(
            st.sampled_from(["id", "title", "labels", "blocked_by", "x"]),
            inner,
            max_size=4,
        )
    ),
    max_leaves=10,
)
outputs = st.one_of(
    st.text(),
    json_values.map(json.dumps),
    json_values.map(lambda v: "\x1b[1m" + json.dumps(v) + "\x1b[0m\n"),
    st.sampled_from(["", "null", "No issues found.", "No ready work found"]),
)
replies_strategy = st.tuples(st.integers(-1, 255), outputs)


def in_order(lines: list[str], wanted: list[str]) -> bool:
    it = iter(lines)
    return all(any(line == w for line in it) for w in wanted)


@given(st.text(), st.lists(replies_strategy, min_size=4, max_size=4))
def test_render_queue_never_raises_and_keeps_its_headings(agent, outputs):
    text = queue.render_queue(agent, run_bd=replies(*outputs))
    assert isinstance(text, str)
    assert text.split("\n")[0] == "In progress"
    assert in_order(text.split("\n"), HEADINGS)


line_text = st.text(
    alphabet=st.characters(blacklist_categories=("Cc", "Cs", "Zl", "Zp")), min_size=1
)
ids = st.text(alphabet="abcdefghij-0123456789", min_size=1, max_size=6)


@given(
    st.lists(ids, max_size=8),
    st.lists(
        st.fixed_dictionaries(
            {"id": ids, "title": line_text, "blocked_by": st.lists(ids, max_size=3)}
        ),
        max_size=8,
    ),
)
def test_waiting_lists_the_agents_blocked_beads(assigned, blocked):
    run_bd = replies(
        ok([]),
        (0, ""),
        ok([{"id": i, "title": "t"} for i in assigned]),
        ok(blocked),
    )
    waiting = sections(queue.render_queue("Ralph", run_bd=run_bd))["Waiting"]
    mine = [b for b in blocked if b["id"] in set(assigned)]
    if not mine:
        assert waiting == ["(none)"]
        return
    expected = [f"{len(mine)} beads"] + [
        f"  {b['id']} (blocked by: {', '.join(b['blocked_by'])}) {b['title']}"
        for b in mine[:3]
    ]
    if len(mine) > 3:
        expected.append(f"  ... and {len(mine) - 3} more")
    assert waiting == expected


# --- the command line ---------------------------------------------------------


def test_default_run_bd_forces_color_and_merges_stderr(tmp_path, monkeypatch):
    bd = tmp_path / "bd"
    bd.write_text(
        '#!/bin/sh\necho "color=$CLICOLOR_FORCE args=$*"\necho oops >&2\nexit 3\n'
    )
    bd.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}/usr/bin:/bin")
    code, out = queue._default_run_bd(["ready", "--assignee=R"])
    assert code == 3
    assert "color=1 args=ready --assignee=R" in out
    assert "oops" in out


def test_default_run_bd_without_bd(monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", str(tmp_path))
    assert queue._default_run_bd(["ready"]) == (127, "bd not found on PATH")


def test_main_prints_the_queue(monkeypatch, capsys):
    monkeypatch.setattr(
        queue, "_default_run_bd", replies(ok([]), (0, ""), ok([]), ok([]))
    )
    assert queue.main(["Ralph"]) == 0
    assert capsys.readouterr().out == (
        "In progress\n(none)\nReady next\n(none)\nWaiting\n(none)\n"
    )


def test_watch_redraws_only_on_change_and_stops_on_ctrl_c(monkeypatch, capsys):
    frames = iter(["one", "one", "two"])
    sleeps: list[float] = []

    def sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) == 3:
            raise KeyboardInterrupt

    monkeypatch.setattr(queue, "render_queue", lambda agent: next(frames))
    monkeypatch.setattr(queue.time, "sleep", sleep)
    monkeypatch.setattr(
        queue.time, "strftime", lambda fmt: fmt.replace("%H:%M:%S", "12:34:56")
    )

    assert queue.main(["--watch", "--interval", "0.5", "Ralph"]) == 130
    out = capsys.readouterr().out
    assert out == (
        "\033[2J\033[Hupdated 12:34:56\none\n\033[2J\033[Hupdated 12:34:56\ntwo\n"
    )
    assert sleeps == [0.5, 0.5, 0.5]


@pytest.mark.parametrize("interval", ["0", "-1", "nan", "inf", "abc"])
def test_a_bad_interval_exits_2(interval, capsys):
    with pytest.raises(SystemExit) as info:
        queue.main(["--interval", interval, "Ralph"])
    assert info.value.code == 2


def test_missing_agent_exits_2():
    with pytest.raises(SystemExit) as info:
        queue.main([])
    assert info.value.code == 2


def test_loop_queue_needs_no_jq(tmp_path):
    bd = tmp_path / "bd"
    bd.write_text('#!/bin/sh\ncase "$1" in ready) echo "";; *) echo "[]";; esac\n')
    bd.chmod(0o755)
    result = subprocess.run(
        [sys.executable, "-m", "loop.cli", "queue", "Ralph"],
        env={"PATH": str(tmp_path)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.count("(none)") == 3


def test_no_jq_in_the_source():
    source = (Path(queue.__file__)).read_text()
    assert "jq" not in source
