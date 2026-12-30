"""The cold reader proposes candidate properties for each bead (lpe-3or.9).

A property is a rule that must hold for all inputs of a kind. The cold reader
proposes at most five candidates. The refining agent turns the good ones into
acceptance criteria that end with "Prove it with a property test." The coder
may not narrow or filter the generated inputs, and the reviewer checks that
the test generates the inputs that the criterion names.
"""

import re

import pytest
from test_review_bead import AGENT, SKILL, SOURCE
from test_review_method import LOOP_README, REVIEWER, section, step
from test_routing_state import CODER

SKILL_TEXT = SKILL.read_text()
COLD_READER = AGENT.read_text()
CLOSING = "Prove it with a property test."


def item(text: str, number: int) -> str:
    """One numbered item of a list, up to the next numbered or unindented line."""
    found = re.search(
        rf"^{number}\. (.*?)(?=^\d+\. |^\S)", text + "\nEND", re.DOTALL | re.MULTILINE
    )
    assert found, number
    return found[1]


def coder_step(number: int) -> str:
    phase1 = section(CODER, "Phase 1 — Implement")
    return item(phase1, number)


# Criterion 1: item 6 of the cold reader's report.
def test_the_cold_reader_has_item_6_after_item_5():
    report = COLD_READER.split("Report what stands between")[1]
    assert report.index("5. **Missing names.**") < report.index(
        "6. **Candidate properties.**"
    )


def test_item_6_gives_the_limit_the_four_parts_and_none():
    text = item(COLD_READER, 6)
    assert "At most five" in text
    assert "most valuable first" in text
    assert '"None" is a valid answer' in text
    assert '"For any"' in text
    assert "out of scope" in text
    assert "would break it" in text
    assert '"new behavior"' in text
    assert "quoted sentence of the bead" in text


def test_item_6_bans_rules_taken_from_the_code_alone():
    text = item(COLD_READER, 6)
    assert "what the code does today" in text
    assert "bug into a rule" in text
    assert "already asks to prove with a property test" in text


def test_a_candidate_is_not_a_finding():
    closing = COLD_READER.split("6. **Candidate properties.**")[1]
    assert "probably cause a review bounce" in closing and "minor" in closing
    assert "proposal, not a finding" in closing
    assert "does not count in the number of findings" in closing
    assert "Do not propose a redesign." in COLD_READER


# Criterion 2: the skill sorts, writes and counts the candidates.
def test_step_4_sorts_the_candidates():
    text = section(SKILL_TEXT, "Step 4: Sort the findings")
    assert "candidate property" in text
    for reason in ("wrong", "a few examples", "repeats a criterion"):
        assert reason in text, reason
    assert "routine" in text
    assert '"new behavior"' in text
    assert "material one goes to the person" in text


def test_step_5_writes_an_accepted_candidate_as_a_criterion():
    text = section(SKILL_TEXT, "Step 5: Fix the bead")
    assert "numbered acceptance criterion" in text
    assert '"For any"' in text
    assert "out of scope" in text
    assert f'"{CLOSING}"' in text
    assert "rewrite that criterion" in text


def test_step_5_covers_a_project_with_no_property_test_library():
    text = section(SKILL_TEXT, "Step 5: Fix the bead")
    assert "no property test library" in text
    assert "dependency" in text and "material choice" in text
    assert "example cases" in text


def test_step_6_counts_the_accepted_candidates():
    text = section(SKILL_TEXT, "Step 6: Record and hand over")
    assert "<p> properties accepted of <c> proposed" in text
    assert text.index("<m> left as minor") < text.index("<p> properties accepted")


def test_the_rules_for_all_inputs_item_stays():
    (rules,) = [
        line
        for line in SKILL_TEXT.splitlines()
        if line.startswith("- **Rules for all inputs**")
    ]
    assert rules == (
        '- **Rules for all inputs** are written as "for any ..." and say "prove it '
        'with a property test". A rule such as "bad input is rejected" is this '
        "kind of rule."
    )


# Criterion 3: the coder does not weaken a property test.
def test_the_coder_does_not_narrow_or_filter_the_inputs():
    text = coder_step(5)
    assert f'"{CLOSING}"' in text
    assert "every input that the criterion names" in text
    assert "Do not narrow them" in text
    assert "filter out an input that fails" in text
    assert "fix the code" in text


def test_the_coder_has_one_exception_for_a_bug_outside_the_bead():
    text = coder_step(5)
    assert '"Handling Discovered Work"' in text
    assert "exclude only that input" in text
    assert "bug bead in a comment next to the exclusion" in text
    assert "`Departure:` note" in text


# Criterion 4: the reviewer reads how the inputs are generated.
def test_the_reviewer_checks_the_generated_inputs():
    text = step(4)
    assert f'"{CLOSING}"' in text
    assert "not a list of examples" in text
    assert "narrower than the criterion" in text
    assert "filter that removes inputs" in text
    assert re.search(r"mean \*\*not verified\*\*", text)


def test_a_named_exclusion_goes_to_the_departure_rules():
    text = step(4)
    assert "names a bug bead" in text
    assert "`Departure:` note" in text
    assert "routine departure" in text
    assert "departure rules" in text


def test_the_blocking_list_has_no_new_entry():
    blocking = REVIEWER.split("**Blocking**")[1].split("\n\n")[0]
    assert "property" not in blocking


# Criterion 5: loop/README.md.
def test_the_loop_readme_describes_candidate_properties():
    text = section(LOOP_README, "Review a bead before assignment")
    assert "candidate propert" in text
    assert "material" in text
    good = (
        "For any valid loop.toml and any set of names in it that are empty or "
        "only whitespace, config.py check reports exactly those names. "
        f"{CLOSING}"
    )
    weak = "For any loop.toml, config.py check works correctly."
    assert good in text
    assert weak in text
    assert text.index(good) < text.index(weak)


# Criterion 6: no file names the library.
@pytest.mark.parametrize(
    "path",
    [*sorted(SOURCE.rglob("*.md")), "CODER.md", "REVIEWER.md"],
    ids=str,
)
def test_no_file_names_hypothesis(path):
    text = {"CODER.md": CODER, "REVIEWER.md": REVIEWER}.get(path)
    if text is None:
        text = path.read_text()
    assert "hypothesis" not in text.lower()


@pytest.mark.parametrize("text", [SKILL_TEXT, COLD_READER], ids=["skill", "agent"])
def test_the_new_text_is_generic(text):
    assert "Ralph" not in text
    assert "loop/tests/" not in text
