"""Unit and integration tests for loop/swap.py and per-session loop.toml reload."""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

LOOP_DIR = Path(__file__).resolve().parent.parent
SWAP_PATH = LOOP_DIR / "swap.py"
RUN_SH = LOOP_DIR / "run.sh"
CONFIG_PY = LOOP_DIR / "config.py"

sys.path.insert(0, str(LOOP_DIR))
import swap


def _always_installed(name: str) -> str:
    return f"/usr/local/bin/{name}"


def _write_loop_toml(
    path: Path,
    *,
    primary: Path,
    coder_tree: Path,
    reviewer_tree: Path,
    coder_engine: str = "codex",
    coder_model: str = "",
    coder_effort: str = "high",
    reviewer_engine: str = "agy",
    reviewer_model: str = "",
    reviewer_effort: str = "medium",
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"""# Project configuration
[project]
primary = "{primary}"
bead_prefix = "demo"
human = "Owner"

[ship]
mode = "local"

[coder]
# Coder settings
name = "Ralph"
engine = "{coder_engine}"
model = "{coder_model}"
effort = "{coder_effort}"
worktree = "{coder_tree}"

[reviewer]
name = "Alice"
engine = "{reviewer_engine}"
model = "{reviewer_model}"
effort = "{reviewer_effort}"
worktree = "{reviewer_tree}"
""",
        encoding="utf-8",
    )
    return path


def test_is_stdlib_uv_script_with_no_hc_dependency():
    text = SWAP_PATH.read_text(encoding="utf-8")
    assert "# /// script" in text
    assert 'requires-python = ">=3.13"' in text
    assert "# dependencies = []" in text
    assert "HerdrBackend" not in text
    assert '["hc"' not in text
    assert '"hc"' not in text

    imported = set()
    for line in text.splitlines():
        words = line.split()
        if words[:1] in (["import"], ["from"]):
            imported.add(words[1].split(".")[0])
    assert imported <= set(sys.stdlib_module_names) | {"__future__"}


def test_resolve_spec_uses_role_ideal_efforts_and_no_fixed_gemini_names():
    assert swap.resolve_spec(
        "codex", "coder", which=_always_installed
    ) == swap.ModelSpec("codex", "", "high")
    assert swap.resolve_spec(
        "codex", "reviewer", which=_always_installed
    ) == swap.ModelSpec("codex", "", "medium")
    # agy shortcut leaves model empty so agy uses its own default model + --effort.
    assert swap.resolve_spec("agy", "coder", which=_always_installed) == swap.ModelSpec(
        "agy", "", "high"
    )
    assert swap.resolve_spec(
        "agy", "reviewer", which=_always_installed
    ) == swap.ModelSpec("agy", "", "medium")
    assert swap.resolve_spec(
        "agy-low", "coder", which=_always_installed
    ) == swap.ModelSpec("agy", "", "low")
    assert swap.resolve_spec(
        "sonnet", "reviewer", which=_always_installed
    ) == swap.ModelSpec("claude", "claude-sonnet-5-5", "medium")
    assert swap.resolve_spec(
        "claude", "coder", which=_always_installed
    ) == swap.ModelSpec("claude", "", "high")


def test_resolve_spec_explicit_engine_model_and_effort():
    assert swap.resolve_spec(
        "fw:deepseek-flash-latest[1m]", "coder", which=_always_installed
    ) == swap.ModelSpec("fw", "deepseek-flash-latest[1m]", "high")
    assert swap.resolve_spec(
        "agy:custom-model@medium", "coder", which=_always_installed
    ) == swap.ModelSpec("agy", "custom-model", "medium")
    assert swap.resolve_spec(
        "codex:gpt-6.2-sol@low", "reviewer", which=_always_installed
    ) == swap.ModelSpec("codex", "gpt-6.2-sol", "low")


def test_resolve_spec_validation_errors():
    with pytest.raises(swap.SwapError, match="unknown model spec"):
        swap.resolve_spec("mystery", "coder", which=_always_installed)
    with pytest.raises(swap.SwapError, match="engine must be"):
        swap.resolve_spec("openai:gpt-5", "coder", which=_always_installed)
    with pytest.raises(swap.SwapError, match="effort must be"):
        swap.resolve_spec("codex:gpt-6@ultra", "coder", which=_always_installed)
    with pytest.raises(swap.SwapError, match="fw requires an explicit model"):
        swap.resolve_spec("fw:", "coder", which=_always_installed)
    with pytest.raises(swap.SwapError, match="not on PATH"):
        swap.resolve_spec("codex", "coder", which=lambda _: None)


