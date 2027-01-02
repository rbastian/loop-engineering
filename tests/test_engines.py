"""loop.engines: the engine adapter (lpe-3sz.1).

Engine resolution, the prerequisite checks, the agent command, and the
detection of the review method in a session log. The fake fw and freehand
live on a PATH that the tests pass in env, never on the real PATH.
"""

import json
from pathlib import Path
from unittest import mock

import pytest
from hypothesis import given
from hypothesis import strategies as st

from loop import config, engines

ROOT = Path(__file__).resolve().parents[1]
ENGINES = engines.ENGINES
EFFORTS = engines.EFFORTS
TEXT = st.text(st.characters(exclude_categories=["Cs"]), max_size=20)
UNKNOWN_ENGINE = TEXT.filter(lambda s: s not in ENGINES)
STREAM_FLAGS = {
    "claude": ["--verbose", "--output-format", "stream-json"],
    "fw": ["--verbose", "--output-format", "stream-json"],
    "agy": ["--output-format", "stream-json"],
    "codex": ["--json"],
    "freehand": ["--json"],
}
GEMINI_ARGS = [
    "--provider",
    "openai-chat",
    "--api-base",
    "https://generativelanguage.googleapis.com/v1beta/openai",
    "--api-key-env",
    "GEMINI_API_KEY",
]


def write_exe(path: Path, body: str) -> None:
    path.write_text("#!/bin/bash\n" + body)
    path.chmod(0o755)


