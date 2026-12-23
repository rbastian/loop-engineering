"""Six prompt defects that wasted review rounds or stalled beads (lpe-1j7).

1. A reviewer crash after the round started burned the one bounce.
2. The reviewer expected Acceptance notes the coder was never told to write.
3. "New behaviour with no test" was blocking for files that no test covers.
4. A rebase with conflicts had no path.
5. A bead whose branch was already merged was closed without its final state.
6. The coder had no place to explain a deliberate choice before the review.
"""

import re

from test_review_method import LOOP_README, REVIEWER, TEMPLATE, fenced, section, step
from test_routing_state import CODER, DOCS

README = DOCS["README.md"]
PHASE0_CODER = section(CODER, "Phase 0 — Resume check (ALWAYS FIRST)")
PHASE0_REVIEWER = section(REVIEWER, "Phase 0 — Resume check (ALWAYS FIRST)")
CODER_STEP_14 = CODER.split("14. **Hand the bead to the reviewer.**")[1].split(
    "\n15. "
)[0]
DOD = section(CODER, "Definition of Done")
BLOCKING = REVIEWER.split("**Blocking**")[1].split("**Everything else")[0]
SOUND_DEPARTURE = "Sound departure in `local` mode → escalate to the human"

NO_TEST_RULE = (
    "A test is required where the project has a test harness for the changed "
    "file. Where the Project section says that no test covers a file, the coder "
    "records a manual check in an `Acceptance <k>:` note, and the reviewer "
    "applies the Project section's review checks for that file and does not "
    'raise "new behaviour with no test".'
)


def bullet(text: str, value: str) -> str:
    """The Phase 0 routing bullet for VALUE, with its indented lines."""
    found = re.search(
        rf"^  - \*\*`{value}`\*\*.*?(?=^  - \*\*|^  The git checks|^If more|\Z)",
        text,
        re.DOTALL | re.MULTILINE,
    )
    assert found, value
    return found[0]


def table_row(text: str, value: str) -> str:
    (row,) = [
        line
        for line in text.splitlines()
        if line.startswith((f"| `{value}` |", f"| `loop={value}` |"))
    ]
    return row


# Defect 1: loop=reviewing.
def test_the_round_start_sets_reviewing_after_the_round():
    commands = fenced(step(1))
    round_at = commands.index("bd set-state <id> round=<n>")
    reviewing_at = commands.index(
        'bd set-state <id> loop=reviewing --reason "Review round <n> started"'
    )
    assert round_at < reviewing_at


def test_phase_0_runs_a_reviewing_bead_in_the_same_round():
    text = bullet(PHASE0_REVIEWER, "reviewing")
    assert "`Review round <n> restarted:` note as for `parked`" in text
    assert "Do not run `bd set-state <id> round`" in text
    assert "Phase 1 steps 2 to 6" in text


def test_every_state_table_lists_reviewing():
    assert "| `loop=reviewing` |" in REVIEWER
    assert "`$REVIEWER` | `in_progress` |" in table_row(REVIEWER, "loop=reviewing")
    assert "`reviewing`" in CODER.split("The reviewer sets the other values")[1]
    assert "| reviewer | `in_progress` |" in table_row(LOOP_README, "reviewing")


# Defect 2: the coder writes Acceptance notes.
def test_the_coder_reads_the_acceptance_criteria():
    context = section(CODER, "Context")
    assert "description, design and acceptance criteria" in context
    assert "acceptance criteria" in CODER.split("\n2. Run `bd show <id>`")[1][:200]


def test_the_coder_writes_an_acceptance_note_the_reviewer_cannot_repeat():
    note = 'bd note <id> "Acceptance <k>: <what was run and the result>"'
    assert note in CODER
    assert "Acceptance <k>:" in DOD
    assert "acceptance criteria" in DOD


# Defect 3: the Project section decides where a test is required.
def test_the_no_test_rule_is_in_both_prompts_in_the_same_words():
    assert NO_TEST_RULE in DOD
    assert NO_TEST_RULE in REVIEWER
    assert "(when applicable)" not in DOD


def test_the_no_test_rule_sits_by_the_blocking_list():
    after = REVIEWER.split("**Blocking**")[1].split("### Phase 2")[0]
    assert NO_TEST_RULE in after


def test_the_template_asks_for_the_files_that_no_test_covers():
    assert "files that no test covers" in TEMPLATE


# Defect 4: rebase conflicts.
def test_the_coder_resolves_rebase_conflicts_or_parks():
    text = bullet(PHASE0_CODER, "rebase")
    assert 'bd note <id> "Rebase conflicts resolved: <files>"' in text
    assert "git rebase --abort" in text
    assert "bd set-state <id> loop=parked" in text
    assert "design decision" in text
    assert "loop=rebased" in text


def test_step_14_hands_resolved_conflicts_back_as_rebased():
    assert "Conflicts that you resolved in the rebase" in CODER_STEP_14


def test_the_reviewer_reads_only_what_the_rebase_changed():
    text = bullet(PHASE0_REVIEWER, "rebased")
    assert "read only the parts that differ" in text
    assert "fail path" in text
    assert "current round" in text