def test_write_role_specs_updates_toml_atomically_and_preserves_comments(
    tmp_path: Path,
):
    primary = tmp_path / "app"
    toml_path = _write_loop_toml(
        primary / ".loop" / "loop.toml",
        primary=primary,
        coder_tree=tmp_path / "app-ralph",
        reviewer_tree=tmp_path / "app-alice",
    )

    # Dry run leaves file untouched.
    before = toml_path.read_text(encoding="utf-8")
    swap.write_role_specs(
        toml_path,
        {"coder": swap.ModelSpec("claude", "claude-sonnet-5-5", "high")},
        dry_run=True,
    )
    assert toml_path.read_text(encoding="utf-8") == before

    # Single-role update preserves comments and leaves reviewer untouched.
    validated = swap.write_role_specs(
        toml_path,
        {"coder": swap.ModelSpec("claude", "claude-sonnet-5-5", "high")},
    )
    assert validated["coder"]["engine"] == "claude"
    assert validated["coder"]["model"] == "claude-sonnet-5-5"
    assert validated["coder"]["effort"] == "high"
    assert validated["reviewer"]["engine"] == "agy"
    assert validated["reviewer"]["effort"] == "medium"

    raw = toml_path.read_text(encoding="utf-8")
    assert "# Project configuration" in raw
    assert "# Coder settings" in raw


def test_write_role_specs_inserts_missing_effort_key_and_rejects_invalid(
    tmp_path: Path,
):
    primary = tmp_path / "app"
    toml_path = primary / ".loop" / "loop.toml"
    toml_path.parent.mkdir(parents=True)
    toml_path.write_text(
        f"""[project]
primary = "{primary}"
bead_prefix = "demo"
human = "Owner"

[ship]
mode = "local"

[coder]
name = "Ralph"
worktree = "{tmp_path / "app-ralph"}"

[reviewer]
name = "Alice"
worktree = "{tmp_path / "app-alice"}"
""",
        encoding="utf-8",
    )
    updated = swap.write_role_specs(
        toml_path,
        {
            "coder": swap.ModelSpec("codex", "", "high"),
            "reviewer": swap.ModelSpec("agy", "", "medium"),
        },
    )
    assert updated["coder"]["engine"] == "codex"
    assert updated["coder"]["effort"] == "high"
    assert updated["reviewer"]["engine"] == "agy"
    assert updated["reviewer"]["effort"] == "medium"

    # Invalid update (fw with empty model) is rejected without corrupting loop.toml.
    good_text = toml_path.read_text(encoding="utf-8")
    with pytest.raises(swap.SwapError, match="must be set when engine is fw"):
        swap.write_role_specs(toml_path, {"coder": swap.ModelSpec("fw", "", "high")})
    assert toml_path.read_text(encoding="utf-8") == good_text


def test_parse_agy_usage_handles_tabs_and_spaces():
    tab_out = (
        "Gemini Models\tWeekly Limit Remaining\t28%\t2026-12-04T06:02:22Z\n"
        "Gemini Models\tFive Hour Limit Remaining\t92%\t2026-11-29T14:52:49Z\n"
        "Claude and GPT models\tFive Hour Limit Remaining\t100%\t1970-01-01T00:00:00Z\n"
    )
    q = swap.parse_agy_usage(tab_out)
    assert q.engine == "agy"
    assert q.five_hour_pct == 8.0
    assert q.weekly_pct == 72.0
    assert q.five_hour_resets_at is not None

    space_out = (
        "Quota:\n"
        "Gemini Models          Weekly Limit Remaining     40%   2026-12-04 00:02 CST\n"
        "Gemini Models          Five Hour Limit Remaining  10%   2026-11-29 08:52 CST\n"
    )
    q2 = swap.parse_agy_usage(space_out)
    assert q2.five_hour_pct == 90.0
    assert q2.weekly_pct == 60.0


