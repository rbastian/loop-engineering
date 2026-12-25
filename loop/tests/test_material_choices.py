"""Agents settle routine choices and record them; only material choices go to the human (lpe-cub).

A choice is material or routine. The human settles material choices. The agent
that does the work settles routine choices, and the coder records each one that
a reader of the diff could question in a `Decision:` note. A material choice
that the bead leaves open parks the bead with a `Spec change proposed:` note.
"""

import re
from pathlib import Path

import pytest
from test_pr_markdown import in_order
from test_review_method import fenced, section

LOOP = Path(__file__).parents[1]
ROOT = LOOP.parent
CODER = (LOOP / "CODER.md").read_text()
REVIEWER = (LOOP / "REVIEWER.md").read_text()
TEMPLATE = (LOOP / "interactive.template.md").read_text()
SKILL = (ROOT / "skills/review-bead/SKILL.md").read_text()
COLD_READER = (ROOT / "skills/review-bead/agents/cold-reader.md").read_text()
LOOP_README = (LOOP / "README.md").read_text()
README = (ROOT / "README.md").read_text()

RULE = (
    "**Material and routine choices.** A choice is material when it makes one "
    "of these changes and the bead does not ask for that change: it changes "
    "behavior that a user sees; it changes a public interface, a command line, "
    "or a data or file format that is stored or that another program reads; it "
    "adds a dependency; it changes the states or the note markers of the loop; "
    "or it affects security, spending or access. Every other choice is routine, "
    "also a detail of a change that the bead asks for, such as the text of a "
    "message, an exit code or the name of a flag. The human settles material "
    "choices. The agent that does the work settles routine choices: it takes "
    "the simplest option that fits the bead."
)

DECISION_NOTE = 'bd note <id> "Decision: <choice> because <reason>"'
PROPOSAL_NOTE = 'bd note <id> "Spec change proposed: <change> because <evidence>"'
PROPOSAL_STATE = 'bd set-state <id> loop=parked --reason "Spec change proposed"'

WRONG = section(CODER, "When Things Go Wrong")
BLOCKING_RULES = REVIEWER.split("**Blocking**")[1].split("### Phase 2")[0]


def bullet(text: str, value: str) -> str:
    """The CODER.md Phase 0 routing bullet for VALUE, with its indented lines."""
    found = re.search(
        rf"^  - \*\*`{value}`\*\*.*?(?=^  - \*\*|^  The git checks)",
        text,
        re.DOTALL | re.MULTILINE,
    )
    assert found, value
    return found[0]


def coder_step(number: int) -> str:
    phase1 = section(CODER, "Phase 1 — Implement")
    found = re.search(
        rf"^{number}\. (.*?)(?=^\d+\. |\Z)", phase1, re.DOTALL | re.MULTILINE
    )
    assert found, number
    return found[1]


def proposal_rule() -> str:
    (rule,) = [
        item
        for item in re.split(r"^- ", WRONG, flags=re.MULTILINE)
        if PROPOSAL_NOTE in item
    ]
    return rule


# Criterion 1: the rule, word for word, in four files.
@pytest.mark.parametrize(
    "text",
    [CODER, REVIEWER, TEMPLATE, SKILL],
    ids=["CODER.md", "REVIEWER.md", "interactive.template.md", "SKILL.md"],
)
def test_the_rule_is_in_the_file_word_for_word(text):
    assert text.count(RULE) == 1


# Criterion 2: routine choices and the Decision: note.
def test_the_coder_records_routine_choices_and_does_not_park_for_them():
    assert DECISION_NOTE in CODER
    context = CODER.split(RULE)[1].split("## Where you work")[0]
    assert DECISION_NOTE in context
    assert "does not park" in context or "never parks" in context
    assert "trivial" in context


def test_the_guess_rule_is_gone():
    assert "Do not guess your way through an ambiguous spec" not in CODER