def fake_path(tmp_path: Path, **tools: str) -> dict[str, str]:
    """An env whose PATH holds only the named fake tools and /bin."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    for name, body in tools.items():
        write_exe(bin_dir / name, body)
    return {"PATH": f"{bin_dir}:/usr/bin:/bin"}


# --- constants ----------------------------------------------------------------


def test_the_constants():
    assert ENGINES == config.ALLOWED["coder.engine"]
    assert set(ENGINES) == {"claude", "codex", "fw", "agy", "freehand"}
    assert EFFORTS == ("", "low", "medium", "high")
    assert engines.CLAUDE_MODELS == {
        "coder": "claude-opus-5-5",
        "reviewer": "claude-sonnet-5-5",
    }
    assert engines.MODEL_EXAMPLES == {
        "fw": "deepseek-flash-latest[1m]",
        "freehand": "claude-opus-5-5",
    }
    assert engines.CLAUDE_DISALLOWED_TOOLS == ["ScheduleWakeup", "CronCreate"]


def test_run_layout_and_init_use_the_adapter():
    from loop import init, layout, run

    assert run.ENGINES is engines.ENGINES
    assert run.CLAUDE_MODELS is engines.CLAUDE_MODELS
    assert run.MODEL_EXAMPLES is engines.MODEL_EXAMPLES
    assert run.CLAUDE_DISALLOWED_TOOLS is engines.CLAUDE_DISALLOWED_TOOLS
    assert run.ResolveError is engines.ResolveError
    assert run.PrereqError is engines.PrereqError
    assert run.resolve_engine_model is engines.resolve_engine_model
    assert run.freehand_provider_args is engines.freehand_provider_args
    assert layout.ENGINES is engines.ENGINES
    assert layout.CLAUDE_MODELS is engines.CLAUDE_MODELS
    assert layout.MODEL_EXAMPLES is engines.MODEL_EXAMPLES
    assert init.ENGINES is engines.ENGINES


def test_prereq_error_keeps_its_lines():
    error = engines.PrereqError(["a", "b"])
    assert error.lines == ["a", "b"]
    assert str(error) == "a\nb"


# --- validate_effort ----------------------------------------------------------


@pytest.mark.parametrize("effort", EFFORTS)
def test_a_valid_effort_is_returned(effort):
    assert engines.validate_effort(effort) == effort


@given(TEXT.filter(lambda s: s not in EFFORTS))
def test_any_other_effort_is_a_resolve_error(effort):
    with pytest.raises(engines.ResolveError) as info:
        engines.validate_effort(effort)
    assert str(info.value) == (
        f"ERROR: LOOP_EFFORT must be low, medium or high (got: {effort})"
    )


# --- resolve_engine_model -----------------------------------------------------


@given(
    role=st.sampled_from(["coder", "reviewer"]),
    role_engine=st.sampled_from(ENGINES),
    role_model=TEXT,
    env_engine=st.sampled_from(("", *ENGINES)),
    env_model=TEXT,
)
def test_resolve_engine_model(role, role_engine, role_model, env_engine, env_model):
    engine = env_engine or role_engine
    expected = env_model or (role_model if engine == role_engine else "")
    if not expected and engine in engines.MODEL_EXAMPLES:
        with pytest.raises(engines.ResolveError, match=f"{engine} needs LOOP_MODEL"):
            engines.resolve_engine_model(
                role, role_engine, role_model, env_engine, env_model
            )
        return
    if not expected and engine == "claude":
        expected = engines.CLAUDE_MODELS[role]
    assert engines.resolve_engine_model(
        role, role_engine, role_model, env_engine, env_model
    ) == (engine, expected)


def test_fw_without_a_model_names_an_example():
    with pytest.raises(engines.ResolveError) as info:
        engines.resolve_engine_model("coder", "fw", "", "", "")
    assert str(info.value) == (
        "ERROR: LOOP_ENGINE=fw needs LOOP_MODEL, for example deepseek-flash-latest[1m]"
    )


UNKNOWN_MESSAGE = (
    "ERROR: LOOP_ENGINE must be claude, codex, fw, agy or freehand (got: {})"
)


# Property 1: an unknown engine is refused by every function that takes one.
@given(engine=UNKNOWN_ENGINE.filter(bool), effort=st.sampled_from(EFFORTS))
def test_an_unknown_engine_is_refused_everywhere(engine, effort):
    message = UNKNOWN_MESSAGE.format(engine)
    with pytest.raises(engines.ResolveError) as info:
        engines.resolve_engine_model("coder", "claude", "", engine, "")
    assert str(info.value) == message
    with pytest.raises(engines.ResolveError) as info:
        engines.check_prerequisites(engine, "m", env={})
    assert str(info.value) == message
    with pytest.raises(engines.ResolveError) as info:
        engines.build_command(engine, "m", effort, "prompt")
    assert str(info.value) == message


@given(engine=UNKNOWN_ENGINE)
def test_an_unknown_engine_never_opens_the_log(engine):
    with mock.patch("builtins.open", side_effect=AssertionError("opened")):
        found, reason = engines.has_review_method(engine, "/no/such/session.jsonl")
    assert (found, reason) == (False, f"unknown engine: {engine}")


# --- freehand_provider_args ---------------------------------------------------


@pytest.mark.parametrize(
    "model, args, key_env",
    [
        ("claude-opus-5-5", ["--provider", "anthropic"], ""),
        ("gpt-5.5", ["--provider", "openai-responses"], ""),
        ("gemini-4-hydrogen", GEMINI_ARGS, "GEMINI_API_KEY"),
    ],
)
def test_freehand_provider_args(model, args, key_env):
    assert engines.freehand_provider_args(model) == (args, key_env)


# Property 3: the prefix decides the provider, and only gemini needs a key.
@given(
    prefix=st.sampled_from(["claude-", "gpt-", "gemini-", ""]),
    rest=TEXT,
)
def test_freehand_succeeds_iff_the_prefix_is_known(prefix, rest):
    model = prefix + rest
    known = model.startswith(("claude-", "gpt-", "gemini-"))
    if not known:
        with pytest.raises(engines.ResolveError) as info:
            engines.freehand_provider_args(model)
        assert str(info.value) == (
            f"ERROR: LOOP_ENGINE=freehand cannot choose a provider for model {model};"
            " use a claude-*, gpt-* or gemini-* model"
        )
        return
    args, key_env = engines.freehand_provider_args(model)
    assert args[0] == "--provider"
    assert key_env == ("GEMINI_API_KEY" if model.startswith("gemini-") else "")


# --- check_prerequisites ------------------------------------------------------


@pytest.mark.parametrize("engine", ["claude", "codex", "agy"])
def test_claude_codex_and_agy_need_nothing(engine):
    assert engines.check_prerequisites(engine, "", env={}) == []


def test_fw_not_on_path(tmp_path):
    env = fake_path(tmp_path)
    with pytest.raises(engines.PrereqError) as info:
        engines.check_prerequisites("fw", "m", env=env)
    assert info.value.lines == [
        "ERROR: LOOP_ENGINE=fw needs fw on PATH (usually ~/.local/bin/fw)"
    ]


def test_an_empty_env_never_falls_back_to_the_real_path(tmp_path, monkeypatch):
    env = fake_path(tmp_path, fw="exit 0\n")
    monkeypatch.setenv("PATH", env["PATH"])
    with pytest.raises(engines.PrereqError, match="needs fw on PATH"):
        engines.check_prerequisites("fw", "m", env={})


def test_fw_check_passes(tmp_path):
    env = fake_path(tmp_path, fw='echo "$*" >"$WORK/fw.args"\necho out\n')
    env["WORK"] = str(tmp_path)
    assert engines.check_prerequisites("fw", "deep[1m]", env=env) == []
    assert (tmp_path / "fw.args").read_text() == "--model deep[1m] --check\n"


def test_fw_check_fails_with_its_stderr(tmp_path):
    env = fake_path(tmp_path, fw='echo "no key" >&2\nexit 1\n')
    with pytest.raises(engines.PrereqError) as info:
        engines.check_prerequisites("fw", "m", env=env)
    assert info.value.lines == ["ERROR: fw --model m --check failed:", "no key"]


def test_fw_that_cannot_run_is_a_prereq_error(tmp_path):
    env = fake_path(tmp_path)
    (tmp_path / "bin/fw").write_text("#!/nonexistent/interpreter\n")
    (tmp_path / "bin/fw").chmod(0o755)
    with pytest.raises(engines.PrereqError) as info:
        engines.check_prerequisites("fw", "m", env=env)
    assert info.value.lines[0] == "ERROR: fw --model m --check failed:"


def test_freehand_not_on_path(tmp_path):
    with pytest.raises(engines.PrereqError) as info:
        engines.check_prerequisites("freehand", "gpt-5.5", env=fake_path(tmp_path))
    assert info.value.lines == [
        (
            "ERROR: LOOP_ENGINE=freehand needs freehand on PATH"
            " (install it with: uv tool install freehand-ai)"
        )
    ]


def test_freehand_with_an_unknown_prefix_is_a_resolve_error(tmp_path):
    env = fake_path(tmp_path, freehand="exit 0\n")
    with pytest.raises(engines.ResolveError, match="cannot choose a provider"):
        engines.check_prerequisites("freehand", "llama-9", env=env)


def test_freehand_with_gemini_needs_the_key(tmp_path):
    env = fake_path(tmp_path, freehand="exit 0\n")
    with pytest.raises(engines.PrereqError) as info:
        engines.check_prerequisites("freehand", "gemini-4-hydrogen", env=env)
    assert info.value.lines == [
        (
            "ERROR: LOOP_ENGINE=freehand with model gemini-4-hydrogen needs"
            " GEMINI_API_KEY in the environment"
        )
    ]
    env["GEMINI_API_KEY"] = "k"
    assert engines.check_prerequisites("freehand", "gemini-4-hydrogen", env=env) == (
        GEMINI_ARGS
    )


def test_freehand_returns_its_provider_args(tmp_path):
    env = fake_path(tmp_path, freehand="exit 0\n")
    assert engines.check_prerequisites("freehand", "claude-x", env=env) == [
        "--provider",
        "anthropic",
    ]


# --- build_command ------------------------------------------------------------


def test_claude_command():
    assert engines.build_command("claude", "claude-opus-5-5", "high", "P") == [
        "claude",
        "-p",
        "P",
        "--model",
        "claude-opus-5-5",
        "--effort",
        "high",
        "--dangerously-skip-permissions",
        "--disallowedTools",
        "ScheduleWakeup",
        "CronCreate",
        "--verbose",
        "--output-format",
        "stream-json",
    ]


def test_fw_command():
    assert engines.build_command("fw", "m", "low", "P") == [
        "fw",
        "--model",
        "m",
        "--",
        "-p",
        "P",
        "--effort",
        "low",
        "--dangerously-skip-permissions",
        "--disallowedTools",
        "ScheduleWakeup",
        "CronCreate",
        "--verbose",
        "--output-format",
        "stream-json",
    ]


def test_codex_command():
    assert engines.build_command("codex", "gpt-5.5", "low", "P") == [
        "codex",
        "exec",
        "--json",
        "--dangerously-bypass-approvals-and-sandbox",
        "-m",
        "gpt-5.5",
        "-c",
        "model_reasoning_effort=low",
        "P",
    ]
    assert engines.build_command("codex", "", "", "P") == [
        "codex",
        "exec",
        "--json",
        "--dangerously-bypass-approvals-and-sandbox",
        "P",
    ]


def test_agy_command():
    assert engines.build_command("agy", "gemini-4-neon", "medium", "P") == [
        "agy",
        "-p",
        "P",
        "--dangerously-skip-permissions",
        "--model",
        "gemini-4-neon",
        "--effort",
        "medium",
        "--output-format",
        "stream-json",
    ]
    assert engines.build_command("agy", "", "", "P") == [
        "agy",
        "-p",
        "P",
        "--dangerously-skip-permissions",
        "--output-format",
        "stream-json",
    ]


def test_freehand_command():
    assert engines.build_command("freehand", "gpt-6.2-sol", "high", "P") == [
        "freehand",
        "-p",
        "P",
        "--model",
        "gpt-6.2-sol",
        "--provider",
        "openai-responses",
        "--effort",
        "high",
        "--json",
    ]
    assert engines.build_command(
        "freehand", "gpt-6.2-sol", "", "P", freehand_args=["--x"]
    ) == ["freehand", "-p", "P", "--model", "gpt-6.2-sol", "--x", "--json"]


def test_build_command_refuses_an_invalid_effort():
    with pytest.raises(engines.ResolveError, match="LOOP_EFFORT must be"):
        engines.build_command("claude", "m", "max", "P")


MODEL = st.sampled_from(["", "claude-opus-5-5", "gpt-5.5", "gemini-4-x"])


# Property 2: keep_awake only prepends caffeinate, and every command streams
# JSONL.
@given(
    engine=st.sampled_from(ENGINES),
    model=MODEL,
    effort=st.sampled_from(EFFORTS),
    prompt=TEXT,
)
def test_keep_awake_prepends_caffeinate_and_jsonl_is_always_on(
    engine, model, effort, prompt
):
    if engine == "freehand" and not model:
        model = "claude-opus-5-5"
    plain = engines.build_command(engine, model, effort, prompt)
    awake = engines.build_command(engine, model, effort, prompt, keep_awake=True)
    assert awake == ["caffeinate", "-i", *plain]
    flags = STREAM_FLAGS[engine]
    windows = [plain[i : i + len(flags)] for i in range(len(plain))]
    assert flags in windows
    assert plain[0] == engine


# --- has_review_method --------------------------------------------------------


def write_log(tmp_path: Path, *events) -> Path:
    path = tmp_path / "session.jsonl"
    lines = [e if isinstance(e, str) else json.dumps(e) for e in events]
    path.write_text("\n".join(lines) + "\n")
    return path


def skill_call(skill) -> dict:
    return {
        "type": "assistant",
        "message": {
            "content": [
                {"type": "tool_use", "name": "Skill", "input": {"skill": skill}}
            ]
        },
    }


def codex_cmd(command, kind="item.completed") -> dict:
    return {"type": kind, "item": {"type": "command_execution", "command": command}}


def agy_step(tool_name, **params) -> dict:
    return {
        "event": "step_update",
        "step_update": {
            "step_type": "tool",
            "tool_name": tool_name,
            "tool_info": {"name": tool_name, "parameters": params},
        },
    }


def fh_tool(name, **args) -> dict:
    return {"type": "tool_start", "name": name, "args": args}


@pytest.mark.parametrize("engine", ["claude", "fw"])
@pytest.mark.parametrize(
    "skill", ["code-review", "/code-review", "Code-Review", "plugin:code-review"]
)
def test_claude_and_fw_find_the_code_review_skill(tmp_path, engine, skill):
    log = write_log(tmp_path, {"type": "system"}, skill_call(skill))
    assert engines.has_review_method(engine, log) == (True, "code-review")


@pytest.mark.parametrize("engine", ["claude", "fw"])
@pytest.mark.parametrize(
    "event",
    [
        skill_call("simplify"),
        skill_call("code-reviewer"),
        skill_call(["code-review"]),
        {"type": "user", "message": skill_call("code-review")["message"]},
        {
            "type": "assistant",
            "message": {
                "content": [
                    {
                        "type": "tool_use",
                        "name": "Bash",
                        "input": {"skill": "code-review"},
                    }
                ]
            },
        },
        {"type": "assistant", "message": {"content": "code-review"}},
    ],
)
def test_claude_and_fw_reject_anything_else(tmp_path, engine, event):
    log = write_log(tmp_path, event)
    assert engines.has_review_method(engine, log) == (
        False,
        "no code-review Skill call found in session log",
    )


@pytest.mark.parametrize("kind", ["item.started", "item.completed"])
@pytest.mark.parametrize(
    "command", ["codex exec review", "bash -lc 'codex  exec review --base main'"]
)
def test_codex_finds_codex_exec_review(tmp_path, kind, command):
    log = write_log(tmp_path, codex_cmd(command, kind))
    assert engines.has_review_method("codex", log) == (True, "codex-review")


@pytest.mark.parametrize(
    "event",
    [
        codex_cmd("codex exec reviewer"),
        codex_cmd("codex exec 'review'"),
        codex_cmd("codex exec review", kind="item.updated"),
        {
            "type": "item.completed",
            "item": {"type": "agent_message", "command": "codex exec review"},
        },
        {"type": "item.completed", "item": {"type": "command_execution", "command": 3}},
    ],
)
def test_codex_rejects_anything_else(tmp_path, event):
    log = write_log(tmp_path, event)
    assert engines.has_review_method("codex", log) == (
        False,
        "no codex exec review command found in session log",
    )


SKILL_MD = "/home/x/.agy/plugins/p/skills/code-review/SKILL.md"


@pytest.mark.parametrize(
    "events, reason",
    [
        ([agy_step("invoke_subagent")], "agy-review (subagent)"),
        ([agy_step("read_file", Path=SKILL_MD)], "agy-review (skill)"),
        ([agy_step("view_file", AbsolutePath=SKILL_MD)], "agy-review (skill)"),
        ([agy_step("view_file", path=SKILL_MD.lower())], "agy-review (skill)"),
        (
            [
                agy_step("run_command", CommandLine="git diff origin/main...HEAD"),
                agy_step("view_file", AbsolutePath="/w/src/a.py"),
            ],
            "agy-review (diff+files)",
        ),
        (
            [
                agy_step("view_file", AbsolutePath="/w/src/a.py"),
                agy_step("run_command", CommandLine="git diff"),
            ],
            "agy-review (diff+files)",
        ),
    ],
)
def test_agy_finds_a_review_method(tmp_path, events, reason):
    log = write_log(tmp_path, *events)
    assert engines.has_review_method("agy", log) == (True, reason)


@pytest.mark.parametrize(
    "events",
    [
        [agy_step("run_command", CommandLine="git diff")],
        [agy_step("view_file", AbsolutePath="/w/a.py")],
        [agy_step("view_file", AbsolutePath="/w/code-review/README.md")],
        [agy_step("view_file", AbsolutePath="/w/simplify/SKILL.md")],
        [
            agy_step("run_command", CommandLine="git difftool"),
            agy_step("view_file", AbsolutePath="/w/a.py"),
        ],
        [
            {
                "event": "step_update",
                "step_update": {"step_type": "text", "tool_name": "invoke_subagent"},
            },
        ],
        [{"event": "other", "step_update": agy_step("invoke_subagent")["step_update"]}],
    ],
)
def test_agy_rejects_anything_else(tmp_path, events):
    log = write_log(tmp_path, *events)
    assert engines.has_review_method("agy", log) == (
        False,
        "no agy review method found in session log",
    )


def test_agy_precedence_is_over_the_whole_file(tmp_path):
    diff = agy_step("run_command", CommandLine="git diff")
    view = agy_step("view_file", AbsolutePath="/w/a.py")
    skill = agy_step("read_file", Path=SKILL_MD)
    sub = agy_step("invoke_subagent")
    log = write_log(tmp_path, diff, view, skill, sub)
    assert engines.has_review_method("agy", log) == (True, "agy-review (subagent)")
    log = write_log(tmp_path, diff, view, skill)
    assert engines.has_review_method("agy", log) == (True, "agy-review (skill)")


@pytest.mark.parametrize(
    "events",
    [
        [
            fh_tool("bash", command="git diff origin/main...HEAD"),
            fh_tool("read", path="a.py"),
        ],
        [fh_tool("read", path="a.py"), fh_tool("bash", command="git diff")],
        [
            fh_tool("bash", command="git diff"),
            fh_tool("bash", command="sed -n 1,9p a.py"),
        ],
    ],
)
def test_freehand_finds_a_diff_and_another_inspection(tmp_path, events):
    log = write_log(tmp_path, *events)
    assert engines.has_review_method("freehand", log) == (True, "freehand-review")


@pytest.mark.parametrize(
    "events",
    [
        [fh_tool("bash", command="git diff")],
        [fh_tool("read", path="a.py")],
        # One compound command counts once, as the diff.
        [fh_tool("bash", command="git diff && cat a.py")],
        # A tool with no name inspects nothing.
        [fh_tool("bash", command="git diff"), {"type": "tool_start", "args": {}}],
        [fh_tool("bash", command="git diff"), fh_tool("", path="a.py")],
        # A bash with no command string inspects nothing.
        [fh_tool("bash", command="git diff"), fh_tool("bash")],
        [fh_tool("bash", command="git diff"), {"type": "tool_end", "name": "read"}],
    ],
)
def test_freehand_rejects_anything_else(tmp_path, events):
    log = write_log(tmp_path, *events)
    assert engines.has_review_method("freehand", log) == (
        False,
        "no freehand review method found in session log",
    )


@pytest.mark.parametrize("engine", ENGINES)
def test_a_missing_log_or_a_nul_byte_is_no_review(tmp_path, engine):
    missing = tmp_path / "missing.jsonl"
    assert engines.has_review_method(engine, missing) == (
        False,
        f"cannot read session log: {missing}",
    )
    nul = f"{tmp_path}/bad\0path"
    assert engines.has_review_method(engine, nul) == (
        False,
        f"cannot read session log: {nul}",
    )


POSITIVE = {
    "claude": [skill_call("code-review")],
    "fw": [skill_call("/code-review")],
    "codex": [codex_cmd("codex exec review")],
    "agy": [agy_step("invoke_subagent")],
    "freehand": [fh_tool("bash", command="git diff"), fh_tool("read", path="a.py")],
}

JSON_VALUES = st.recursive(
    st.none() | st.booleans() | st.integers() | st.floats(allow_nan=False) | TEXT,
    lambda inner: (
        st.lists(inner, max_size=4)
        | st.dictionaries(
            st.sampled_from(
                [
                    "type",
                    "message",
                    "content",
                    "name",
                    "input",
                    "skill",
                    "item",
                    "command",
                    "event",
                    "step_update",
                    "step_type",
                    "tool_name",
                    "tool_info",
                    "parameters",
                    "args",
                ]
            )
            | TEXT,
            inner,
            max_size=5,
        )
    ),
    max_leaves=12,
)
NOISE = st.lists(
    st.one_of(
        st.text(max_size=40).map(lambda s: s.replace("\n", " ")),
        JSON_VALUES.map(json.dumps),
    ),
    max_size=6,
)


# Property 4: arbitrary lines never raise, and noise never hides a real
# review method.
@given(engine=st.sampled_from(ENGINES), before=NOISE, after=NOISE)
def test_noise_never_raises_and_never_hides_the_review(
    tmp_path_factory, engine, before, after
):
    tmp = tmp_path_factory.mktemp("noise")
    log = write_log(tmp, *before, *after) if before or after else write_log(tmp, "")
    found, reason = engines.has_review_method(engine, log)
    assert isinstance(found, bool) and isinstance(reason, str)
    log = write_log(tmp, *before, *POSITIVE[engine], *after)
    assert engines.has_review_method(engine, log)[0] is True


@given(engine=st.sampled_from(ENGINES), data=st.binary(max_size=200))
def test_arbitrary_bytes_never_raise(tmp_path_factory, engine, data):
    log = tmp_path_factory.mktemp("bytes") / "s.jsonl"
    log.write_bytes(data)
    found, reason = engines.has_review_method(engine, log)
    assert isinstance(found, bool) and isinstance(reason, str)


# --- LOOP_STREAM_LOG is retired ---------------------------------------------


def test_loop_stream_log_is_gone():
    paths = [
        *(p for p in (ROOT / "src/loop").rglob("*") if "__pycache__" not in p.parts),
        *(ROOT / "skills").rglob("*"),
        ROOT / "docs/loop.md",
        ROOT / "tests/test_run.py",
        ROOT / "tests/test_layout.py",
    ]
    offenders = []
    for path in paths:
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        if "LOOP_STREAM_LOG" in text:
            offenders.append(str(path.relative_to(ROOT)))
    assert offenders == []
