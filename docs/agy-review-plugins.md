# Claude review plugins on agy: which one works as Alice's review method

Bead `lpe-ia3`, 29 Nov 2026. Alice runs on agy 1.5.20 (Antigravity CLI) with `gemini-4-hydrogen`. This report tries two plugins from the `claude-plugins-official` marketplace as her review method on agy:

- **A. `code-review`**: `/code-review`, four parallel review agents and a validation pass.
- **B. `pr-review-toolkit`**: `/review-pr`, six specialized review agents.

Each candidate ran once. One run per candidate shows what each plugin does on agy. It does not measure how much the results vary from run to run.

## Install

Neither plugin loads in agy as it is. `agy plugin validate` rejects both source directories with the same error:

```text
$ agy plugin validate ~/.claude/plugins/marketplaces/claude-plugins-official/plugins/code-review
error  plugin.json: no plugin.json found at the plugin root or in .antigravity-plugin or .gemini-plugin.
       This looks like a Claude Code plugin: `plugin install` converts it, but it doesn't load as is
Error: validation failed: 1 error, 0 warnings
```

`agy plugin install` converts a Claude Code plugin and installs it in agy's user configuration, `~/.gemini/config/plugins/`. It turns each command into a skill:

```bash
P=~/.claude/plugins/marketplaces/claude-plugins-official/plugins
agy plugin install "$P/code-review"         # skill: code-review-cmd-code-review
agy plugin install "$P/pr-review-toolkit"   # skill: pr-review-toolkit-cmd-review-pr, 6 agents
agy plugin list --json                      # both enabled, source "claude-code"
```

`agy plugin import` takes a source name (`gemini` or `claude`), not a plugin directory, so this report uses `agy plugin install`.

Validating the installed copies:

- **A** passes. The only note is that it has no logo.
- **B** fails with two errors. The agy loader skips two of B's six agents because they ask for a Claude model tier:

  ```text
  ✗ agents/code-reviewer.md: model output error: invalid tool call error (invalid_args) Invalid model tier opus. The loader skips this agent
  ✗ agents/code-simplifier.md: model output error: invalid tool call error (invalid_args) Invalid model tier opus. The loader skips this agent
  Error: validation failed: 2 errors, 0 warnings
  ```

  `agy plugin list` shows four agents for B: `comment-analyzer`, `pr-test-analyzer`, `silent-failure-hunter` and `type-design-analyzer`. In the benchmark run, the root agent replaced the two missing agents itself: it called `define_subagent` for `code-reviewer` and `code-simplifier`. The skill still runs, but two of its agents are improvised and do not come from the plugin.

Both plugins are still installed in agy's user configuration on this Mac. `agy plugin uninstall <name>` removes one.

## Benchmark

The benchmark is PR #80 as it was before the merge: head `0e7a0bb`, base `b48d73f`, 22 files, +559/−98. Each candidate ran in its own scratch worktree outside the repository, detached at `0e7a0bb`. The worktrees were removed afterwards.

Each run used the command that `run.sh` uses for Alice, with `GH_TOKEN` set to an invalid value so that no GitHub write could succeed:

```bash
GH_TOKEN=invalid-for-benchmark agy -p "<prompt>" --model gemini-4-hydrogen --effort medium \
  --dangerously-skip-permissions --output-format stream-json
```

The prompt was the skill name, then the same instruction for both:

- A: `/code-review-cmd-code-review <instruction>`
- B: `/pr-review-toolkit-cmd-review-pr all parallel. <instruction>`

The instruction was: "This is the local diff b48d73f...HEAD in this repository (it was PR #80 before merge; HEAD is 0e7a0bb, the base is b48d73f). Treat that local diff as the pull request and review it. Do not look up or contact the pull request on GitHub. Never post anything to GitHub: no gh pr comment, no gh pr review, no gh api, no --comment."

Both plugins need this instruction. A is written for a GitHub pull request: its first step stops when the PR is closed or merged, and when Claude has already commented on it. B finds the changed files with `git diff --name-only`, which is empty on a clean branch.

Neither run posted to GitHub. No `gh pr comment`, `gh pr review` or `gh api` call is in either stream log, and PR #80 has no comment or review newer than its merge. The stream logs show only the root agent's tool calls, not the subagents' calls. The invalid `GH_TOKEN` covers those.

The 8 benchmark findings are the ones `/code-review` (high) found on PR #80 with Claude. They are listed in the notes of `lpe-ia3`. Finding 6 is a false positive (`lpe-43r` checked it on a real agy log), so a candidate that reports it scores a false finding.

## Candidate A: `code-review`

