"""The coder's Phase 2 self-review names an engine for every branch (lpe-v10.3).

Freehand gets only the prompt, with no skills, so it takes the diff review
pass that codex and agy take, written in the prompt itself.
"""

import re
from pathlib import Path

LOOP = Path(__file__).parents[1]
CODER = (LOOP / "CODER.md").read_text()
REVIEWER = (LOOP / "REVIEWER.md").read_text()


def step(number: int) -> str:
    found = re.search(
        rf"^{number}\. (.*?)(?=^\d+\. |^#)", CODER, re.DOTALL | re.MULTILINE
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