def test_read_claude_and_codex_quotas(tmp_path: Path):
    now = 1_800_000_000.0
    claude_cache = tmp_path / "claude.json"
    claude_cache.write_text(
        json.dumps(
            {
                "updated": now - 10,
                "rate_limits": {
                    "five_hour": {"used_percentage": 88.0, "resets_at": now + 3600},
                    "seven_day": {"used_percentage": 42.0, "resets_at": now + 86400},
                },
            }
        ),
        encoding="utf-8",
    )
    cq = swap.read_claude_quota(cache_path=claude_cache, now=now)
    assert cq.five_hour_pct == 88.0
    assert cq.weekly_pct == 42.0
    assert cq.is_hot(now, five_hour_threshold=85.0) is True

    session_log = tmp_path / "current.jsonl"
    session_log.write_text(
        json.dumps(
            {
                "type": "rate_limit_event",
                "rate_limit_info": {
                    "status": "rejected",
                    "rateLimitType": "five_hour",
                    "utilization": 1.0,
                    "resetsAt": now + 1800,
                },
            }
        )
        + "\n",
        encoding="utf-8",
    )
    cq2 = swap.read_claude_quota(
        cache_path=tmp_path / "missing.json",
        session_logs=(session_log,),
        now=now,
    )
    assert cq2.rate_limited is True
    assert cq2.five_hour_pct == 100.0

    codex_dir = tmp_path / "codex_sessions" / "2026" / "11" / "29"
    codex_dir.mkdir(parents=True)
    (codex_dir / "rollout.jsonl").write_text(
        json.dumps(
            {
                "payload": {
                    "rate_limits": {
                        "primary": {"used_percent": 22.0, "resets_at": now + 7200},
                        "secondary": {"used_percent": 51.0, "resets_at": now + 90000},
                        "rate_limit_reached_type": None,
                    }
                }
            }
        )
        + "\n",
        encoding="utf-8",
    )
    xq = swap.read_codex_quota(sessions_dir=tmp_path / "codex_sessions")
    assert xq.five_hour_pct == 22.0
    assert xq.weekly_pct == 51.0
    assert xq.is_hot(now) is False


def test_choose_auto_swaps_preserves_cross_provider_diversity():
    now = 1_800_000_000.0
    current = {
        "coder": swap.ModelSpec("codex", "", "high"),
        "reviewer": swap.ModelSpec("agy", "", "medium"),
    }
    quotas = {
        "codex": swap.ProviderQuota(
            "codex", five_hour_pct=90.0, five_hour_resets_at=now + 3600
        ),
        "agy": swap.ProviderQuota(
            "agy", five_hour_pct=20.0, five_hour_resets_at=now + 3600
        ),
        "claude": swap.ProviderQuota(
            "claude", five_hour_pct=30.0, five_hour_resets_at=now + 3600
        ),
    }
    actions = swap.choose_auto_swaps(current, quotas, now=now, which=_always_installed)
    assert len(actions) == 1
    assert actions[0].role == "coder"
    assert actions[0].deferred is False
    assert actions[0].target == swap.ModelSpec("claude", "claude-sonnet-5-5", "high")


def test_choose_auto_swaps_ignores_expired_windows_and_handles_all_exhausted():
    now = 1_800_000_000.0
    current = {
        "coder": swap.ModelSpec("codex", "", "high"),
        "reviewer": swap.ModelSpec("agy", "", "medium"),
    }
    # Expired 5h window resets to 0%, so no swap is needed.
    expired_quotas = {
        "codex": swap.ProviderQuota(
            "codex", five_hour_pct=99.0, five_hour_resets_at=now - 60
        ),
        "agy": swap.ProviderQuota(
            "agy", five_hour_pct=15.0, five_hour_resets_at=now + 3600
        ),
        "claude": swap.ProviderQuota(
            "claude", five_hour_pct=10.0, five_hour_resets_at=now + 3600
        ),
    }
    assert (
        swap.choose_auto_swaps(
            current, expired_quotas, now=now, which=_always_installed
        )
        == []
    )

    # All providers hot: returns deferred actions instead of thrashing.
    exhausted = {
        "codex": swap.ProviderQuota(
            "codex", five_hour_pct=95.0, five_hour_resets_at=now + 3600
        ),
        "agy": swap.ProviderQuota("agy", weekly_pct=98.0, weekly_resets_at=now + 86400),
        "claude": swap.ProviderQuota("claude", rate_limited=True),
    }
    actions = swap.choose_auto_swaps(
        current, exhausted, now=now, which=_always_installed
    )
    assert all(a.deferred and a.target is None for a in actions)
    assert {a.role for a in actions} == {"coder", "reviewer"}


