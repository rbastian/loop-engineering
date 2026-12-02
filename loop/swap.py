#!/usr/bin/env python3
# /// script
# requires-python = ">=3.13"
# dependencies = []
# ///
"""Select engines, models and reasoning effort for coder and reviewer loops,
and optionally hot-swap them automatically when provider quotas run high.

Terminal-manager agnostic: swap.py reads and writes `.loop/loop.toml`
atomically (validated through config.py). `run.sh` re-reads `.loop/loop.toml`
before each session, so swaps take effect on the next session without finding,
stopping or starting any processes, never interrupt an active bead, and persist
across restarts.

Subcommands:
  swap.py status                         Show loop.toml settings and provider quotas
  swap.py menu                           Interactive effort-matched pairing picker
  swap.py set <coder> <reviewer>         Update both roles in .loop/loop.toml
  swap.py set --coder X [--reviewer Y]   Update one or both roles in .loop/loop.toml
  swap.py auto [--once] [--dry-run]      Update .loop/loop.toml based on provider usage
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

VALID_ENGINES = ("claude", "codex", "fw", "agy")
VALID_EFFORTS = ("", "low", "medium", "high")

DEFAULT_FIVE_HOUR_THRESHOLD = 85.0
DEFAULT_WEEKLY_THRESHOLD = 95.0
DEFAULT_POLL_INTERVAL = 60

DEFAULT_CODER_ORDER = ("codex", "sonnet", "agy")
DEFAULT_REVIEWER_ORDER = ("agy", "sonnet", "codex")

MENU_PAIRINGS: tuple[tuple[str, str, str], ...] = (
    ("codex", "agy", "codex (high) + agy (med)       [Cross-provider workhorse]"),
    ("agy", "codex", "agy (high) + codex (med)       [When Codex 5h is high]"),
    ("sonnet", "codex", "sonnet (high) + codex (med)    [When Antigravity 5h is high]"),
    (
        "sonnet",
        "agy",
        "sonnet (high) + agy (med)      [When Codex 5h is high & Claude has room]",
    ),
    ("codex", "sonnet", "codex (high) + sonnet (med)    [Fast Claude review]"),
    (
        "opus",
        "agy-high",
        "opus (high) + agy (high)       [Heavy-duty architecture beads]",
    ),
    (
        "codex",
        "agy-high",
        "codex (high) + agy (high)      [Heavy-duty non-Claude pairing]",
    ),
)


class SwapError(Exception):
    """User-facing error with a clean message."""


@dataclass(frozen=True)
class ModelSpec:
    """Resolved engine, model, and reasoning effort for one loop role."""

    engine: str
    model: str
    effort: str

    @property
    def label(self) -> str:
        model = self.model or "default"
        effort = self.effort or "default"
        return f"{self.engine}/{model} (effort:{effort})"


@dataclass(frozen=True)
class ProviderQuota:
    """Snapshot of a provider's current rate-limit utilization."""

    engine: str
    five_hour_pct: float | None = None
    five_hour_resets_at: float | None = None
    weekly_pct: float | None = None
    weekly_resets_at: float | None = None
    rate_limited: bool = False
    source: str = ""

    def active_five_hour(self, now: float) -> float | None:
        if self.five_hour_pct is None:
            return None
        if self.five_hour_resets_at is not None and self.five_hour_resets_at <= now:
            return 0.0
        return self.five_hour_pct

    def active_weekly(self, now: float) -> float | None:
        if self.weekly_pct is None:
            return None
        if self.weekly_resets_at is not None and self.weekly_resets_at <= now:
            return 0.0
        return self.weekly_pct

    def is_hot(
        self,
        now: float,
        *,
        five_hour_threshold: float = DEFAULT_FIVE_HOUR_THRESHOLD,
        weekly_threshold: float = DEFAULT_WEEKLY_THRESHOLD,
    ) -> bool:
        if self.rate_limited:
            return True
        fh = self.active_five_hour(now)
        if fh is not None and fh >= five_hour_threshold:
            return True
        wk = self.active_weekly(now)
        return bool(wk is not None and wk >= weekly_threshold)

    def hot_reason(
        self,
        now: float,
        *,
        five_hour_threshold: float = DEFAULT_FIVE_HOUR_THRESHOLD,
        weekly_threshold: float = DEFAULT_WEEKLY_THRESHOLD,
    ) -> str | None:
        if self.rate_limited:
            return "rate-limited"
        fh = self.active_five_hour(now)
        if fh is not None and fh >= five_hour_threshold:
            return f"5h at {fh:.0f}% (>= {five_hour_threshold:.0f}%)"
        wk = self.active_weekly(now)
        if wk is not None and wk >= weekly_threshold:
            return f"weekly at {wk:.0f}% (>= {weekly_threshold:.0f}%)"
        return None


