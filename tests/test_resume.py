"""loop resume: hand a parked, escalated or blocked bead back with a decision
(lpe-7zg.5), and the lpe-00t.2 prompt fixes in the bundled data."""

import json
import os
import stat
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from loop import cli, resources, resume
from tests._loop_toml import DEFAULTS, toml_text

HUMAN = DEFAULTS["project.human"]
AGENTS = {"coder": DEFAULTS["coder.name"], "reviewer": DEFAULTS["reviewer.name"]}
ALLOWED = {
    ("coder", "parked"),
    ("coder", "escalated"),
    ("coder", "blocked"),
    ("reviewer", "parked"),
    ("reviewer", "escalated"),
}
MUTATING = {"note", "update", "set-state", "close", "create", "dep"}


def fake_bd(status="in_progress", state="parked", labels=None, show=None, fail=()):
    """A run_bd that answers bd show and bd state, and records every call.

    SHOW replaces the bd show reply. FAIL names subcommands that exit 1.
    """
    calls: list[tuple[list[str], Path, dict[str, str]]] = []
    bead = {"id": "lpe-1", "status": status, "labels": labels or []}

    def run_bd(args, cwd, env):
        calls.append((args, cwd, env))
        if args[0] in fail:
            return 1, f"bd {args[0]} failed: database is locked"
        if args[0] == "show":
            return show if show is not None else (0, json.dumps([bead]))
        if args[0] == "state":
            return 0, f"{state}\n"
        return 0, ""

    run_bd.calls = calls
    return run_bd


def mutations(run_bd) -> list[list[str]]:
    return [args for args, _, _ in run_bd.calls if args[0] in MUTATING]


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / ".loop").mkdir()
    (tmp_path / ".loop" / "loop.toml").write_text(
        toml_text({"project.primary": str(tmp_path)})
    )
    return tmp_path


def run(project, *args, run_bd=None, note="Go ahead", to="coder"):
    argv = ["lpe-1", "--to", to, "--note", note, "--project", str(project), *args]
    return resume.main(argv, run_bd=run_bd)


# --- format_note ------------------------------------------------------------


def test_format_note_default_and_captain_wording():
    assert (
        resume.format_note("Rob", "  use plan B \n") == "Decision from Rob: use plan B"
    )
    assert (
        resume.format_note("Rob", "use plan B", by_captain=True)
        == "Decision from Rob (made by the Captain under Rob's delegation): use plan B"
    )


@pytest.mark.parametrize(("human", "note"), [("", "x"), (" ", "x"), ("Rob", " \n")])
def test_format_note_rejects_blank_input(human, note):
    with pytest.raises(ValueError):
        resume.format_note(human, note)


non_blank = st.text(min_size=1).filter(lambda s: s.strip())


@given(human=non_blank, note=non_blank, by_captain=st.booleans())
def test_format_note_names_the_human_and_ends_with_the_trimmed_note(
    human, note, by_captain
):
    text = resume.format_note(human, note, by_captain=by_captain)
    assert text.startswith(f"Decision from {human}")
    assert text.endswith(f": {note.strip()}")


# --- the resume path --------------------------------------------------------


@pytest.mark.parametrize(
    ("to", "state"),
    [("coder", "parked"), ("coder", "blocked"), ("reviewer", "escalated")],
)
def test_resume_writes_the_note_and_reassigns(project, capsys, to, state):
    run_bd = fake_bd(state=state)
    assert run(project, run_bd=run_bd, to=to, note="  Use plan B ") == 0
    assert mutations(run_bd) == [
        ["note", "lpe-1", f"Decision from {HUMAN}: Use plan B"],
        ["update", "lpe-1", f"--assignee={AGENTS[to]}"],
    ]
    assert not any(args[0] == "set-state" for args, _, _ in run_bd.calls)
    out = capsys.readouterr().out
    assert f"Resumed lpe-1 -> {AGENTS[to]} (state {state} unchanged)" in out


def test_every_bd_call_runs_in_the_project_as_the_human(project, monkeypatch):
    monkeypatch.setenv("BEADS_ACTOR", "Ralph")
    monkeypatch.setenv("KEEP_ME", "yes")
    run_bd = fake_bd()
    assert run(project, run_bd=run_bd) == 0
    assert run_bd.calls
    for _, cwd, env in run_bd.calls:
        assert cwd == project.resolve()
        assert env["BEADS_ACTOR"] == HUMAN
        assert env["KEEP_ME"] == "yes"


