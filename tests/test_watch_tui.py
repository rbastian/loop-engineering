"""watcher/render.py --tui: a Rich Live screen with a pinned header and footer.

The scroll-region version crashed both watchers on a terminal resize
(RuntimeError: reentrant call inside BufferedWriter, 2026-10-14), so Rich owns
the screen now. These tests draw it into an in-memory console of a chosen size
and read the rows back. The `screen` fixture in conftest.py draws the session
of the Watcher `w`. What watch.main does with --tui is in test_watch_cli.py.
"""

from datetime import datetime, timedelta

import pytest

from loop.watcher.classify import SKILL_STYLE, classify
from loop.watcher.render import (
    LABEL_COLUMN,
    LINE_STYLES,
    PROVIDER_STYLE,
    REPAINT_SECONDS,
    Pinned,
    Renderer,
    header_rows,
    phase_line,
)

from ._watch_helpers import ROOT, rows, tui_console

rich_console = pytest.importorskip("rich.console")

STARTED = "2026-10-14T09:00:00+00:00"


def say(pinned, text: str) -> None:
    Renderer(pinned).write("09:00:00", "1", "label", text, 1)


def tool(command: str, at: str = STARTED) -> dict:
    return {
        "type": "assistant",
        "timestamp": at,
        "message": {
            "usage": {"output_tokens": 1, "input_tokens": 1},
            "content": [
                {"type": "tool_use", "name": "Bash", "input": {"command": command}}
            ],
        },
    }


def test_header_and_footer_stay_put_around_the_newest_lines(w, screen):
    w.session.name = "s.jsonl"
    renderer = Renderer(screen)
    for event in (
        {"type": "system", "subtype": "init", "model": "claude-opus-5"},
        tool("bd update agents-abc --claim"),
        tool(
            "uv run pytest -q",
            (datetime.fromisoformat(STARTED) + timedelta(minutes=3)).isoformat(),
        ),
    ):
        w.read(event, show=True, renderer=renderer)
    for n in range(60):
        say(screen, f"line {n}")
    screen_rows = rows(screen)

    assert len(screen_rows) == 24
    assert set(screen_rows[0]) == {"─"}
    assert screen_rows[1] == " Ralph · agents-abc"
    assert screen_rows[2].startswith(" session s.jsonl · started ")
    assert screen_rows[2].endswith(" · cc/claude-opus-5")
    assert set(screen_rows[3]) == {"─"}
    assert set(screen_rows[-3]) == {"─"}
    assert screen_rows[-2] == f" {w.session.totals()}"
    assert screen_rows[-1] == f" {phase_line(w.session)}"
    body = screen_rows[4:-3]
    assert body[-1].endswith("line 59")
    assert body[0].endswith("line 43")
    assert len(body) == 17


def test_a_resize_redraws_to_the_new_size_without_error(screen):
    for n in range(40):
        say(screen, f"line {n}")
    screen.live.console.size = (60, 12)

    screen.tick()
    smaller = rows(screen)

    assert len(smaller) == 12
    assert set(smaller[-3]) == {"─"}
    assert smaller[-4].endswith("line 39")
    assert screen.size == (60, 12)


def test_the_body_is_bounded(screen):
    for n in range(Pinned.BODY_LINES * 3):
        say(screen, f"line {n}")

    assert len(screen.body) == Pinned.BODY_LINES
    assert screen.body[-1][0].endswith(f"line {Pinned.BODY_LINES * 3 - 1}")


def test_a_finished_sessions_age_moves_while_the_watcher_is_idle(
    w, screen, painted, monkeypatch
):
    w.session.result_at = datetime.now().astimezone() - timedelta(minutes=2)
    screen.draw()
    assert "2m ago" in rows(screen)[-1]

    screen.tick()  # painted just now, same size: nothing to do
    assert len(painted) == 1

    w.session.result_at -= timedelta(minutes=5)
    monkeypatch.setattr(screen, "painted_at", screen.painted_at - REPAINT_SECONDS)
    screen.tick()

    assert len(painted) == 2
    assert "7m ago" in rows(screen)[-1]


def test_stop_releases_the_screen_and_is_safe_to_repeat(screen):
    screen.stop()
    screen.stop()

    assert screen.live is None


def test_source_has_no_resize_handler_or_scroll_region():
    loop = ROOT / "src" / "loop"
    source = (loop / "watcher" / "render.py").read_text() + (
        loop / "watch.py"
    ).read_text()

    assert "SIGWINCH" not in source
    assert "signal.signal" not in source
    assert "\\033[" not in source


def test_a_burst_of_lines_costs_one_repaint(screen, painted, monkeypatch):

    for n in range(100):
        say(screen, f"line {n}")
    assert painted == []

    screen.tick()
    screen.tick()

    assert len(painted) == 1