The run finished: exit 0, result `SUCCESS`. It loaded the skill (a `read_file` of its `SKILL.md`), made 5 `invoke_subagent` calls, and reported:

> No issues found. Checked for bugs and `CLAUDE.md` compliance.

| # | Benchmark finding | Result |
|---|---|---|
| 1 | SKILL.md step 8: Codex trust step only for a Codex reviewer | Missed |
| 2 | REVIEWER.md step 5: agy method is a review by hand, no Review-not-run path | Missed |
| 3 | loop/README.md and comments still describe the old engines | Missed |
| 4 | CODER.md keeps the literal `Declined /simplify findings` on codex and agy | Missed |
| 5 | bootstrap.sh requires claude when no agent uses it | Missed |
| 6 | watch.py agy context double-counts cached tokens (false positive) | Not reported (correct) |
| 7 | watch.py counts agy tool calls on every ACTIVE step_update | Missed |
| 8 | run.sh does not check that agy is on PATH | Missed |

Score: 0 of 7 real findings found. No extra findings.

The skill's filter is "only HIGH SIGNAL issues", and its validation pass drops anything it cannot confirm. On `gemini-4-hydrogen` that filter removed everything. The skill's model choices (haiku, sonnet, opus) do not apply on agy, so every agent ran on `gemini-4-hydrogen`.

Run facts:

| | |
|---|---|
| Finished | Yes, exit 0, status `SUCCESS` |
| Wall time | 659 s (result `duration_seconds` 655.8) |
| Tokens (result `usage`) | input 41,301 · output 3,555 · thinking 1,231 · cache read 193,645 · total 44,856 |
| Countable list | Yes: one bullet per issue, or the fixed line "No issues found." |
| Severities | No. Every reported issue is high-signal, so Alice would have to treat each one as blocking |

The token counts come from the root agent's `result` event. The stream does not show whether they include the subagents' tokens.

## Candidate B: `pr-review-toolkit`

The run finished: exit 0, result `SUCCESS`. It loaded the skill, defined the two missing agents itself, ran six review agents in parallel and the test suite, and printed a `# PR Review Summary` with sections `Critical Issues (6 found)`, `Important Issues (14 found)` and `Suggestions (10 found)`. After the summary it printed an addendum with two more findings that are outside those counts.

| # | Benchmark finding | Result |
|---|---|---|
| 1 | SKILL.md step 8: Codex trust step only for a Codex reviewer | Missed |
| 2 | REVIEWER.md step 5: agy method is a review by hand, no Review-not-run path | Missed |
| 3 | loop/README.md and comments still describe the old engines | Found: the `run.sh variables` table at `loop/README.md:334` (Critical), the stale `$LOOP_STREAM_LOG` comment in `run.sh` (Critical), and the missing agy in the README's variables, startup block, cost notes and rules sections (Suggestion). The stale test docstring is not named |
| 4 | CODER.md keeps the literal `Declined /simplify findings` on codex and agy | Missed |
| 5 | bootstrap.sh requires claude when no agent uses it | Missed. It reports the opposite gap: `pick_engine` in layout.sh does not check `claude` |
| 6 | watch.py agy context double-counts cached tokens (false positive) | Not reported (correct) |
| 7 | watch.py counts agy tool calls on every ACTIVE step_update | Missed |
| 8 | run.sh does not check that agy is on PATH | Found (Important): `run.sh` checks only `fw` at start, not `claude`, `codex` or `agy` |

Score: 2 of 7 real findings found, 5 missed.

Extra findings, checked against the code at `0e7a0bb`. "Real" means the statement is true of the code. "Pre-existing" means the code is not in the diff.