def test_the_parked_rows_name_a_rebase_conflict():
    for row in (table_row(CODER, "loop=parked"), table_row(LOOP_README, "parked")):
        assert "rebase conflict" in row.lower(), row


# Defect 5: an already merged branch.
def test_an_already_merged_branch_finishes_the_bookkeeping():
    text = PHASE0_CODER.split("**Branch already merged**")[1].split(
        "**Branch exists, unmerged**"
    )[0]
    pr = [
        'bd note <id> "Closed: PR #<number> already merged"',
        "bd close <id>",
        'bd set-state <id> loop=done --reason "PR already merged"',
    ]
    local = [
        'bd note <id> "Closed: <branch> already merged to main"',
        "bd close <id>",
        'bd set-state <id> loop=accept --reason "Already merged"',
        'bd update <id> --assignee="$HUMAN"',
    ]
    pr_text, local_text = text.split("- `local` mode:")
    for block, commands in ((pr_text, pr), (local_text, local)):
        positions = [block.find(line) for line in commands]
        assert -1 not in positions and positions == sorted(positions), commands
        assert "git branch -D <branch>" in block


def test_the_recovery_exception_is_named_for_done_and_accept():
    for value in ("done", "accept"):
        assert "recovery" in table_row(CODER, f"loop={value}").lower(), value
        assert "recovery" in table_row(LOOP_README, value).lower(), value
    reviewer_prose = REVIEWER.split("The coder sets `coding`")[1].split("\n\n")[0]
    assert "recovery" in reviewer_prose
    assert "`done`" in reviewer_prose and "`accept`" in reviewer_prose


# Defect 6: the Note for the reviewer.
def test_step_14_gives_the_optional_note_for_the_reviewer():
    note = 'bd note <id> "Note for $REVIEWER: <what and why>"'
    assert note in CODER_STEP_14
    assert CODER_STEP_14.index(note) < CODER_STEP_14.index("Handed to $REVIEWER")
    assert "not a summary of the change" in CODER_STEP_14


def test_the_reviewer_reads_the_note_and_judges_it():
    text = step(2)
    assert "`Note for $REVIEWER:`" in text
    assert "on its merits" in text
    assert "never replaces" in text


def test_the_blocking_rules_give_the_three_departure_cases():
    rules = REVIEWER.split("**Blocking**")[1].split("### Phase 2")[0]
    departures = rules.split("**Departures from the design.**")[1]
    assert "no `Note for $REVIEWER:`" in departures
    assert "unsound" in departures
    assert "`pr` mode" in departures and "`local` mode" in departures
    assert "### Departures from the design" in departures
    assert SOUND_DEPARTURE in departures


def test_the_pr_pass_comment_names_a_departure_before_checked():
    commands = fenced(
        section(REVIEWER, "Pass in `pr` mode → ready for the human to merge")
    )
    body = commands[commands.index("gh pr comment") :]
    summary = body.index("<method>: <k> findings (<b> blocking)")
    departures = body.index("### Departures from the design")
    checked = body.index("### Checked")
    assert summary < departures < checked
    pass_text = section(REVIEWER, "Pass in `pr` mode → ready for the human to merge")
    assert "Review summary: Departure from the design:" in pass_text


def test_a_sound_departure_in_local_mode_escalates_without_a_bounce():
    text = section(REVIEWER, SOUND_DEPARTURE)
    commands = fenced(text)
    expected = [
        'bd note <id> "Acceptance evidence:',
        (
            'bd note <id> "Escalated to $HUMAN after review round <n>: decision '
            'needed on departure from the design: <summary>"'
        ),
        "bd set-state <id> loop=escalated",
        'bd update <id> --assignee="$HUMAN"',
    ]
    positions = [commands.find(line) for line in expected]
    assert -1 not in positions and positions == sorted(positions)
    assert "Review round <n> failed:" not in commands
    assert "bd set-state <id> round" not in commands
    assert "metrics.py" in text


def test_the_local_pass_does_not_merge_a_sound_departure():
    assert SOUND_DEPARTURE in section(REVIEWER, "Pass in `local` mode → merge")


def test_the_escalated_rows_and_self_check_name_the_departure():
    for row in (
        table_row(REVIEWER, "loop=escalated"),
        table_row(LOOP_README, "escalated"),
    ):
        assert "departure" in row, row
    self_check = section(REVIEWER, "Self-check: Am I done?")
    (escalated,) = [
        line for line in self_check.splitlines() if "**Escalated:**" in line
    ]
    assert "departure" in escalated
    assert "Review round <n> failed:" in escalated


# Criterion 8: the READMEs agree with the prompts.
def test_the_readmes_describe_the_new_rules():
    for marker in (
        "reviewing",
        "Note for <reviewer>:",
        "Rebase conflicts resolved:",
        "Acceptance <k>:",
        "files that no test covers",
    ):
        assert marker in LOOP_README, marker
    assert "Note for <reviewer>:" in README
    assert "departure" in README