@dataclass(frozen=True)
class SwapAction:
    """One planned config update (or deferred notice) from auto mode."""

    role: str
    target: ModelSpec | None
    reason: str
    deferred: bool = False


def _load_config_module():
    """Load the sibling config.py from loop/ or .loop/."""
    config_path = Path(__file__).resolve().parent / "config.py"
    spec = importlib.util.spec_from_file_location("loop_config_sibling", config_path)
    if spec is None or spec.loader is None:
        raise SwapError(f"cannot load sibling config.py at {config_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def default_effort_for(role: str) -> str:
    """Role-ideal effort default: high for coder, medium for reviewer."""
    return "medium" if role == "reviewer" else "high"


def resolve_spec(
    raw: str,
    role: str,
    *,
    which: Callable[[str], str | None] = shutil.which,
    check_installed: bool = True,
) -> ModelSpec:
    """Resolve a shortcut or `<engine>:<model>[@<effort>]` spec for a role.

    Engine shortcuts avoid fixed third-party model versions: `codex` and `agy`
    leave `model` empty so each CLI uses its own configured default model and
    applies `--effort` / `model_reasoning_effort`. Pass `<engine>:<model>[@<effort>]`
    to pin any specific model.
    """
    if role not in ("coder", "reviewer"):
        raise SwapError(f"role must be coder or reviewer (got: {role})")

    default_effort = default_effort_for(role)
    spec = raw.strip()
    effort = default_effort

    shortcuts: dict[str, tuple[str, str, str | None]] = {
        "claude": ("claude", "", None),
        "claude-high": ("claude", "", "high"),
        "claude-med": ("claude", "", "medium"),
        "claude-low": ("claude", "", "low"),
        "opus": ("claude", "claude-opus-5-5", None),
        "opus-high": ("claude", "claude-opus-5-5", "high"),
        "opus-med": ("claude", "claude-opus-5-5", "medium"),
        "opus-low": ("claude", "claude-opus-5-5", "low"),
        "sonnet": ("claude", "claude-sonnet-5-5", None),
        "sonnet-high": ("claude", "claude-sonnet-5-5", "high"),
        "sonnet-med": ("claude", "claude-sonnet-5-5", "medium"),
        "sonnet-low": ("claude", "claude-sonnet-5-5", "low"),
        "codex": ("codex", "", None),
        "codex-high": ("codex", "", "high"),
        "codex-med": ("codex", "", "medium"),
        "codex-low": ("codex", "", "low"),
        "agy": ("agy", "", None),
        "agy-high": ("agy", "", "high"),
        "agy-med": ("agy", "", "medium"),
        "agy-low": ("agy", "", "low"),
    }

    if spec in shortcuts:
        engine, model, explicit_effort = shortcuts[spec]
        if explicit_effort is not None:
            effort = explicit_effort
    elif ":" in spec:
        engine, tail = spec.split(":", 1)
        if "@" in tail:
            model, effort = tail.rsplit("@", 1)
        else:
            model = tail
    else:
        raise SwapError(
            f"unknown model spec {spec!r}. Use a shortcut "
            "(codex, agy, claude, sonnet, opus, with optional -high/-med/-low) "
            "or <engine>:<model>[@<effort>]"
        )

    if engine not in VALID_ENGINES:
        raise SwapError(f"engine must be claude, codex, fw or agy (got: {engine!r})")
    if effort not in VALID_EFFORTS:
        raise SwapError(f"effort must be low, medium or high (got: {effort!r})")
    if engine == "fw" and not model:
        raise SwapError(
            "fw requires an explicit model (e.g. fw:deepseek-flash-latest[1m])"
        )
    if check_installed and not which(engine):
        raise SwapError(f"engine CLI {engine!r} is not on PATH")
    return ModelSpec(engine=engine, model=model, effort=effort)


def discover_config_file(explicit: Path | None = None) -> Path:
    """Locate `.loop/loop.toml` from `--file`, script location, or cwd parents."""
    if explicit is not None:
        return explicit.resolve()
    sibling = Path(__file__).resolve().parent / "loop.toml"
    if sibling.exists():
        return sibling
    cwd = Path.cwd().resolve()
    for candidate in (cwd, *cwd.parents):
        toml_path = candidate / ".loop" / "loop.toml"
        if toml_path.exists():
            return toml_path
    raise SwapError(
        "could not find .loop/loop.toml here or in any parent; pass --file PATH"
    )


def load_loop_config(path: Path) -> dict:
    """Validate and load `.loop/loop.toml` via the sibling config.py."""
    config = _load_config_module()
    try:
        return config.load(path)
    except config.ConfigError as error:
        raise SwapError(str(error)) from None


def _toml_string(value: str) -> str:
    return json.dumps(value)


def update_toml_roles(text: str, updates: dict[str, ModelSpec]) -> str:
    """Update `engine`, `model`, and `effort` under `[coder]` / `[reviewer]`.

    Preserves unrelated tables, keys, blank lines, and comments.
    """
    lines = text.splitlines(keepends=True)
    header_re = re.compile(r"^\s*\[([^\]]+)\]\s*(?:#.*)?$")
    key_re = re.compile(r"^(\s*)([A-Za-z0-9_-]+)\s*=.*$")

    # Find line ranges for each requested table.
    sections: dict[str, tuple[int, int]] = {}
    current_name: str | None = None
    current_start = 0
    for idx, line in enumerate(lines):
        match = header_re.match(line)
        if match:
            if current_name is not None:
                sections[current_name] = (current_start, idx)
            current_name = match.group(1).strip()
            current_start = idx
    if current_name is not None:
        sections[current_name] = (current_start, len(lines))

    for role in updates:
        if role not in sections:
            raise SwapError(f"loop.toml is missing [{role}] table")

    # Apply edits from bottom-most section upward so earlier indices stay valid.
    for role in sorted(updates, key=lambda r: sections[r][0], reverse=True):
        spec = updates[role]
        desired = {
            "engine": spec.engine,
            "model": spec.model,
            "effort": spec.effort,
        }
        start, end = sections[role]
        body = lines[start + 1 : end]
        seen: set[str] = set()
        new_body: list[str] = []
        newline = "\n"
        if lines and lines[start].endswith("\r\n"):
            newline = "\r\n"

        for line in body:
            m = key_re.match(line)
            if m and m.group(2) in desired:
                indent, key = m.group(1), m.group(2)
                seen.add(key)
                new_body.append(
                    f"{indent}{key} = {_toml_string(desired[key])}{newline}"
                )
            else:
                new_body.append(line)

        missing = [k for k in ("engine", "model", "effort") if k not in seen]
        if missing:
            # Insert missing keys before trailing blank/comment lines of the section.
            insert_at = len(new_body)
            while insert_at > 0 and (
                not new_body[insert_at - 1].strip()
                or new_body[insert_at - 1].lstrip().startswith("#")
            ):
                insert_at -= 1
            if insert_at > 0 and not new_body[insert_at - 1].endswith(("\n", "\r\n")):
                new_body[insert_at - 1] += newline
            additions = [
                f"{key} = {_toml_string(desired[key])}{newline}" for key in missing
            ]
            new_body[insert_at:insert_at] = additions

        lines[start + 1 : end] = new_body

    result = "".join(lines)
    if result and not result.endswith(("\n", "\r\n")):
        result += "\n"
    return result


def write_role_specs(
    path: Path,
    updates: dict[str, ModelSpec],
    *,
    dry_run: bool = False,
) -> dict:
    """Validate and atomically write role updates into `.loop/loop.toml`."""
    current = load_loop_config(path)
    original = path.read_text(encoding="utf-8")
    updated_text = update_toml_roles(original, updates)

    if dry_run:
        for role, spec in updates.items():
            cur = current[role]
            old_spec = ModelSpec(cur["engine"], cur["model"], cur["effort"])
            print(f"[dry-run] {cur['name']} ({role}): {old_spec.label} -> {spec.label}")
        return current

    config = _load_config_module()
    fd, tmp_name = tempfile.mkstemp(
        prefix=".loop.toml.", suffix=".tmp", dir=path.parent
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(updated_text)
        validated = config.load(tmp_path)
        os.replace(tmp_path, path)
    except config.ConfigError as error:
        tmp_path.unlink(missing_ok=True)
        raise SwapError(f"refusing to write invalid loop.toml:\n{error}") from None
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise

    for role, spec in updates.items():
        name = validated[role]["name"]
        print(
            f"Updated {name} ({role}) -> {spec.label} in {path} (takes effect next session)"
        )
    return validated


def _parse_iso_epoch(raw: object) -> float | None:
    if isinstance(raw, (int, float)):
        return float(raw)
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.timestamp()


def _session_log_paths(cfg: dict) -> tuple[Path, ...]:
    primary = Path(cfg["project"]["primary"])
    name = primary.name
    paths: list[Path] = []
    for role in ("coder", "reviewer"):
        agent = cfg[role]["name"].lower().replace(" ", "-")
        paths.append(Path("/tmp") / f"{name}-{agent}-sessions" / "current.jsonl")
    return tuple(paths)


def read_claude_quota(
    *,
    cache_path: Path | None = None,
    session_logs: tuple[Path, ...] = (),
    now: float | None = None,
) -> ProviderQuota:
    """Read Claude rate limits from ~/.cache/herdr-usage/claude.json and session JSONLs."""
    now = time.time() if now is None else now
    cache_file = cache_path or (Path.home() / ".cache/herdr-usage/claude.json")
    five_hour: float | None = None
    five_reset: float | None = None
    weekly: float | None = None
    weekly_reset: float | None = None
    rate_limited = False
    source = ""

    if cache_file.exists():
        try:
            data = json.loads(cache_file.read_text(encoding="utf-8"))
            limits = data.get("rate_limits") or {}
            fh = limits.get("five_hour")
            if isinstance(fh, dict):
                pct = fh.get("used_percentage")
                if pct is None:
                    pct = fh.get("utilization")
                if isinstance(pct, (int, float)):
                    five_hour = float(pct)
                    five_reset = _parse_iso_epoch(fh.get("resets_at"))
                    source = str(cache_file)
            wk = limits.get("seven_day")
            if isinstance(wk, dict):
                pct = wk.get("used_percentage")
                if pct is None:
                    pct = wk.get("utilization")
                if isinstance(pct, (int, float)):
                    weekly = float(pct)
                    weekly_reset = _parse_iso_epoch(wk.get("resets_at"))
                    source = str(cache_file)
        except (OSError, json.JSONDecodeError):
            pass

    for log_path in session_logs:
        if not log_path.exists():
            continue
        try:
            lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in reversed(lines[-200:]):
            if "rate_limit" not in line:
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            if entry.get("type") == "rate_limit_event":
                info = entry.get("rate_limit_info") or {}
                resets_at = _parse_iso_epoch(info.get("resetsAt"))
                status = info.get("status")
                if status == "rejected" and (resets_at is None or resets_at > now):
                    rate_limited = True
                    source = str(log_path)
                util = info.get("utilization")
                rl_type = info.get("rateLimitType")
                if isinstance(util, (int, float)):
                    pct = float(util) * 100.0 if util <= 1.0 else float(util)
                    if rl_type == "five_hour" and (
                        five_reset is None or (resets_at or 0) >= five_reset
                    ):
                        five_hour = pct
                        five_reset = resets_at
                        source = str(log_path)
                    elif rl_type == "seven_day" and (
                        weekly_reset is None or (resets_at or 0) >= weekly_reset
                    ):
                        weekly = pct
                        weekly_reset = resets_at
                        source = str(log_path)
                break

    return ProviderQuota(
        engine="claude",
        five_hour_pct=five_hour,
        five_hour_resets_at=five_reset,
        weekly_pct=weekly,
        weekly_resets_at=weekly_reset,
        rate_limited=rate_limited,
        source=source,
    )


def read_codex_quota(*, sessions_dir: Path | None = None) -> ProviderQuota:
    """Read newest Codex rate_limits snapshot from ~/.codex/sessions."""
    base = sessions_dir or (Path.home() / ".codex/sessions")
    if not base.exists():
        return ProviderQuota(engine="codex")
    candidates = sorted(
        base.rglob("*.jsonl"),
        key=lambda p: p.stat().st_mtime if p.exists() else 0.0,
        reverse=True,
    )
    for path in candidates[:15]:
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in reversed(lines):
            if "rate_limits" not in line:
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            payload = entry.get("payload")
            rl = (
                payload.get("rate_limits") if isinstance(payload, dict) else None
            ) or entry.get("rate_limits")
            if not isinstance(rl, dict):
                continue
            primary = rl.get("primary") if isinstance(rl.get("primary"), dict) else {}
            secondary = (
                rl.get("secondary") if isinstance(rl.get("secondary"), dict) else {}
            )
            fh = primary.get("used_percent")
            wk = secondary.get("used_percent")
            return ProviderQuota(
                engine="codex",
                five_hour_pct=float(fh) if isinstance(fh, (int, float)) else None,
                five_hour_resets_at=_parse_iso_epoch(primary.get("resets_at")),
                weekly_pct=float(wk) if isinstance(wk, (int, float)) else None,
                weekly_resets_at=_parse_iso_epoch(secondary.get("resets_at")),
                rate_limited=bool(rl.get("rate_limit_reached_type")),
                source=str(path),
            )
    return ProviderQuota(engine="codex")


def parse_agy_usage(output: str) -> ProviderQuota:
    """Parse `agy -p /usage` output (tab- or space-separated) for Gemini Models."""
    five_hour: float | None = None
    five_reset: float | None = None
    weekly: float | None = None
    weekly_reset: float | None = None

    for line in output.splitlines():
        if "\t" in line:
            parts = [p.strip() for p in line.split("\t")]
        else:
            parts = [p.strip() for p in re.split(r"\s{2,}", line.strip())]
        if len(parts) < 3:
            continue
        group, limit_name, remaining = parts[0], parts[1], parts[2]
        reset_raw = parts[3] if len(parts) >= 4 else ""
        if group.lower() != "gemini models":
            continue
        match = re.match(r"^(\d+(?:\.\d+)?)%$", remaining)
        if not match:
            continue
        pct_remaining = float(match.group(1))
        if not 0.0 <= pct_remaining <= 100.0:
            continue
        used = round(100.0 - pct_remaining, 2)
        reset_epoch = _parse_iso_epoch(reset_raw)
        if limit_name == "Five Hour Limit Remaining":
            five_hour, five_reset = used, reset_epoch
        elif limit_name == "Weekly Limit Remaining":
            weekly, weekly_reset = used, reset_epoch

    return ProviderQuota(
        engine="agy",
        five_hour_pct=five_hour,
        five_hour_resets_at=five_reset,
        weekly_pct=weekly,
        weekly_resets_at=weekly_reset,
        source="agy -p /usage" if (five_hour is not None or weekly is not None) else "",
    )


def read_agy_quota(
    *,
    agy_bin: str | None = None,
    run_cmd: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> ProviderQuota:
    """Query Antigravity CLI (`/usage`) for current quota."""
    binary = agy_bin or shutil.which("agy")
    if not binary:
        return ProviderQuota(engine="agy")
    try:
        res = run_cmd(
            [binary, "-p", "/usage"],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ProviderQuota(engine="agy")
    if res.returncode != 0:
        return ProviderQuota(engine="agy")
    return parse_agy_usage(res.stdout or "")


def collect_quotas(
    cfg: dict | None = None,
    *,
    now: float | None = None,
) -> dict[str, ProviderQuota]:
    """Collect current quota snapshots for claude, codex, and agy."""
    logs = _session_log_paths(cfg) if cfg is not None else ()
    return {
        "claude": read_claude_quota(session_logs=logs, now=now),
        "codex": read_codex_quota(),
        "agy": read_agy_quota(),
    }


def choose_auto_swaps(
    current_specs: dict[str, ModelSpec],
    quotas: dict[str, ProviderQuota],
    *,
    now: float,
    enabled_engines: tuple[str, ...] = ("codex", "agy", "claude"),
    coder_order: tuple[str, ...] = DEFAULT_CODER_ORDER,
    reviewer_order: tuple[str, ...] = DEFAULT_REVIEWER_ORDER,
    five_hour_threshold: float = DEFAULT_FIVE_HOUR_THRESHOLD,
    weekly_threshold: float = DEFAULT_WEEKLY_THRESHOLD,
    which: Callable[[str], str | None] = shutil.which,
) -> list[SwapAction]:
    """Decide which roles (if any) should update in `.loop/loop.toml`.

    Because `run.sh` re-reads `.loop/loop.toml` only before each new session,
    writing an updated role never interrupts an active bead.

    Rules:
    1. Only swap a role when its current provider is hot (>= threshold or
       rate-limited), or when both roles share one provider while a healthy
       alternative exists.
    2. Keep coder and reviewer on different providers whenever >=2 healthy
       providers are available.
    3. Apply role-ideal effort defaults automatically (`high` coder, `medium`
       reviewer) via `resolve_spec()`.
    """
    enabled = set(enabled_engines)
    installed = {e for e in enabled if which(e)}

    def healthy(engine: str) -> bool:
        if engine not in installed:
            return False
        quota = quotas.get(engine)
        if quota is None:
            return True
        return not quota.is_hot(
            now,
            five_hour_threshold=five_hour_threshold,
            weekly_threshold=weekly_threshold,
        )

    def pick_for(role: str, avoid_engine: str | None) -> ModelSpec | None:
        order = coder_order if role == "coder" else reviewer_order
        candidates: list[ModelSpec] = []
        for raw in order:
            try:
                spec = resolve_spec(raw, role, which=which, check_installed=True)
            except SwapError:
                continue
            if spec.engine in enabled and healthy(spec.engine):
                candidates.append(spec)
        for spec in candidates:
            if spec.engine != avoid_engine:
                return spec
        return candidates[0] if candidates else None

    actions: list[SwapAction] = []
    planned_engine: dict[str, str | None] = {
        role: (current_specs[role].engine if role in current_specs else None)
        for role in ("coder", "reviewer")
    }

    for role in ("coder", "reviewer"):
        cur = current_specs.get(role)
        if cur is None:
            continue
        other = "reviewer" if role == "coder" else "coder"
        other_engine = planned_engine.get(other)
        cur_engine = cur.engine
        quota = quotas.get(cur_engine)
        reason = (
            quota.hot_reason(
                now,
                five_hour_threshold=five_hour_threshold,
                weekly_threshold=weekly_threshold,
            )
            if quota is not None
            else None
        )
        same_provider = (
            other_engine is not None
            and cur_engine == other_engine
            and any(healthy(e) and e != other_engine for e in installed)
        )
        if reason is None and not same_provider:
            continue
        trigger = reason or f"same provider as {other} ({cur_engine})"
        target = pick_for(role, avoid_engine=other_engine)
        if target is None or target.engine == cur_engine:
            actions.append(
                SwapAction(
                    role=role,
                    target=None,
                    reason=f"{trigger}; no healthier alternative provider available",
                    deferred=True,
                )
            )
            continue
        planned_engine[role] = target.engine
        actions.append(SwapAction(role=role, target=target, reason=trigger))

    return actions


def _format_reset(epoch: float | None, now: float) -> str:
    if epoch is None:
        return ""
    delta = epoch - now
    if delta <= 0:
        return "reset"
    mins = round(delta / 60)
    if mins < 60:
        return f"resets in {mins}m"
    hours, rem = divmod(mins, 60)
    if hours < 24:
        return f"resets in {hours}h {rem}m"
    days, rem_h = divmod(hours, 24)
    return f"resets in {days}d {rem_h}h"


def print_status(
    path: Path,
    cfg: dict,
    quotas: dict[str, ProviderQuota],
    *,
    now: float | None = None,
) -> None:
    now = time.time() if now is None else now
    print(f"=== Configured roles ({path}) ===")
    for role in ("coder", "reviewer"):
        r = cfg[role]
        spec = ModelSpec(r["engine"], r["model"], r["effort"])
        print(f"  {r['name']:<10} ({role:<8})  {spec.label}")

    print()
    print("=== Provider quotas ===")
    for eng in ("codex", "agy", "claude"):
        q = quotas.get(eng)
        if q is None or (
            q.five_hour_pct is None and q.weekly_pct is None and not q.rate_limited
        ):
            print(f"  {eng:<7} (no quota data)")
            continue
        fh = q.active_five_hour(now)
        wk = q.active_weekly(now)
        parts: list[str] = []
        if fh is not None:
            r = _format_reset(q.five_hour_resets_at, now)
            parts.append(f"5h {fh:.0f}%" + (f" ({r})" if r else ""))
        if wk is not None:
            r = _format_reset(q.weekly_resets_at, now)
            parts.append(f"weekly {wk:.0f}%" + (f" ({r})" if r else ""))
        if q.rate_limited:
            parts.append("RATE-LIMITED")
        print(f"  {eng:<7} {', '.join(parts)}")


def cmd_menu(path: Path, *, dry_run: bool = False) -> None:
    cfg = load_loop_config(path)
    print_status(path, cfg, collect_quotas(cfg))
    print()
    print("Pick an effort-matched pairing (or q to quit):")
    for idx, (_, _, desc) in enumerate(MENU_PAIRINGS, 1):
        print(f"  {idx}) {desc}")
    choice = input(f"Choice [1-{len(MENU_PAIRINGS)}, q]: ").strip()
    if choice.lower() in ("", "q"):
        return
    try:
        coder_raw, reviewer_raw, _ = MENU_PAIRINGS[int(choice) - 1]
    except (ValueError, IndexError) as exc:
        raise SwapError("cancelled") from exc
    targets = {
        "coder": resolve_spec(coder_raw, "coder"),
        "reviewer": resolve_spec(reviewer_raw, "reviewer"),
    }
    write_role_specs(path, targets, dry_run=dry_run)


def cmd_auto(
    path: Path,
    *,
    once: bool,
    dry_run: bool,
    interval: int,
    five_hour_threshold: float,
    weekly_threshold: float,
    engines: tuple[str, ...],
    coder_order: tuple[str, ...],
    reviewer_order: tuple[str, ...],
) -> None:
    """Poll provider quotas and update `.loop/loop.toml` away from hot providers."""
    while True:
        now = time.time()
        cfg = load_loop_config(path)
        current_specs = {
            role: ModelSpec(
                cfg[role]["engine"], cfg[role]["model"], cfg[role]["effort"]
            )
            for role in ("coder", "reviewer")
        }
        quotas = collect_quotas(cfg, now=now)
        actions = choose_auto_swaps(
            current_specs,
            quotas,
            now=now,
            enabled_engines=engines,
            coder_order=coder_order,
            reviewer_order=reviewer_order,
            five_hour_threshold=five_hour_threshold,
            weekly_threshold=weekly_threshold,
        )
        stamp = datetime.now().strftime("%H:%M:%S")
        if not actions:
            print(f"[{stamp}] auto: configured roles within quota limits")
        updates: dict[str, ModelSpec] = {}
        for action in actions:
            name = cfg[action.role]["name"]
            if action.deferred or action.target is None:
                print(f"[{stamp}] auto: {name} ({action.role}) — {action.reason}")
                continue
            print(
                f"[{stamp}] auto: switching {name} ({action.role}) -> "
                f"{action.target.label} ({action.reason})"
            )
            updates[action.role] = action.target
        if updates:
            write_role_specs(path, updates, dry_run=dry_run)
        if once:
            return
        time.sleep(interval)


def _csv_tuple(raw: str) -> tuple[str, ...]:
    return tuple(part.strip() for part in raw.split(",") if part.strip())


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--file",
        type=Path,
        default=argparse.SUPPRESS,
        help="path to .loop/loop.toml",
    )

    parser = argparse.ArgumentParser(
        prog="swap.py",
        description="Update coder/reviewer engine, model and effort in .loop/loop.toml, or auto-swap on usage.",
    )
    parser.add_argument(
        "--file",
        type=Path,
        default=None,
        help="path to .loop/loop.toml",
    )
    sub = parser.add_subparsers(dest="command")

    sub.add_parser("status", parents=[common], help="show configured roles and quotas")

    menu = sub.add_parser("menu", parents=[common], help="interactive pairing menu")
    menu.add_argument(
        "--dry-run", action="store_true", help="show changes without writing"
    )

    set_cmd = sub.add_parser(
        "set",
        parents=[common],
        help="update both roles (`set <coder> <reviewer>`) or one role (`--coder`/`--reviewer`)",
    )
    set_cmd.add_argument(
        "specs", nargs="*", help="optional `<coder> <reviewer>` positional specs"
    )
    set_cmd.add_argument(
        "--coder", default=None, help="engine/model spec for the coder role"
    )
    set_cmd.add_argument(
        "--reviewer", default=None, help="engine/model spec for the reviewer role"
    )
    set_cmd.add_argument(
        "--dry-run", action="store_true", help="show changes without writing"
    )

    auto = sub.add_parser(
        "auto",
        parents=[common],
        help="watch provider quotas and update .loop/loop.toml before limits hit",
    )
    auto.add_argument("--once", action="store_true", help="evaluate once and exit")
    auto.add_argument(
        "--dry-run", action="store_true", help="print planned changes without writing"
    )
    auto.add_argument(
        "--interval",
        type=int,
        default=DEFAULT_POLL_INTERVAL,
        help=f"seconds between quota checks (default: {DEFAULT_POLL_INTERVAL})",
    )
    auto.add_argument(
        "--threshold",
        type=float,
        default=DEFAULT_FIVE_HOUR_THRESHOLD,
        help=f"5-hour usage percent that triggers a swap (default: {DEFAULT_FIVE_HOUR_THRESHOLD:.0f})",
    )
    auto.add_argument(
        "--weekly-threshold",
        type=float,
        default=DEFAULT_WEEKLY_THRESHOLD,
        help=f"weekly usage percent that triggers a swap (default: {DEFAULT_WEEKLY_THRESHOLD:.0f})",
    )
    auto.add_argument(
        "--engines",
        default="codex,agy,claude",
        help="comma-separated enabled providers (default: codex,agy,claude)",
    )
    auto.add_argument(
        "--coder-order",
        default=",".join(DEFAULT_CODER_ORDER),
        help="preferred coder specs in order (default: codex,sonnet,agy)",
    )
    auto.add_argument(
        "--reviewer-order",
        default=",".join(DEFAULT_REVIEWER_ORDER),
        help="preferred reviewer specs in order (default: agy,sonnet,codex)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        path = discover_config_file(args.file)
        cmd = args.command or "status"
        if cmd == "status":
            cfg = load_loop_config(path)
            print_status(path, cfg, collect_quotas(cfg))
        elif cmd == "menu":
            cmd_menu(path, dry_run=args.dry_run)
        elif cmd == "set":
            coder_raw, reviewer_raw = args.coder, args.reviewer
            if args.specs:
                if len(args.specs) != 2 or coder_raw or reviewer_raw:
                    raise SwapError(
                        "pass either two positional specs (`set <coder> <reviewer>`) "
                        "or `--coder` / `--reviewer` flags"
                    )
                coder_raw, reviewer_raw = args.specs
            if not coder_raw and not reviewer_raw:
                raise SwapError(
                    "specify `<coder> <reviewer>` or `--coder` / `--reviewer`"
                )
            targets: dict[str, ModelSpec] = {}
            if coder_raw:
                targets["coder"] = resolve_spec(coder_raw, "coder")
            if reviewer_raw:
                targets["reviewer"] = resolve_spec(reviewer_raw, "reviewer")
            write_role_specs(path, targets, dry_run=args.dry_run)
        elif cmd == "auto":
            if args.interval < 1:
                raise SwapError("--interval must be at least 1 second")
            cmd_auto(
                path,
                once=args.once,
                dry_run=args.dry_run,
                interval=args.interval,
                five_hour_threshold=args.threshold,
                weekly_threshold=args.weekly_threshold,
                engines=_csv_tuple(args.engines),
                coder_order=_csv_tuple(args.coder_order),
                reviewer_order=_csv_tuple(args.reviewer_order),
            )
    except SwapError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