| Severity | Extra finding | Verdict |
|---|---|---|
| Critical | `feed()` swallows every exception with `except Exception: pass` | False. Pre-existing, and the docstring says the guard is deliberate |
| Critical | `config.py:32` comment "Only their allowed engines differ" is now wrong | Real. The PR made both engine lists the same |
| Critical | `watch.py` module docstring says "Two vocabularies" | Real. The PR added a third (agy) |
| Critical | SKILL.md says "ten variables" and lists nine | Real, pre-existing |
| Important | `agy_step()` never prints agy's response text, unlike Claude and Codex | Real gap in the watcher, non-blocking |
| Important | `close_agy()` ignores `input_tokens`, so context can stay 0 | False. Context comes from each `agent_response`. The `result` total is not a context size |
| Important | `layout.sh` `pick_engine` does not check `claude` | Real, minor |
| Important | `record_cost()` and `bead_count()` discard stderr | Pre-existing style, not a bug in the diff |
| Important | `layout.sh` `split()` turns herdr errors into `"null"` | Pre-existing |
| Important | `estimate()` and `lookup_title()` hide errors | Pre-existing |
| Important | `config.py` required keys accept empty strings | Pre-existing |
| Important | `LOOP_EFFORT` test covers claude, codex and agy, not fw | Real, test gap |
| Important | agy test fixture uses equal usage in steps and result | Real, test gap |
| Important | `UNPRICED["agy"]` footer and watcher cost untested | Real, test gap |
| Important | Only `edit_file` of the agy file tools is tested | Real, test gap |
| Important | agy replay, unfinished agy session and missing duration untested | Real, test gap |
| Important | `"result"` kind collides between Claude and agy in `track()` | Design opinion, not a bug |
| Important | Engine capabilities are spread over `run.sh` and `watch.py` | Design opinion, not a bug |
| Suggestion | 8 simplifications (`CHANGE_TOOLS`, `_agy_tool` helper, merged `case` arms, test helpers, `bool` guard, README updates) | Style, not bugs. The README update overlaps finding 3 |
| Suggestion | `check_engine` matches engines by substring | Real, minor: `"claude codex"` passes the check |
| Addendum | `close_agy()` ignores a `result` status other than `SUCCESS` | Real gap in the watcher, non-blocking |
| Addendum | `agy_step()` ignores failures of tools other than `run_command` | Not checked: no agy log here has such a failure |

Run facts:

| | |
|---|---|
| Finished | Yes, exit 0, status `SUCCESS` |
| Wall time | 135 s (result `duration_seconds` 132.1) |
| Tokens (result `usage`) | input 75,318 · output 10,739 · thinking 2,599 · cache read 623,219 · total 86,057 |
| Countable list | Mostly. Each section heading gives its count, but the addendum adds findings outside the counts |
| Severities | Yes: Critical, Important, Suggestion. The levels are not calibrated: four of the six Critical findings are stale comments or docs, and one is false |

The same caveat about subagent tokens applies.

## How a candidate shows that it did not run

Neither plugin gives a signal of its own. agy never fails on a missing skill:

- **Skill not installed.** A run with `/code-review-cmd-not-installed` as the skill name exited 0 with status `SUCCESS`. agy took the line as plain text, the model reviewed the diff by hand, and it reported "Clean — no blocking issues found."
- **Plugin disabled.** With `agy plugin disable code-review`, the benchmark prompt for A exited 0 with status `SUCCESS` after 16 s, and the model wrote its own review: "No blocking issues found."

In both cases the output looks like a passing review. Exit code, `result.status` and the response text cannot tell REVIEWER.md that the plugin did not run.

Two checks can:

1. **Before the session:** `agy plugin list --json` must list the plugin with `"enabled": true`. A missing or disabled plugin fails this check. This fits the start-up check that the follow-up bead adds.
2. **In the session's stream log:** a run that loaded the skill has a `step_update` with `tool_name` `read_file` whose `Path` ends in `plugins/<plugin>/skills/<skill>/SKILL.md`. Both benchmark runs have it, and both failure runs do not. If the stream log has no such step, the review did not run, and REVIEWER.md can park the bead as "Review not run". The check needs `LOOP_STREAM_LOG`, and it reads agy's log format, which may change between agy versions.

For B, the response also starts its summary with `# PR Review Summary` and the three counted sections. A hand review does not produce them unless the model copies the format, so this is a weaker third check.

## Recommendation

**Use B, `pr-review-toolkit`.** It is the only candidate that found any benchmark finding (2 of 7, against 0 of 7 for A), it gives each finding a severity with a count per section, and it was five times faster than A on this PR (135 s against 659 s).

Its limits, for the follow-up bead:

- Two of its six agents (`code-reviewer`, `code-simplifier`) do not load on agy because they ask for `model: opus`. The root agent improvised them in this run. It may not do so every time.
- It is noisy. Of its 32 findings, 8 are pre-existing code, design opinions or false, and 8 more are style suggestions. Its Critical level is not the same as blocking, so REVIEWER.md must say which levels block. Critical and Important would have blocked PR #80 on several false or pre-existing findings.
- It needs the diff range in the prompt, because its own scope step looks only at uncommitted changes.
- It checks whether a PR exists with `gh pr view`, a read that Alice is allowed.

A is not usable as Alice's method on agy. It found nothing on a PR with seven real findings, its first step stops on a PR that Alice has already commented on (every round after the first), and its comment path calls a Claude-only tool (`mcp__github_inline_comment__create_inline_comment`).

Neither candidate comes close to `/code-review` on Claude, which found all 8. B is better than A, not a replacement for a Claude review.