def test_design_decision_means_a_material_choice():
    context = CODER.split(RULE)[1].split("## Where you work")[0]
    assert '"design decision"' in context
    assert "material choice" in context
    # The note and reason text stay as they are.
    assert "Rebase conflict needs a design decision: <files>" in CODER
    assert "needs a design decision) go into the bead's notes" in CODER


def test_a_routine_departure_is_explained_in_a_note_for_the_reviewer():
    context = CODER.split(RULE)[1].split("## Where you work")[0]
    assert "`Note for $REVIEWER:`" in context
    assert "routine" in context


# Criterion 3: the proposal path.
def test_the_proposal_path_parks_with_the_proposal_as_the_last_note():
    rule = proposal_rule()
    assert "material choice" in rule
    assert in_order(
        rule,
        [PROPOSAL_NOTE, PROPOSAL_STATE, 'bd update <id> --assignee="$HUMAN"'],
    )
    assert "notify.py" in rule
    assert "last note" in rule


def test_the_proposal_path_has_both_branch_cases():
    rule = proposal_rule()
    # The branch has work: checkpoint, keep the branch, stay in_progress.
    assert "Checkpoint committed:" in rule
    assert "`in_progress`" in rule
    # No work: back to loop, delete the branch, status open.
    assert in_order(
        rule, ["git checkout loop", "git branch -D <branch>", "--status=open"]
    )
    # The case commands come before the proposal note.
    assert rule.index("--status=open") < rule.index(PROPOSAL_NOTE)
    assert rule.index("Checkpoint committed:") < rule.index(PROPOSAL_NOTE)


def test_a_bead_with_no_proposal_still_parks_as_design_unclear():
    assert 'bd note <id> "Blocked: <reason>"' in WRONG
    assert '--reason "Design unclear"' in WRONG


@pytest.mark.parametrize(
    "text",
    [bullet(CODER, "parked"), coder_step(2)],
    ids=["phase 0 parked", "phase 1 step 2"],
)
def test_a_resume_covers_an_approved_and_a_rejected_proposal(text):
    assert "`Spec change proposed:`" in text
    assert "approves" in text and "part of the bead" in text
    assert "rejects" in text
    assert "`Blocked: <reason>`" in text


def test_the_returned_branch_covers_an_unapproved_material_choice():
    text = bullet(CODER, "returned")
    assert "unapproved material choice" in text
    assert "undo the choice" in text
    assert "proposal" in text
    assert "Disputed finding:" in text


def test_the_parked_rows_and_self_check_name_the_proposal():
    (row,) = [line for line in CODER.splitlines() if line.startswith("| `loop=parked`")]
    assert "spec change proposed" in row
    (row,) = [
        line for line in LOOP_README.splitlines() if line.startswith("| `parked`")
    ]
    assert "Spec change proposed:" in row
    self_check = section(CODER, "Self-check: Am I done?")
    (parked,) = [line for line in self_check.splitlines() if "**Parked:**" in line]
    assert "proposal" in parked


# Criterion 4: the reviewer's rules.
def test_the_reviewer_reads_the_decision_and_proposal_notes():
    phase1 = section(REVIEWER, "Phase 1 — Review round")
    step2 = re.search(r"^2\. (.*?)(?=^3\. )", phase1, re.DOTALL | re.MULTILINE)[1]
    assert "`Decision:`" in step2
    assert "`Spec change proposed:`" in step2


def test_the_reviewer_has_the_four_choice_rules_before_the_departure_rules():
    choices = BLOCKING_RULES.split(RULE)[1].split("**Departures from the design.**")[0]
    assert "contradicts the bead is a departure" in choices
    assert "did not approve is a blocking finding" in choices
    for place in ("`Decision:` note", "`Note for $REVIEWER:`", "only in the diff"):
        assert place in choices, place
    assert "both ship modes" in choices
    assert "approved" in choices and "not a finding" in choices
    assert "missing `Decision:` note" in choices and "non-blocking" in choices


