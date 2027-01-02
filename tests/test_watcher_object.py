"""The Watcher object: one watcher's state with no module globals (lpe-4fx.8).

watcher.core.Watcher holds what watch.py kept in module variables, so two
watchers in one process cannot mix their sessions or their costs, and the
bead title comes from a title_of function rather than from bd on PATH.
"""

import contextlib
import io
import json
from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st

from loop.watcher import render
from loop.watcher.core import Session, Watcher

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "watch"
ENGINES = ("claude", "fw", "codex", "agy", "freehand")
GOLDEN = {
    name: (FIXTURES / f"{name}.jsonl").read_text(encoding="utf-8").splitlines()
    for engine in ENGINES
    for name in (engine, f"{engine}-crash")
}

# The session state that the fold and the watcher write. status_at is the
# monotonic clock at construction and the reporter is an object, so neither
# compares.
FIELDS = (
    "name",
    "bead",
    "title",
    "model",
    "cwd",
    "prices_of",
    "cost_kind",
    "engine",
    "first",
    "last",
    "turns",
    "tools",
    "reports_tools",
    "output",
    "thinking",
    "context",
    "cached",
    "inputs",
    "phase",
    "closed",
    "result_at",
    "cost",
)


def snapshot(watcher: Watcher) -> dict:
    session = watcher.session
    return {
        "session": {field: getattr(session, field) for field in FIELDS},
        "costs": dict(watcher.costs),
        "unpriced": dict(watcher.unpriced),
        "watcher_cost": watcher.watcher_cost(),
    }


def fed(lines: list[str], name: str) -> Watcher:
    watcher = Watcher(agent="Ralph", prefix="lpe", replaying=True)
    watcher.open_log(name)
    for line in lines:
        watcher.feed(line, show=False)
    watcher.flush()
    return watcher


# Criterion 3.
def test_two_watchers_in_one_process_keep_their_sessions_and_costs_apart():
    alone_claude = snapshot(fed(GOLDEN["claude"], "a.jsonl"))
    alone_fw = snapshot(fed(GOLDEN["fw"], "b.jsonl"))

    first = Watcher(agent="Ralph", prefix="lpe", replaying=True)
    second = Watcher(agent="Alice", prefix="lpe", replaying=True)
    first.open_log("a.jsonl")
    second.open_log("b.jsonl")
    for one, two in zip(GOLDEN["claude"], GOLDEN["fw"], strict=False):
        first.feed(one, show=False)
        second.feed(two, show=False)
    for line in GOLDEN["claude"][len(GOLDEN["fw"]) :]:
        first.feed(line, show=False)
    for line in GOLDEN["fw"][len(GOLDEN["claude"]) :]:
        second.feed(line, show=False)
    first.flush()
    second.flush()

    assert snapshot(first) == alone_claude
    assert snapshot(second) == alone_fw
    assert first.costs != second.costs
    assert first.session.engine == "claude"
    assert second.session.engine == "fw"


MALFORMED = st.one_of(
    st.just(""),
    st.just("   "),
    st.text(max_size=20),
    st.just("{not json"),
    st.just("[1, 2, 3]"),
    st.just('"a string"'),
    st.just("42"),
    st.just("null"),
    st.just('{"type": "assistant", "message": "not a dict"}'),
    st.just(
        json.dumps(
            {"type": "loop.session", "engine": "nosuchengine", "model": "m"},
        )
    ),
    st.just(json.dumps({"type": "loop.session", "engine": 7})),
)
GOLDEN_LINE = st.sampled_from(sorted(GOLDEN)).flatmap(
    lambda name: st.sampled_from(GOLDEN[name])
)
LINE = st.one_of(GOLDEN_LINE, MALFORMED)
# A whole golden log, so the property also covers full sessions.
LOG = st.sampled_from(sorted(GOLDEN)).map(lambda name: GOLDEN[name])
LINES = st.one_of(st.lists(LINE, max_size=30), LOG)


# Criterion 3, the property.
@given(LINES, LINES, st.data())
def test_two_watchers_fed_interleaved_give_what_each_gives_alone(a, b, data):
    alone_a = snapshot(fed(a, "a.jsonl"))
    alone_b = snapshot(fed(b, "b.jsonl"))

    first = Watcher(agent="Ralph", prefix="lpe", replaying=True)
    second = Watcher(agent="Ralph", prefix="lpe", replaying=True)
    first.open_log("a.jsonl")
    second.open_log("b.jsonl")
    order = data.draw(st.permutations([0] * len(a) + [1] * len(b)))
    queues = [iter(a), iter(b)]
    for which in order:
        (first, second)[which].feed(next(queues[which]), show=False)
    first.flush()
    second.flush()

    assert snapshot(first) == alone_a
    assert snapshot(second) == alone_b


# Criterion 4.
def test_the_header_uses_the_title_of_function_with_no_bd_on_path(monkeypatch):
    monkeypatch.setenv("PATH", "")
    watcher = Watcher(
        agent="Ralph", prefix="lpe", title_of=lambda bead: "Fixed test title"
    )
    watcher.open_log("claude.jsonl")
    for line in GOLDEN["claude"]:
        watcher.feed(line, show=False)
    assert watcher.session.bead

    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        render.Renderer().header(watcher.session)

    assert (
        f"Ralph \u00b7 {watcher.session.bead} \u00b7 Fixed test title" in out.getvalue()
    )


class Lookup:
    """A title_of that counts its calls per bead and answers with `answer`."""

    def __init__(self, answer) -> None:
        self.answer = answer
        self.calls: dict = {}

    def __call__(self, bead):
        self.calls[bead] = self.calls.get(bead, 0) + 1
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


ANSWER = st.one_of(
    st.text(),
    st.none(),
    st.sampled_from([RuntimeError("bd failed"), ValueError("bad"), OSError("gone")]),
)


# Criterion 4, the property.
@given(st.one_of(st.none(), st.text(min_size=1)), ANSWER, st.integers(1, 5))
def test_title_of_is_called_at_most_once_per_bead_and_never_raises(
    bead, answer, repeats
):
    title_of = Lookup(answer)
    session = Session("s.jsonl", agent="Ralph", title_of=title_of)
    session.bead = bead
    renderer = render.Renderer()

    rows: list[str] = []
    with contextlib.redirect_stdout(io.StringIO()):
        for _ in range(repeats):
            session.lookup_title()
            rows = session.header_lines()
            renderer.header(session)

    assert all(count <= 1 for count in title_of.calls.values())
    if bead is None:
        assert title_of.calls == {}
    else:
        assert set(title_of.calls) <= {bead}
    if isinstance(answer, str) and answer and bead is not None:
        assert f" \u00b7 {answer}" in rows[0]