# --- the harness label (lpe-6v6.6) -------------------------------------------


def fw_session(w, renderer=None, name: str = "20261105-101500.jsonl") -> None:
    w.session.name = name
    w.read(
        {
            "type": "loop.session",
            "engine": "fw",
            "model": "deepseek-flash-latest[1m]",
            "started": STARTED,
        },
        show=True,
        renderer=renderer or Renderer(),
    )


def test_the_provider_part_of_the_label_has_its_own_style(w):
    fw_session(w)

    row = header_rows(w.session, 120)[1]

    styled = [(row.plain[span.start : span.end], str(span.style)) for span in row.spans]
    assert styled == [("@fw", PROVIDER_STYLE)]
    assert row.plain.endswith(" · cc@fw/deepseek-flash-latest[1m]")


def test_a_label_without_a_provider_is_left_plain(w):
    w.session.name = "s.jsonl"
    w.read(
        {"type": "system", "subtype": "init", "model": "claude-opus-5"},
        show=True,
        renderer=Renderer(),
    )

    assert header_rows(w.session, 120)[1].spans == []


def test_a_narrow_pane_keeps_the_whole_label(w, monkeypatch):
    pinned = Pinned(enabled=True, session_of=lambda: w.session)
    pinned.enabled = True
    pinned.start(tui_console(width=60, height=12))
    try:
        fw_session(w, Renderer(pinned))
        row = rows(pinned)[2]
    finally:
        pinned.stop()

    assert row.endswith(" · cc@fw/deepseek-flash-latest[1m]"), row
    assert "20261105-101500.jsonl" not in row
    assert "…" in row


# --- skill calls stand out (lpe-f2p) -----------------------------------------


def assistant(block: dict) -> dict:
    return {"type": "assistant", "timestamp": STARTED, "message": {"content": [block]}}


def skill(name: str) -> dict:
    return assistant({"type": "tool_use", "name": "Skill", "input": {"skill": name}})


def codex_started(command: str) -> dict:
    return {
        "type": "item.started",
        "item": {"type": "command_execution", "command": command},
    }


def body_line(w, screen, event: dict) -> tuple[str, str | None]:
    renderer = Renderer(screen)
    w.read(event, show=True, renderer=renderer)
    renderer.flush_pending()
    return screen.body[-1]


def test_a_code_review_skill_call_has_the_skill_style_from_its_label(w, screen):
    text, style = body_line(w, screen, skill("code-review"))

    assert style == SKILL_STYLE == "bold #af87ff"
    assert text[LABEL_COLUMN:].startswith("skill")
    assert "/code-review" in text
    painted = screen.layout["body"].renderable
    lines = list(painted.render(screen.live.console, screen.live.console.options))
    spans = [(span.start, span.end, str(span.style)) for span in lines[-1].spans]
    assert spans == [(LABEL_COLUMN, len(text), "bold #af87ff")]


def test_simplify_keeps_its_review_label_and_phase_and_has_the_skill_style(w, screen):
    text, style = body_line(w, screen, skill("simplify"))

    assert classify(skill("simplify")["message"]["content"][0], w.session.cwd) == (
        "2",
        "REVIEW",
        "/simplify",
    )
    assert "PHASE 2" in text and "REVIEW" in text
    assert style == SKILL_STYLE
    assert w.session.phase == "PHASE 2 REVIEW"


def test_a_codex_exec_review_command_has_the_skill_style(w, screen):
    w.session.engine = "codex"

    text, style = body_line(
        w, screen, codex_started("/bin/zsh -lc 'codex exec review --base \"$BASE\"'")
    )

    assert "codex exec review" in text
    assert style == SKILL_STYLE


@pytest.mark.parametrize(
    "event, style",
    [
        (assistant({"type": "text", "text": "Done."}), LINE_STYLES["says"]),
        (
            assistant({"type": "thinking", "thinking": "Hmm."}),
            LINE_STYLES["thinking"],
        ),
        (tool("uv run pytest -q"), None),
        (tool("codex exec --json 'hi'"), None),
    ],
    ids=["says", "thinking", "bash", "codex-exec-not-review"],
)
def test_says_thinking_and_ordinary_tool_lines_keep_their_styles(
    w, screen, event, style
):
    assert body_line(w, screen, event)[1] == style


def test_plain_mode_prints_a_skill_call_without_escape_codes(w, capsys, monkeypatch):
    renderer = Renderer(Pinned(enabled=False))

    w.read(skill("code-review"), show=True, renderer=renderer)
    renderer.flush_pending()

    out = capsys.readouterr().out
    assert "/code-review" in out and "\x1b" not in out
