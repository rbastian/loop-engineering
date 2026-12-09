"""prices.json and the cost estimates made from it."""

import json
import re
import sys
from pathlib import Path

# One trailing bracketed suffix on a model ID, such as [1m] for a long context.
MODEL_SUFFIX = re.compile(r"\[[^\[\]]*\]$")
# One trailing effort level on a model ID, such as agy's gemini-4-hydrogen-medium.
# Google charges the same at every level, so the price is the base ID's.
EFFORT_SUFFIX = re.compile(r"-(?:low|medium|high|xhigh)$")


def read_prices(path: Path) -> dict:
    try:
        prices = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(prices, dict):
            raise TypeError("not a JSON object")
    except (OSError, ValueError, TypeError) as error:
        print(
            f"watch: cannot read {path} ({error}); every estimated cost is unknown",
            file=sys.stderr,
        )
        prices = {}
    return prices


def estimate(
    prices: dict,
    provider: str,
    model: str,
    *,
    inputs=0,
    cached=0,
    written=0,
    output=0,
) -> tuple[float, str] | None:
    """What one model's tokens cost at `provider`'s prices, and the price date.

    The counts are separate: `inputs` holds no cache reads, as Anthropic and
    Fireworks' Anthropic endpoint count it, so each token is billed once at
    its own rate. A cache write bills at cache_write, or at the input rate
    when the entry has none. None when the model, or its base ID without a
    bracketed suffix or an effort level, has no entry for the provider, or the
    entry is malformed.
    """
    entry = prices.get(model)
    for suffix in (MODEL_SUFFIX, EFFORT_SUFFIX):
        if entry is None:
            entry = prices.get(suffix.sub("", model))
    if not isinstance(entry, dict) or entry.get("provider") != provider:
        return None
    try:
        rates = [
            (inputs, entry["input"]),
            (cached, entry["cached_input"]),
            (written, entry.get("cache_write", entry["input"])),
            (output, entry["output"]),
        ]
        dollars = sum(count * rate for count, rate in rates) / 1_000_000
    except (KeyError, TypeError):
        return None
    return dollars, str(entry.get("checked", "?"))