def test_run_sh_reloads_loop_toml_between_sessions(tmp_path: Path):
    """Editing loop.toml via swap.py switches engine/model/effort on the next session."""
    primary = tmp_path / "proj"
    harness = primary / ".loop"
    harness.mkdir(parents=True)
    shutil.copy2(RUN_SH, harness / "run.sh")
    shutil.copy2(CONFIG_PY, harness / "config.py")
    shutil.copy2(SWAP_PATH, harness / "swap.py")
    (harness / "CODER.md").write_text("Code one bead.\n", encoding="utf-8")
    (harness / "project.md").write_text(
        f"PRIMARY={primary}\nCODER=Ralph\nREVIEWER=Alice\nSHIP_MODE=local\n",
        encoding="utf-8",
    )
    toml_path = _write_loop_toml(
        harness / "loop.toml",
        primary=primary,
        coder_tree=primary,
        reviewer_tree=primary,
        coder_engine="codex",
        coder_model="",
        coder_effort="high",
        reviewer_engine="agy",
        reviewer_model="",
        reviewer_effort="medium",
    )

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log_file = tmp_path / "invocations.log"
    count_file = tmp_path / "count.txt"
    count_file.write_text("0", encoding="utf-8")

    def make_stub(name: str, body: str) -> None:
        p = bin_dir / name
        p.write_text(f"#!/bin/bash\n{body}\n", encoding="utf-8")
        p.chmod(p.stat().st_mode | stat.S_IXUSR)

    # Fake sleep does nothing so the loop moves straight to session 2.
    make_stub("sleep", "exit 0")
    # Fake bd returns 1 ready bead for two sessions, then exits the loop via SIGTERM.
    make_stub(
        "bd",
        f"""
if [ "$1" = "list" ]; then echo "[]"; exit 0; fi
if [ "$1" = "ready" ]; then
    n=$(cat "{count_file}")
    if [ "$n" -lt 2 ]; then
        echo '[{{"id":"demo-1","issue_type":"task"}}]'
    else
        echo "[]"
    fi
    exit 0
fi
exit 0
""",
    )
    # Session 1 runs codex; during session 1, swap.py updates loop.toml to agy@medium.
    make_stub(
        "codex",
        f"""
jq -nc --args '["codex"] + $ARGS.positional' -- "$@" >> "{log_file}"
n=$(($(cat "{count_file}") + 1))
echo "$n" > "{count_file}"
"{sys.executable}" "{harness / "swap.py"}" --file "{toml_path}" set --coder agy:custom-model@medium >/dev/null
exit 0
""",
    )
    # Session 2 should automatically invoke agy with --model custom-model --effort medium,
    # then terminate the loop cleanly so the test finishes immediately.
    make_stub(
        "agy",
        f"""
jq -nc --args '["agy"] + $ARGS.positional' -- "$@" >> "{log_file}"
n=$(($(cat "{count_file}") + 1))
echo "$n" > "{count_file}"
kill -TERM $PPID 2>/dev/null || true
exit 0
""",
    )

    env = os.environ.copy()
    env["PATH"] = f"{bin_dir}:{env.get('PATH', '')}"
    env.pop("LOOP_ENGINE", None)
    env.pop("LOOP_MODEL", None)
    env.pop("LOOP_EFFORT", None)
    env["LOOP_STREAM_LOG"] = ""

    result = subprocess.run(
        ["/bin/bash", str(harness / "run.sh"), "Ralph", str(harness / "CODER.md")],
        cwd=primary,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    invocations = [
        json.loads(line) for line in log_file.read_text(encoding="utf-8").splitlines()
    ]
    assert len(invocations) == 2, f"stdout={result.stdout}\nstderr={result.stderr}"
    assert invocations[0][:5] == [
        "codex",
        "exec",
        "--json",
        "--dangerously-bypass-approvals-and-sandbox",
        "-c",
    ]
    assert "model_reasoning_effort=high" in invocations[0]
    assert invocations[1][0] == "agy"
    assert "--model" in invocations[1] and "custom-model" in invocations[1]
    assert "--effort" in invocations[1] and "medium" in invocations[1]
    assert (
        "[swap] Ralph (coder) switched to agy/custom-model (effort:medium)"
        in result.stdout
    )