def test_by_captain_uses_the_delegation_wording(project):
    run_bd = fake_bd()
    assert run(project, "--by-captain", run_bd=run_bd) == 0
    assert mutations(run_bd)[0][2] == (
        f"Decision from {HUMAN} (made by the Captain under {HUMAN}'s delegation):"
        " Go ahead"
    )


@pytest.mark.parametrize("unset", ["(no loop state set)", "", "none"])
def test_an_unset_state_falls_back_to_the_loop_label(project, unset):
    run_bd = fake_bd(state=unset, labels=["round:1", "loop:escalated"])
    assert run(project, run_bd=run_bd, to="reviewer") == 0
    assert len(mutations(run_bd)) == 2


@pytest.mark.parametrize("unset", ["(no loop state set)", "", "none"])
def test_an_unset_state_without_a_label_is_refused(project, capsys, unset):
    run_bd = fake_bd(state=unset)
    assert run(project, run_bd=run_bd) == 1
    assert mutations(run_bd) == []
    assert "state" in capsys.readouterr().err


def test_a_closed_bead_is_refused(project, capsys):
    run_bd = fake_bd(status="closed")
    assert run(project, run_bd=run_bd) == 1
    assert mutations(run_bd) == []
    assert "closed" in capsys.readouterr().err


def test_a_state_outside_the_allowlist_is_refused_and_named(project, capsys):
    run_bd = fake_bd(state="review")
    assert run(project, run_bd=run_bd, to="reviewer") == 1
    assert mutations(run_bd) == []
    assert "review" in capsys.readouterr().err


def test_blocked_cannot_go_to_the_reviewer(project):
    run_bd = fake_bd(state="blocked")
    assert run(project, run_bd=run_bd, to="reviewer") == 1
    assert mutations(run_bd) == []


@pytest.mark.parametrize(
    "show",
    [
        (1, "no issue found"),
        (0, "not json"),
        (0, "null"),
        (0, "[]"),
        (0, '["lpe-1"]'),
        (0, json.dumps([{"id": "a"}, {"id": "b"}])),
    ],
)
def test_a_bad_show_reply_exits_1_without_mutating(project, capsys, show):
    run_bd = fake_bd(show=show)
    assert run(project, run_bd=run_bd) == 1
    assert mutations(run_bd) == []
    assert capsys.readouterr().err.strip()


def test_a_dict_show_reply_is_accepted(project):
    run_bd = fake_bd(show=(0, json.dumps({"id": "lpe-1", "status": "open"})))
    assert run(project, run_bd=run_bd) == 0


def test_a_failing_bd_state_exits_1(project, capsys):
    run_bd = fake_bd(fail=("state",))
    assert run(project, run_bd=run_bd) == 1
    assert mutations(run_bd) == []
    assert "locked" in capsys.readouterr().err


@pytest.mark.parametrize("step", ["note", "update"])
def test_a_failing_mutation_exits_1(project, capsys, step):
    run_bd = fake_bd(fail=(step,))
    assert run(project, run_bd=run_bd) == 1
    assert "failed" in capsys.readouterr().err
    if step == "note":
        assert [a[0] for a in mutations(run_bd)] == ["note"]


@pytest.mark.parametrize(("bead", "note"), [(" ", "x"), ("lpe-1", ""), ("lpe-1", " ")])
def test_blank_id_or_note_is_a_usage_error(project, capsys, bead, note):
    run_bd = fake_bd()
    argv = [bead, "--to", "coder", "--note", note, "--project", str(project)]
    assert resume.main(argv, run_bd=run_bd) == 2
    assert run_bd.calls == []
    assert "usage" in capsys.readouterr().err


def test_a_project_without_loop_toml_exits_1(tmp_path, capsys):
    run_bd = fake_bd()
    assert run(tmp_path / "missing", run_bd=run_bd) == 1
    err = capsys.readouterr().err
    assert err.startswith("ERROR:")
    assert "Traceback" not in err
    assert run_bd.calls == []


def test_an_invalid_loop_toml_exits_1(project, capsys):
    (project / ".loop" / "loop.toml").write_text(toml_text({"coder.name": None}))
    run_bd = fake_bd()
    assert run(project, run_bd=run_bd) == 1
    assert "coder.name" in capsys.readouterr().err
    assert run_bd.calls == []


def test_a_project_subdirectory_resolves_to_the_primary_checkout(project):
    import subprocess

    subprocess.run(["git", "init", "-q", str(project)], check=True)
    sub = project / "src"
    sub.mkdir()
    run_bd = fake_bd()
    assert run(sub, run_bd=run_bd) == 0
    assert run_bd.calls[0][1] == project.resolve()


