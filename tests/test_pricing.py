"""What a session cost: the footer, the watcher total and prices.json.

Every Claude session log ends in a `result` event carrying total_cost_usd.
The watcher total spans the logs a watcher has followed; the session figure
does not. Claude Code has no price for a Fireworks model, so the watcher
prices an fw session itself from src/loop/data/prices.json (lpe-6v6.2), and an agy
session from its google entries (lpe-43r).
"""

import json
from datetime import datetime

import pytest

import loop.watcher.summary
from loop.watch import main
from loop.watcher import core

from ._watch_helpers import (
    FW_MODEL,
    NEXT_MODEL,
    RESTARTED,
    ROOT,
    Stop,
    feed_log,
    fw_log,
    fw_result,
    paths,
    result_line,
    session_log,
    usage,
)

pytestmark = pytest.mark.usefixtures("watch_env")


# --- the footer and the watcher total -----------------------------------------


def test_the_footer_shows_the_session_cost_and_the_watcher_total(w, tmp_path):
    feed_log(w, session_log(tmp_path / "20261002-114315.jsonl", result_line()))

    totals = w.session.totals()
    assert "session $5.38 est." in totals
    assert "watcher $5.38 est. over 1 sessions" in totals


def test_before_any_result_the_cost_is_promised_not_shown(w, tmp_path):
    """A live session has no exact figure yet, and watch.py will not estimate
    one: the assistant events undercount output by roughly a quarter of the
    cost, and a price table here would drift against the API's."""
    feed_log(w, session_log(tmp_path / "20261002-114315.jsonl"))

    totals = w.session.totals()
    assert "session cost at end" in totals
    assert "watcher $0.00 est. over 0 sessions" in totals


def test_a_repeated_result_event_counts_once(w, tmp_path):
    """Background tasks re-report a running total, so one log can hold several
    result events. The last one replaces the session's cost; adding them would
    bill the watcher several times for one session."""
    feed_log(
        w,
        session_log(
            tmp_path / "20261002-114315.jsonl",
            result_line(cost=2.00),
            result_line(cost=5.38),
        ),
    )

    totals = w.session.totals()
    assert "session $5.38 est." in totals
    assert "watcher $5.38 est. over 1 sessions" in totals


def test_two_logs_in_sequence_add_up(w, renderer, tmp_path):
    """The watcher total spans the rollover; the session figure does not.
    Session is recreated per log, so the total cannot live on it."""
    first = session_log(tmp_path / "20261002-114315.jsonl", result_line(cost=2.00))
    second = session_log(
        tmp_path / "20261002-131500.jsonl",
        result_line(cost=5.38),
        model=NEXT_MODEL,
        at=RESTARTED,
    )

    with pytest.raises(Stop):
        core.follow(paths(first, second), w, renderer)

    totals = w.session.totals()
    assert "session $5.38 est." in totals, "the session figure outlived its log"
    assert "watcher $7.38 est. over 2 sessions" in totals


def test_a_result_without_a_cost_adds_nothing(w, tmp_path):
    """An older CLI reports no total_cost_usd. The watcher must not raise, and
    must not count the session at a cost it does not know."""
    feed_log(w, session_log(tmp_path / "20261002-114315.jsonl", result_line(cost=None)))

    assert "watcher $0.00 est. over 0 sessions" in w.session.totals()


# --- prices.json and the estimate (lpe-6v6.2) ---------------------------------


def test_prices_json_has_the_default_fw_model():
    prices = json.loads((ROOT / "src" / "loop" / "data" / "prices.json").read_text())

    entry = prices["deepseek-flash-latest"]
    assert entry["provider"] == "fireworks"
    for key in ("input", "cached_input", "output"):
        assert isinstance(entry[key], (int, float)), key
    assert datetime.strptime(entry["checked"], "%Y-%m-%d")


def test_every_price_entry_is_complete():
    prices = json.loads((ROOT / "src" / "loop" / "data" / "prices.json").read_text())

    for model, entry in prices.items():
        assert entry["provider"] in ("fireworks", "openai", "google"), model
        for key in ("input", "cached_input", "output"):
            assert entry[key] >= 0, (model, key)
        assert datetime.strptime(entry["checked"], "%Y-%m-%d"), model


def test_the_real_table_prices_the_default_fw_model(w):
    assert w.estimate("fireworks", FW_MODEL, inputs=1) is not None


def test_cache_writes_bill_at_their_own_rate_or_as_input(w, fw_prices):
    # The second model has a cache_write rate: 1M writes at $1.50.
    # The first has none, so its 1M writes bill as input at $1.00.
    tokens = {"inputs": 1_000_000, "written": 1_000_000}

    assert w.estimate("fireworks", "deepseek-flash-latest", **tokens) == (
        pytest.approx(2.00),
        "2026-11-05",
    )
    assert w.estimate("fireworks", "priced-with-writes", **tokens) == (
        pytest.approx(2.50),
        "2026-11-01",
    )


def test_a_bracketed_suffix_finds_the_base_entry(w, fw_prices):
    assert w.estimate("fireworks", "deepseek-flash-latest[1m]", output=1) == (
        pytest.approx(2.00 / 1_000_000),
        "2026-11-05",
    )
    assert w.estimate("fireworks", "deepseek-flash-latest[1m][x]", output=1) is None


def test_another_providers_entry_does_not_price_the_model(w, fw_prices):
    assert w.estimate("fireworks", "gpt-5", inputs=1) is None


def test_without_prices_json_the_note_still_writes(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(loop.watcher.summary, "PRICES_PATH", tmp_path / "missing.json")
    result = fw_result(**{FW_MODEL: usage(inputs=1_000_000)})
    log = fw_log(tmp_path / "20261105-101500.jsonl", result)

    assert main(["--summary", str(log), "--agent", "Ralph"]) == 0

    captured = capsys.readouterr()
    summary = json.loads(captured.out)
    assert summary["cost"] is None
    assert "cost unknown (fw), model not in prices.json" in summary["note"]
    assert captured.err.count("every estimated cost is unknown") == 1, captured.err


def test_an_unreadable_prices_json_warns_once(w, tmp_path, capsys, monkeypatch):
    bad = tmp_path / "prices.json"
    bad.write_text("{ not json")
    monkeypatch.setattr(w, "prices_path", bad)

    assert w.estimate("fireworks", FW_MODEL, inputs=1) is None
    assert w.estimate("fireworks", FW_MODEL, inputs=1) is None

    assert capsys.readouterr().err.count("every estimated cost is unknown") == 1


def test_a_malformed_entry_is_no_price(w, tmp_path, monkeypatch):
    bad = tmp_path / "prices.json"
    bad.write_text(json.dumps({FW_MODEL: {"provider": "fireworks", "input": "x"}}))
    monkeypatch.setattr(w, "prices_path", bad)

    assert w.estimate("fireworks", FW_MODEL, inputs=1) is None


def test_prices_json_has_the_gemini_4_hydrogen_entry():
    prices = json.loads((ROOT / "src" / "loop" / "data" / "prices.json").read_text())

    assert prices["gemini-4-hydrogen"] == {
        "provider": "google",
        "input": 1.50,
        "cached_input": 0.075,
        "output": 7.50,
        "checked": "2026-11-29",
    }