def test_the_departure_rules_name_routine_departures():
    departures = BLOCKING_RULES.split("**Departures from the design.**")[1]
    sound = [line for line in departures.splitlines() if "reason is sound" in line]
    assert len(sound) == 2
    assert all("routine" in line for line in sound)
    local = section(REVIEWER, "Sound departure in `local` mode → escalate to the human")
    assert "routine departure" in local
    local_pass = section(REVIEWER, "Pass in `local` mode → merge")
    assert "routine departure" in local_pass


# Criterion 5: ### Decisions in the pr pass comment only.
def test_decisions_sit_between_departures_and_checked_in_the_pass_comment():
    text = section(REVIEWER, "Pass in `pr` mode → ready for the human to merge")
    body = fenced(text)
    assert in_order(
        body,
        ["### Departures from the design", "### Decisions", "### Checked"],
    )
    assert "`Decision:` note" in body


@pytest.mark.parametrize(
    "heading",
    [
        "Fail in round 1 → back to the coder",
        "Fail in round 2 → escalate to the human",
    ],
)
def test_no_other_comment_has_decisions(heading):
    assert "### Decisions" not in section(REVIEWER, heading)


def test_the_phase_2_intro_says_when_to_include_decisions():
    intro = section(REVIEWER, "Phase 2 — Outcome")
    assert "`### Decisions`" in intro
    assert "reversed" in intro
    assert "departure" in intro


# Criterion 6: refinement in the interactive template.
def test_the_template_settles_routine_questions_and_asks_material_ones():
    assert "Ask the person each design question" not in TEMPLATE
    assert "Settle the routine design questions yourself" in TEMPLATE
    assert "each with a recommendation" in TEMPLATE
    assert '"Decision by the agent: <choice> because <reason>"' in TEMPLATE
    assert "never record it as a decision of the person" in TEMPLATE
    assert "answers the material design questions" in TEMPLATE


# Criterion 7: the review-bead skill and the cold reader.
def test_the_skill_sends_only_material_questions_to_the_person():
    step4 = section(SKILL, "Step 4: Sort the findings")
    assert "Do not answer it yourself" not in step4
    assert "routine" in step4 and "material" in step4
    assert '"Decision by the agent: <choice> because <reason>"' in step4
    (decisions,) = [
        line for line in SKILL.splitlines() if line.startswith("- **Decisions**")
    ]
    assert "Decision by the agent" in decisions
    assert "<a> settled by the agent" in section(SKILL, "Step 6: Record and hand over")


def test_the_cold_reader_marks_each_guess_material_or_routine():
    (guesses,) = [line for line in COLD_READER.splitlines() if "**Guesses.**" in line]
    assert "material or routine" in guesses
    assert "routine guess is minor" in guesses
    assert "`.loop/CODER.md`" in guesses
    assert "`loop/CODER.md`" in guesses
    assert RULE not in COLD_READER


# Criterion 8: the READMEs.
def test_the_loop_readme_describes_the_rule():
    assert "### Decisions" in section(LOOP_README, "Pull request text")
    rules = section(LOOP_README, "Rules of engagement")
    for marker in ("material", "routine", "Decision:", "Spec change proposed:"):
        assert marker in rules, marker
    (parked,) = [line for line in rules.splitlines() if "`loop:parked`" in line]
    assert "spec change" in parked
    assert "asks you each design question" not in LOOP_README
    assert "until you have no questions left" not in LOOP_README
    assert "Decision by the agent" in rules


def test_the_readme_says_which_choices_reach_the_human():
    assert "until you have no questions left" not in README
    assert "material" in README
    assert "Decision by the agent" in README
    assert "ask me about each gap in the specification" in README


@pytest.mark.parametrize("text", [README, LOOP_README], ids=["README", "loop/README"])
def test_every_sound_departure_sentence_says_routine(text):
    for sentence in re.split(r"(?<=\.) ", text):
        if (
            "departure" in sentence
            and "sound" in sentence
            and "unsound" not in sentence
        ):
            assert "routine" in sentence, sentence