def test_a_missing_bd_exits_1(project, monkeypatch, capsys):
    monkeypatch.setenv("PATH", str(project / "empty"))
    assert run(project) == 1
    assert "bd" in capsys.readouterr().err


def test_the_real_runner_passes_cwd_and_beads_actor(project, monkeypatch):
    bin_dir = project / "bin"
    bin_dir.mkdir()
    log = project / "bd.log"
    script = bin_dir / "bd"
    script.write_text(
        "#!/bin/sh\n"
        f'printf "%s|%s|%s\\n" "$(pwd -P)" "$BEADS_ACTOR" "$1" >> "{log}"\n'
        'case "$1" in\n'
        '  show) echo \'[{"id": "lpe-1", "status": "open"}]\' ;;\n'
        "  state) echo parked ;;\n"
        "esac\n"
    )
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    assert run(project) == 0
    lines = log.read_text().splitlines()
    assert [line.split("|")[2] for line in lines] == ["show", "state", "note", "update"]
    for line in lines:
        cwd, actor, _ = line.split("|")
        assert cwd == str(project.resolve())
        assert actor == HUMAN


def test_the_cli_registers_resume():
    assert "resume" in cli.COMMANDS
    assert cli.COMMANDS["resume"][0] == "loop.resume"


# --- properties -------------------------------------------------------------

KNOWN = [
    "parked",
    "escalated",
    "blocked",
    "",
    "none",
    "coding",
    "review",
    "reviewing",
    "returned",
    "rebase",
    "rebased",
    "merge",
    "done",
]


@given(
    role=st.sampled_from(["coder", "reviewer"]),
    status=st.one_of(
        st.sampled_from(["open", "in_progress", "closed", "blocked"]), st.text()
    ),
    state=st.one_of(st.sampled_from(KNOWN), st.text()),
)
def test_only_allowlisted_beads_are_mutated(tmp_path_factory, role, status, state):
    project = tmp_path_factory.mktemp("p")
    (project / ".loop").mkdir()
    (project / ".loop" / "loop.toml").write_text(toml_text({}))
    run_bd = fake_bd(status=status, state=state)
    code = run(project, run_bd=run_bd, to=role)
    # bd state prints one line: the loop reads it stripped.
    allowed = status != "closed" and (role, state.strip()) in ALLOWED
    if allowed:
        assert code == 0
        assert [a[0] for a in mutations(run_bd)] == ["note", "update"]
    else:
        assert code == 1
        assert mutations(run_bd) == []


@given(note=st.text(alphabet=" \t\n\r\x0b\x0c\u00a0\u2003", max_size=10))
def test_a_whitespace_note_is_a_usage_error(tmp_path_factory, note):
    project = tmp_path_factory.mktemp("p")
    run_bd = fake_bd()
    assert run(project, run_bd=run_bd, note=note) == 2
    assert run_bd.calls == []


# --- lpe-00t.2 prompt fixes -------------------------------------------------


def test_reviewer_prompt_has_the_merge_check_outcome_and_full_sha():
    text = resources.read_text("REVIEWER.md")
    assert "four outcomes" in text
    assert "three outcomes" not in text
    assert "**deferred to the merge check**" in text
    assert "`Merge check:`" in text
    assert "| <k> | deferred to the merge check | verified by merger |" in text
    assert (
        'bd note <id> "Review passed at $(git rev-parse HEAD), PR #<number>'
        ' awaiting merge approval"'
    ) in text
    assert "`Review passed at <full sha>, PR #<number> awaiting merge approval`" in text
    assert 'bd note <id> "Review passed, PR #<number>' not in text


def test_coder_prompt_defers_merge_check_criteria():
    text = resources.read_text("CODER.md")
    assert "`Merge check:`" in text
    assert "- [ ] <k>. <criterion, short> (deferred to the merge check)" in text


def test_interactive_template_uses_beads_actor_and_loop_resume():
    text = resources.read_text("interactive.template.md")
    assert 'BEADS_ACTOR="{{HUMAN}}" bd close <id>' in text
    assert 'BEADS_ACTOR="{{HUMAN}}" bd set-state <id> loop=done' in text
    assert 'loop resume <id> --to <coder|reviewer> --note "' in text


def test_review_bead_skill_exempts_merge_check_and_uses_loop_config():
    text = resources.read_text("review-bead/SKILL.md")
    assert "`Merge check:`" in text
    assert "`loop config get coder.name`" in text
    assert ".loop/config.py" not in text
    assert "freehand" in text


def test_cold_reader_exempts_merge_check():
    text = resources.read_text("review-bead/agents/cold-reader.md")
    assert "`Merge check:`" in text
