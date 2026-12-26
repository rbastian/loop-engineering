"""Departures from the design get their own note (lpe-6er.4).

The coder writes one `Departure:` note for each departure from the bead. The
reviewer copies each one into `### Departures from the design` in the PR
comment, and counts the notes before it posts, so that no departure is missed.
"""

import re

from test_material_choices import RULE_CONTEXT
from test_prompt_defects import (
    BLOCKING_RULES,
    CODER_STEP_14,
    README,
    SOUND_DEPARTURE,
    table_row,
)
from test_review_method import LOOP_README, REVIEWER, fenced, section, step

DEPARTURE_NOTE = (
    'bd note <id> "Departure: <what differs from the bead> because <reason>"'
)
REVIEWER_NOTE = 'bd note <id> "Note for $REVIEWER: <what and why>"'
DEPARTURES = BLOCKING_RULES.split("**Departures from the design.**")[1]
CHOICES = BLOCKING_RULES.split("Judge the coder's choices")[1].split(
    "**Departures from the design.**"
)[0]
PHASE2_INTRO = section(REVIEWER, "Phase 2 — Outcome").split("#### ")[0]
PR_PASS = section(REVIEWER, "Pass in `pr` mode → ready for the human to merge")
LOCAL_SECTION = section(REVIEWER, SOUND_DEPARTURE)


def sentences(text: str) -> list[str]:
    return re.split(r"(?<=\.) ", text)


# Criterion 1: the coder's Departure: note.
def test_step_14_gives_the_departure_note_before_the_note_for_the_reviewer():
    assert DEPARTURE_NOTE in CODER_STEP_14
    assert CODER_STEP_14.index(DEPARTURE_NOTE) < CODER_STEP_14.index(REVIEWER_NOTE)


def test_step_14_writes_one_departure_note_for_each_departure():
    assert "one note for each departure" in CODER_STEP_14
    for part in ("description", "design", "trap list", "acceptance criteria"):
        assert part in CODER_STEP_14, part


def test_a_forbidden_change_is_a_departure_also_when_necessary():
    (rule,) = [s for s in sentences(CODER_STEP_14) if "forbids" in s]
    assert "departure" in rule
    assert "necessary" in rule


def test_an_unmentioned_choice_is_a_decision_not_a_departure():
    (rule,) = [s for s in sentences(CODER_STEP_14) if "does not mention" in s]
    assert "not a departure" in rule
    assert "`Decision:`" in rule


def test_the_note_for_the_reviewer_no_longer_names_departures():
    assert "deliberate departure from the design and its reason" not in CODER_STEP_14
    (rule,) = [s for s in sentences(CODER_STEP_14) if "not for a departure" in s]
    assert "`Note for $REVIEWER:`" in rule
    assert "hard to check" in rule and "risk" in rule
    assert "no `Departure:` note is a blocking finding" in CODER_STEP_14


def test_the_rule_paragraph_sends_a_routine_way_around_to_a_departure_note():
    assert "`Departure:` note" in RULE_CONTEXT
    assert "`Note for $REVIEWER:`" not in RULE_CONTEXT


# Criterion 2: the reviewer reads and judges the Departure: note.
def test_the_reviewer_reads_the_departure_notes():
    assert "`Departure:`" in step(2)


def test_the_unapproved_material_choice_rule_names_both_notes():
    (rule,) = [line for line in CHOICES.splitlines() if "did not approve" in line]
    assert "`Departure:` note" in rule
    assert "`Note for $REVIEWER:`" in rule


def test_the_departure_rules_judge_the_departure_note():
    assert "explains in a `Departure:` note is judged like this" in DEPARTURES


def test_a_departure_explained_in_another_note_counts_as_explained():
    (rule,) = [s for s in sentences(DEPARTURES) if "counts as explained" in s]
    assert "`Note for $REVIEWER:`" in rule and "`Decision:`" in rule
    assert any("### Decisions" in s and "not also" in s for s in sentences(DEPARTURES))


def test_a_departure_that_no_note_explains_blocks_also_when_sound():
    (rule,) = [s for s in sentences(DEPARTURES) if "no note explains" in s]
    assert "blocking finding" in rule
    assert "sound" in rule


def test_the_escalated_row_and_the_local_section_name_the_departure_note():
    assert "`Departure:` note" in table_row(REVIEWER, "escalated")
    assert "`Note for $REVIEWER:`" not in table_row(REVIEWER, "escalated")
    assert "`Departure:` note" in LOCAL_SECTION
    assert "`Note for $REVIEWER:`" not in LOCAL_SECTION


# Criterion 3: the PR comment lists every Departure: note.
def test_the_pass_comment_has_one_bullet_for_each_departure_note():
    body = fenced(PR_PASS)
    departures = body.split("### Departures from the design")[1].split("###")[0]
    assert "- <what differs> because <reason>" in departures
    assert "`Departure:` note" in departures
    assert "(undone)" in departures


def test_the_reviewer_counts_the_departure_notes_before_it_posts():
    text = PR_PASS.split("gh pr comment <number>")[0]
    assert "count" in text and "`Departure:`" in text
    assert "bd show <id>" in text


def test_the_phase_2_paragraph_gives_the_departure_list_rules():
    assert "only on a pass in `pr` mode with a routine departure" not in PHASE2_INTRO
    assert "one bullet for each note that starts with `Departure:`" in PHASE2_INTRO
    assert "every round" in PHASE2_INTRO
    assert "two bullets" in PHASE2_INTRO
    assert "(undone)" in PHASE2_INTRO
    assert "count" in PHASE2_INTRO and "never routes the bead" in PHASE2_INTRO
    assert "no departure and no `Departure:` note" in PHASE2_INTRO
    assert "Leave out a decision that a later round reversed" in PHASE2_INTRO


def test_several_departures_follow_the_one_summary_marker():
    (rule,) = [s for s in sentences(PR_PASS) if "semicolons" in s]
    assert "Departure from the design:" in PR_PASS
    assert "several" in rule


# Criterion 4: the READMEs name the note.
def test_loop_readme_names_the_departure_note():
    assert '"Departure:"' in table_row(LOOP_README, "escalated")
    (comment,) = [
        line
        for line in LOOP_README.splitlines()
        if line.startswith("The reviewer posts one comment")
    ]
    assert '"Departure:"' in comment
    (handoff,) = [
        line for line in LOOP_README.splitlines() if line.startswith("- At handoff")
    ]
    assert '"Departure:"' in handoff
    assert '"Note for <reviewer>:"' in handoff


def test_readme_names_the_departure_note_and_keeps_the_note_for_the_reviewer():
    (paragraph,) = [
        line for line in README.splitlines() if "deliberate departure" in line
    ]
    assert '"Departure:"' in paragraph
    (note,) = [s for s in sentences(paragraph) if "Note for <reviewer>:" in s]
    assert "risk" in note and "hard to check" in note
