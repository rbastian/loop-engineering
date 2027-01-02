"""The coder's Phase 2 self-review names an engine for every branch (lpe-v10.3).

Freehand gets only the prompt, with no skills, so it takes the diff review
pass that codex and agy take, written in the prompt itself.
"""

import re

from .test_review_method import REVIEWER, section
from .test_routing_state import CODER


def step(number: int) -> str:
    """One numbered step of CODER.md Phase 2, with its indented lines."""
    phase2 = section(CODER, "Phase 2 — Clean")
    found = re.search(
        rf"^{number}\. (.*?)(?=^\d+\. |^\S|\Z)", phase2, re.DOTALL | re.MULTILINE
    )
    assert found, number
    return found[1]


def test_step_8_gives_freehand_the_diff_review_pass():
    (line,) = [x for x in step(8).splitlines() if 'git diff "$BASE"...HEAD' in x]
    assert line.lstrip().startswith("- `codex`, `agy` or `freehand` →")


def test_step_9_names_freehand():
    assert "the Phase 2 review pass on `codex`/`agy`/`freehand`" in step(9)


def test_the_checklist_names_freehand():
    (line,) = [x for x in CODER.splitlines() if x.startswith("- [ ] Code has been")]
    assert "the Phase 2 diff review pass on `codex`/`agy`/`freehand`" in line


def test_the_declined_findings_label_is_unchanged():
    assert 'bd note <id> "Declined /simplify findings: ..."' in CODER
    assert "`Declined /simplify findings:`" in REVIEWER


def test_step_8_runs_the_checks_and_the_touched_tests():
    assert "every check of the gate except the full test suite" in step(8)
    assert "the tests that your change touches" in step(8)


def test_step_8_does_not_run_the_full_suite():
    assert "Do not run the full test suite here: step 12 runs the full gate." in step(8)
    assert "then the gate" not in step(8)


def test_step_12_still_runs_the_full_gate():
    assert (
        "Run the full gate (Project section) one final time, "
        "on the exact code you are about to hand over."
    ) in CODER


def test_broken_main_names_the_step_8_checks():
    assert (
        "When a check or a test fails at step 8, or the gate fails at step 12," in CODER
    )
    assert "(step 8 or step 12)" not in CODER
