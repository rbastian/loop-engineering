# loop

This folder holds the multi-agent loop. Each agent is a headless session that `run.sh` starts again and again. Each agent works only on the beads that are assigned to it. To hand a bead to the next agent, an agent changes the assignee.

The loop has three roles: CODER, REVIEWER and HUMAN. The coder and the reviewer are agents. The coder implements and the reviewer reviews. The human specs, merges and settles escalations. Each project gives the names for all three roles in `.loop/loop.toml`. The default agent names are Ralph for the coder and Alice for the reviewer.

- The coder implements one bead per session in its own git worktree, on the home branch `loop`.
- The reviewer reads the coder's branch in its own worktree, on a detached HEAD.
- What happens after a review passes depends on the ship mode.

You write the spec interactively, and the agents implement it headlessly. Each session starts fresh and reads its bead, prompts, project configuration and repository. Beads records task progress and handoffs between sessions.

## Ship modes

The ship mode is a setting in `.loop/loop.toml`. It has two values.

`pr` is the default. Use it for every repository that more than one person works in.

1. The coder pushes the branch to `origin` and opens a pull request against `main`.
2. The reviewer reviews the branch and posts the result as a pull request comment.
3. If the review passes, the reviewer sets `loop=merge` and assigns the bead to the human.
4. The human approves and merges the pull request, then runs `bd close <id>` and `bd set-state <id> loop=done`.

The reviewer comments but does not approve. The agents act as the GitHub account in `github_account` under `[ship]` in `.loop/loop.toml`, usually the human's own account. GitHub does not let an account approve its own pull request. Any CI on the pull request runs in addition to the gate.

`.loop/project.md` also holds the one list of the remote actions that each role can do in `pr` mode, under "Remote actions in `pr` mode". An action that is not on the list is not allowed.

`local` is only for a repository with one user. No remote is necessary. If the review passes, the reviewer merges the branch into `main` in the primary checkout with `git merge --no-ff`. Then the reviewer closes the bead, sets `loop=accept` and assigns the bead to the human.

### Pull request text

In `pr` mode the coder's pull request description and the reviewer's pull request comments are Markdown. Each agent passes the text with `--body-file -` and a quoted heredoc (`<<'EOF'`). The shell expands nothing inside a quoted heredoc, so backticks, `$` and quotes reach GitHub unchanged. The agent types the bead ID, the round and the sha into the text itself. The bead notes stay plain text with the same markers, because the routing, the watchers and `run.sh` read them.

When it opens the pull request, the coder writes the description once. It has a bead line, a summary, one bullet per changed file or area, and one checklist line per acceptance criterion:

```markdown
Bead: lpe-415

## Summary

The PR description and the review comments are structured Markdown. Each body goes through a quoted heredoc.

## Changes

- `loop/CODER.md`: step 13 opens the PR with `--body-file -`.
- `loop/REVIEWER.md`: each `gh pr comment` uses the headed layout.

## Acceptance criteria

- [x] 1. The PR body uses a quoted heredoc (`test_the_coder_opens_the_pr_with_a_body_file_heredoc`)
- [ ] 2. A live PR shows the layout (not checked: no network in the test run)
```

The reviewer posts one comment for each pass, round 1 fail and escalation. The heading names the outcome and the round: `passed`, `changes needed` or `escalated to <human>`. A short block gives the method, the finding counts and the gate result. Then come `### Blocking findings` (a numbered list, left out on a pass), `### Departures from the design` (only on a pass in `pr` mode, one bullet for each "Departure:" note of the coder, and left out when there is no departure), `### Decisions` (only on a pass in `pr` mode, one bullet for each "Decision:" note of the coder), `### Checked`, `### Non-blocking findings` and `### Acceptance evidence` as a table:

```markdown
## Review by Alice: changes needed (round 1)

/code-review: 3 findings (1 blocking). Gate: passed on `a1b2c3d`, 343 tests.

### Blocking findings

1. `loop/REVIEWER.md`: the escalation comment still uses `--body "..."`.

### Checked

- Design item 5: the bead-note markers are unchanged.

### Non-blocking findings

- None

### Acceptance evidence

| # | Outcome | Evidence |
|---|---|---|
| 1 | verified | `test_the_coder_opens_the_pr_with_a_body_file_heredoc` |
| 2 | not verified | the escalation comment, see finding 1 |
```

If lpe-6er.1 (the Behavior, Soundness and Evidence parts of a review) is built later, it changes these reviewer sections.

## Routing state

The agents do not route on the text of bead notes. Each bead carries two bd state dimensions (named values that bd stores as labels):

- `loop` tells where the bead stands. bd stores it as the label `loop:<value>`.
- `round` is the review round. bd stores it as the label `round:<n>`. A bead with no `round` label is at round 0.

An agent reads a value with `bd state <id> loop` and sets one with `bd set-state <id> loop=<value> --reason "<short reason>"`. Each set replaces the old value. bd also records each change as a closed child bead of type `event`, for example `<id>.1`. These children do not appear in `bd ready`. Do not filter or delete them.

The notes stay the human-readable log, with the same markers as before, for example "Returned to Ralph after review round 1". `watch.py` and the human read them. No agent routes on them.

This table is the one source for the `loop` values. `CODER.md` and `REVIEWER.md` must agree with it. If they do not, `tests/test_routing_state.py` fails.

| `loop` value | Set by | When | Assignee after | Status |
|---|---|---|---|---|
| `coding` | coder | The coder sets it at claim (Phase 1 step 3). When the coder resumes a bead in state `parked`, `escalated` or `blocked`, the coder also sets it. A bead in state `returned` or `rebase` keeps that state until the handoff at step 14. | coder | `in_progress` |
| `review` | coder | At handoff (step 14) after new work or after it addresses review findings | reviewer | `in_progress` |
| `rebased` | coder | At handoff after a rebase only, with any conflicts that the coder resolved in it | reviewer | `in_progress` |
| `reviewing` | reviewer | A review round started (Phase 1 step 1), after the reviewer sets the round | reviewer | `in_progress` |
| `returned` | reviewer | Round 1 failed | coder | `in_progress` |
| `rebase` | reviewer | Merge conflict, or pull request `CONFLICTING` | coder | `in_progress` |
| `merge-wait` | reviewer | `local` mode, review passed, primary checkout busy | reviewer | `in_progress` |
| `merge` | reviewer | `pr` mode, review passed | human | `in_progress` |
| `accept` | reviewer, or coder in recovery | `local` mode, merged and closed. In one recovery case the coder sets it: its Phase 0 finds the branch already merged to `main`. | human | `closed` |
| `escalated` | reviewer | Round 2 or later failed, or the gate fails or a blocking finding remains after a decision from the human, or in `local` mode a routine departure from the design that a "Departure:" note explains with a sound reason | human | `in_progress` |
| `parked` | coder or reviewer | The coder: gate fails twice at step 12, push or `gh` fails at step 13, no code written at step 10, a proposed spec change (a "Spec change proposed:" note), design unclear, or a rebase conflict that needs a design decision. The reviewer: Review not run, because its default review method cannot run. | human | If a branch with work exists, use `in_progress`. Otherwise, use `open` with the branch deleted. |
| `blocked` | coder | Gate fails on `main` (broken main), beside the dependency on the `broken-main` bug bead | coder | `open` |
| `done` | human, or coder in recovery | After the merge and `bd close` in `pr` mode, or after acceptance in `local` mode. In one recovery case the coder sets it: its Phase 0 finds the pull request already merged. | unchanged | `closed` |

The `round` dimension follows these rules:

1. When the reviewer takes a bead in state `review`, it sets `round=<n>` with n = round + 1, then sets `loop=reviewing`. It writes the "Review round <n> started" note.
2. When the reviewer takes a bead in state `rebased`, it keeps the round. It writes a "Review round <n> resumed after rebase" note. If the rebased diff differs from the reviewed diff, for example where a "Rebase conflicts resolved:" note says that the coder resolved conflicts, it reads only the parts that differ. A blocking problem there takes the normal fail path of the current round. It runs the gate again and goes to the outcome. It writes no new "started" note.
3. A failed round 1 sets `loop=returned`. A failed round 2 or later sets `loop=escalated`.
4. When the coder resumes a bead from `escalated`, it sets `round=0`, so that the next review is round 1 with one bounce available. No other resume resets the round.
5. When the reviewer resumes a bead from `parked`, it keeps the round, because the round did not run. It writes a "Review round <n> restarted" note instead of a new "started" note. A bead in state `reviewing` at the start of a reviewer session had a round that ended before an outcome, for example in a crash. The reviewer resumes it the same way. A crash between the two `bd set-state` commands of the round start still adds a round.
6. When the reviewer resumes a bead from `escalated`, it keeps the round. It writes a "Review round <n> resumed after decision from <human>" note. If the branch did not change, it runs only the gate and judges the findings of the escalated round by the decision. If the branch changed, it runs a full round with the same number. If the decision asks for code changes, it assigns the bead to the coder and leaves `loop=escalated`.

A parked or escalated bead goes to the human, so `run.sh` does not wake the coder for it. To resume it, add a note that tells the coder what to do, then run `bd update <id> --assignee=<coder>`. The coder reads your newest note, sets `loop=coding` and continues. A parked bead with status `open` becomes ready and goes through Phase 1, which reuses an existing `feat/` branch.

To give an escalated bead to the reviewer instead, add a note that starts with `Decision from <human>`, then run `bd update <id> --assignee=<reviewer>`. The reviewer judges the findings of the escalated round by your decision (round rule 6). A reply to a Telegram decision message writes the same note and assignment, see [Telegram replies](#telegram-replies).

If its default review method cannot run, the reviewer parks a bead with a "Review not run: <error>" note. Fix the cause, then run `bd update <id> --assignee=<reviewer>`. The reviewer runs the same round again.

## Files

| File | Purpose |
|---|---|
| `run.sh` | The command that starts the loop. It starts `run.py` through `uv run`. Every agent uses the same script with its own prompt. |
| `run.py` | The loop. It polls beads for work assigned to one agent name and starts one headless session per iteration. It is Python 3.13 with no dependencies. |
| `CODER.md` | The coder's prompt: the loop protocol for the coder role. |
| `REVIEWER.md` | The reviewer's prompt: the loop protocol for the reviewer role. |
| `project.template.md` | The template for `.loop/project.md`, the project overlay. It holds prose only. |
| `interactive.template.md` | The template for the interactive section of `CLAUDE.md` and `AGENTS.md`. The section tells an interactive agent to orient a new person, to refine and assign beads, and not to implement them. It also defines how to record the human time and the escaped bugs. |
| `watch.py` | The watcher. It shows a live session log as one line per tool call. |
| `notify.py` | The Telegram send command. `run.sh` calls it to send short messages to the human about the loop. |
| `reply.py` | The reply reader. It turns the human's Telegram replies to decision messages into bead notes and assignments. |
| `config.py` | The one reader of `.loop/loop.toml`, the local configuration. It checks the file and prints its values. See [Configuration](#configuration). |
| `harness-files` | The one list of the files that `bootstrap.sh` and `update.sh` copy into `.loop/`, one name per line. A new harness file needs one line in this list and no other change. |
| `metrics.py` | The workload report. It shows the human time, lead time, review returns, escapes and token cost of each bead. |
| `../skills/review-bead/` | The review-bead skill and its cold-reader agent. `bootstrap.sh` and `update.sh` install them into the project's `.claude/`. See [Review a bead before assignment](#review-a-bead-before-assignment). |
| `../skills/dev-env-setup/scripts/queue.sh` | The queue script. It shows one agent's in-progress, ready and blocked beads. |
| `tests/` | Tests for `watch.py`, `run.sh`, the setup scripts and the prompts. |

## The project overlay

The agent prompts hold only the loop protocol. They contain no facts about a project. At the start of every session, `run.sh` builds each prompt from three parts, in this order:

1. The role prompt, for example `CODER.md`.
2. `project.md`, the overlay. It is prose that the whole team shares: what the project is, the meaning of each role, the ship mode and the remote actions, the tech stack, the gate, the external services and the extra review checks.
3. The "Roles and paths" block that `config.py roles` prints from `.loop/loop.toml`. It gives the values of the thirteen names, for example `CODER`, `SHIP_MODE` and `CODER_WORKTREE`. The block comes last, so it stays in the Project section that the role prompts name.

`project.md` holds no values. Either role can run on `claude`, `codex`, `fw`, `agy` or `freehand`. See [Configuration](#configuration) for the values.

To rename an agent, change its `name` in `loop.toml` and restart its loop with the new name. Then assign each open bead of the old name to the new name. Worktree and log paths do not need to follow the name.

These variables control the overlay:

- `LOOP_OVERLAY` points `run.sh` at another overlay file.
- `LOOP_OVERLAY=none` runs the prompt with no overlay.
- `LOOP_PRINT_PROMPT=1` prints the combined prompt, with the Roles and paths block, and exits. Use it to check an overlay.

## Configuration

`.loop/loop.toml` is the local configuration of the loop. It holds the facts that differ between machines: the paths, the agent names, the engines, the models and the ship mode. `config.py` is the one script that reads it. `run.sh`, `layout.sh`, `worktrees.sh`, `bootstrap.sh` and `update.sh` call it, and `notify.py`, `reply.py` and `metrics.py` call its `load` function. Each of them checks the file first. If the file is not valid, the script prints the error of each key path and stops before any loop, pane or worktree starts.

The schema:

```toml
[project]
primary = "/path/to/project"        # required
bead_prefix = "lpe"                 # required
human = "Rob Bastian"               # required: the bd assignee for the human's queues

[ship]
mode = "pr"                         # required: pr or local
github_account = "rbastian"         # required in pr mode, empty or absent in local mode

[coder]
name = "Ralph"                      # required: the bd assignee that the coder's loop polls for
engine = "claude"                   # claude, codex, fw, agy or freehand, default claude
model = "claude-opus-5-5"           # default "", the engine's default model
worktree = "/path/to/project-ralph" # required

[reviewer]
name = "Alice"                      # required
engine = "claude"                   # claude, codex, fw, agy or freehand, default claude
model = "claude-sonnet-5-5"         # default ""
worktree = "/path/to/project-alice" # required
```

Every path must be absolute. `config.py` reports an error for each of these problems:

- An unknown table or key, or a missing required key.
- An engine or a ship mode outside its allowed values.
- A value that is not a string, or a value that contains `{{`.
- Engine `fw` or `freehand` with an empty model.
- An empty `github_account` in `pr` mode, or a `github_account` in `local` mode.
- A relative path.
- An empty `bead_prefix`, `human` or agent `name`, or one that holds only whitespace.
- The same name for the coder and the reviewer.
- The same path twice among `primary` and the two `worktree` values. A trailing slash does not make two paths differ.
- A TOML syntax error, with its line number.

Each error names the key path, for example `loop.toml: coder.engine: must be claude, codex, fw, agy or freehand (got: gemini)`. One run prints every error, not only the first.

The subcommands:

- `config.py check` exits 0 and prints nothing if the file is valid. Otherwise it prints the errors and exits 1.
- `config.py get <table.key>` prints one value, with its default applied. An unknown key exits 1.
- `config.py export` prints one shell assignment per line, for `eval` in bash 3.2. The names are `PRIMARY`, `BEAD_PREFIX`, `HUMAN`, `SHIP_MODE`, `GITHUB_ACCOUNT`, `CODER`, `CODER_ENGINE`, `CODER_MODEL`, `CODER_WORKTREE`, `REVIEWER`, `REVIEWER_ENGINE`, `REVIEWER_MODEL` and `REVIEWER_WORKTREE`. Each value is in single quotes.
- `config.py roles` prints a `## Roles and paths` heading and one bash code block with the same names and unquoted values. `run.sh` adds this block to each prompt.

Each subcommand checks the file first and exits 1 if the file is not valid. By default, `config.py` reads `loop.toml` in its own directory. `--file <path>` reads another file. A Python script can call `load(path)`, which returns the values with defaults applied or raises `ConfigError`. The `errors` attribute of `ConfigError` holds the list of error lines.

`run.sh` reads `loop.toml` beside itself, through `config.py` beside itself. `layout.sh`, `worktrees.sh`, `bootstrap.sh` and `update.sh` read `.loop/loop.toml` of the project through `loop/config.py` of the clone. All of them run `config.py` through `uv`. `bootstrap.sh` writes `loop.toml` from its arguments, and it keeps an existing file. To change a value, edit `loop.toml` and restart the loops.

### Migrate an old project.md

Before lpe-umq.2, `.loop/project.md` held the values as `KEY=value` lines, for example `CODER=Ralph`, in three bash code blocks. If `.loop/loop.toml` does not exist, `update.sh` migrates these lines before its other checks:

1. It writes `.loop/loop.toml` from the `KEY=value` lines. A missing `CODER_ENGINE`, `CODER_MODEL`, `REVIEWER_ENGINE` or `REVIEWER_MODEL` line gets its default.
2. It runs `config.py check` on the new file. If the check fails, it deletes the new file, prints the errors and exits 1. `project.md` does not change. Fix the lines in `project.md`, or write `loop.toml` by hand, then run `update.sh` again.
3. It removes the `KEY=value` lines from `project.md`, and each bash code block that is then empty. Every other line stays as it is.
4. It prints the diff of `project.md`. Review the diff and commit `project.md`.

`update.sh` never overwrites an existing `loop.toml`, and it does not migrate when the file exists.

## Install in a project

The `dev-env-setup` skill in `../skills/dev-env-setup` does the setup. See the root README for how to install it. The skill asks for the agent names, the ship mode and the human who approves merges. It copies this folder into the project as `.loop/`, writes `.loop/project.md` from the template, and writes `.loop/loop.toml` from the answers. It also writes the interactive section into `CLAUDE.md` and `AGENTS.md`, between the `<!-- BEGIN LOOP INTERACTIVE -->` and `<!-- END LOOP INTERACTIVE -->` markers. Then it creates both worktrees and starts both loops and both watchers in Herdr or Rex, or prints the commands when neither runs.

To set up a project by hand, follow these steps:

1. Copy each file that `harness-files` lists into the project as `.loop/`. The list names itself, so copy `harness-files` too.
2. Copy `project.template.md` to `.loop/project.md` and fill every `{{...}}` placeholder. Write `.loop/loop.toml` as in [Configuration](#configuration), and run `uv run .loop/config.py check`.
3. Add `extend-exclude = [".loop"]` under `[tool.ruff]` in `pyproject.toml`, so that the gate does not lint the harness. pytest skips folders that start with a dot.
4. Fill the placeholders in `interactive.template.md` and put the result into `CLAUDE.md` and `AGENTS.md`, after the first H1 heading and before the beads blocks.
5. In `pr` mode, make sure that the repository has an `origin` remote, that `main` is on it, and that `gh` is authenticated.
6. Copy `../skills/review-bead/SKILL.md` to `.claude/skills/review-bead/SKILL.md` and `../skills/review-bead/agents/cold-reader.md` to `.claude/agents/cold-reader.md`. In the agent, replace `{{CODER_MODEL}}` with `coder.model` when the coder runs on `claude`, or delete the `model:` line.
7. Create the worktrees from the primary checkout:

   ```bash
   git worktree add -b loop ../<name>-ralph main
   git worktree add --detach ../<name>-alice main
   ```

## Review a bead before assignment

Use the review-bead skill after a bead has a design and acceptance criteria, and before you assign it to the coder. In an interactive Claude Code session in the project, run `/review-bead <id>`, or ask the agent to review the bead for readiness. The skill starts the cold-reader agent, a fresh agent that reads the bead as the coder would and does not see the conversation. It then checks the bead against a checklist, settles the routine design questions itself, asks you the material ones, writes the answers into the bead and adds a `Readiness review` note. It assigns the bead to the coder only after you agree that the bead is ready.

The cold reader runs on the coder's model when `coder.engine` is `claude`. For a coder on another engine, it runs on the session's model, and the note says that the cold read ran on a different model. After you change `coder.engine` or `coder.model` in `.loop/loop.toml`, run `update.sh` to rewrite the agent's `model` line.

The cold reader also proposes up to five candidate properties for each bead. A candidate property is a rule that must hold for all inputs of a kind, and a property test generates the inputs and searches for one that breaks it. The skill accepts or rejects each candidate that restates the bead, and asks you about a material one that adds new behavior. An accepted candidate becomes an acceptance criterion that ends with "Prove it with a property test.", and the coder may not narrow its inputs to make the test pass. For example:

- Good: "For any valid loop.toml and any set of names in it that are empty or only whitespace, config.py check reports exactly those names. Prove it with a property test." It names the inputs, and a wrong answer is easy to see.
- Weak: "For any loop.toml, config.py check works correctly." No input can break it, because it does not say what correct is.

## Running

Start each loop from its worktree, and point it at the `.loop/` files in the primary checkout. Prompt changes merged to `main` then take effect at the next session. The first argument to `run.sh` is the agent name from `loop.toml`. These examples use the default names.

`layout.sh` from the setup skill starts both loops, both queues, both watchers and the Beads list in Herdr or Rex. Outside both, it starts nothing and prints these commands with the values of `.loop/loop.toml`, one block for each terminal. See [Stop and restart](#stop-and-restart).

```bash
cd ../<name>-ralph
LOOP_MODEL=claude-opus-5-5 LOOP_STREAM_LOG=1 LOOP_SHOW_BEAD=1 LOOP_LOG_DIR=/tmp/<name>-ralph-sessions \
  <primary>/.loop/run.sh Ralph <primary>/.loop/CODER.md

cd ../<name>-alice
LOOP_MODEL=claude-sonnet-5-5 LOOP_STREAM_LOG=1 LOOP_SHOW_BEAD=1 LOOP_LOG_DIR=/tmp/<name>-alice-sessions \
  <primary>/.loop/run.sh Alice <primary>/.loop/REVIEWER.md
```

Each loop must have its own `LOOP_LOG_DIR`. `run.sh` points `$LOOP_LOG_DIR/current.jsonl` at each new session log. Two loops that share one directory move the link under each other.

Follow a session with the watcher:

```bash
LOOP_LOG_DIR=/tmp/<name>-ralph-sessions uv run .loop/watch.py --agent Ralph --prefix <prefix> --tui
LOOP_LOG_DIR=/tmp/<name>-alice-sessions uv run .loop/watch.py --agent Alice --prefix <prefix> --tui
```

`--prefix` is `bead_prefix` under `[project]` in `.loop/loop.toml`. With it, the watcher matches only that project's bead IDs. Without it, the watcher matches any prefix, can name the wrong bead, and prints a warning. `run.sh` passes the prefix to `watch.py --summary`.

`LOOP_ENGINE` selects the engine for a manual launch. Use `claude` (the default), `codex`, `fw`, `agy` or `freehand` for either role. `claude` and `fw` run Claude Code and support the coder's `/simplify` and reviewer's `/code-review` skills. For `fw`, put the launcher on `PATH` and set `LOOP_MODEL` to an explicit Fireworks model. `codex` runs `codex exec` (and `codex exec review` as reviewer) and uses the CLI's model selection when `LOOP_MODEL` is empty. `agy` runs the [Antigravity CLI](https://antigravity.google/docs/cli/reference) (`agy -p`, passing `--output-format stream-json` for stream logging and `--effort` when `LOOP_EFFORT` is set) and uses its default model when `LOOP_MODEL` is empty. `freehand` runs `freehand -p` with the provider that the model prefix picks, and needs `LOOP_MODEL`. See [Running an agent on Freehand (freehand)](#running-an-agent-on-freehand-freehand). `LOOP_EFFORT` optionally sets reasoning effort (`low`, `medium` or `high`), passed as `--effort` on `claude`/`agy`/`freehand` and `-c model_reasoning_effort=` on `codex`. Before the first headless Codex session, open `codex` once in the primary checkout, trust the project and approve its hooks.

### Agent queues

`layout.sh` puts an agent queue above each loop in the loop tab:

```text
+-------------------+-------------------+
| coder queue       | reviewer queue    |
+-------------------+-------------------+
| coder loop        | reviewer loop     |
+-------------------+-------------------+
```

An agent queue shows the beads assigned to one agent. In progress lists the agent's active beads with their `loop` state labels. Ready next lists the unblocked beads that wait for the agent. Waiting lists the agent's blocked beads and their blockers.

`queue.sh` lives at `skills/dev-env-setup/scripts/queue.sh` in the loop-engineering clone, not in `.loop/`. To run it by hand, start in the project's primary checkout and give the full path to the skill folder:

```bash
cd /path/to/project
/path/to/loop-engineering/skills/dev-env-setup/scripts/queue.sh --watch Ralph
```

Use your coder or reviewer name in place of Ralph. Leave out `--watch` to print the queue once.

### Telegram messages

`run.sh` sends short Telegram messages through `notify.py`, so that the human sees the loop away from the computer. No separate process and no pane poll bd. Before each session, `run.sh` runs `notify.py snapshot`, which records the loop state, the round and the assignee of each bead. After the session, it runs `notify.py report --agent <name>`, which sends one message for each bead that the snapshot assigned to that agent and whose loop state changed. A change that the other agent made at the same time is the other agent's to report. The messages go out in bead ID order:

| Event | Message | Sound |
|---|---|---|
| A bead enters `loop=escalated` or `loop=parked` | A decision message: the bead ID, the title, the last note and a line that asks for a reply | Yes |
| A bead that the agent held ends assigned to the human in `loop=escalated` or `loop=parked` with the same state, for example after a second escalation | The same decision message | Yes |
| A bead enters `loop=blocked` | The bead ID, the title and the last note | Yes |
| A bead enters `loop=merge` | The bead ID, the title and the pull request URL | Yes |
| A bead enters `loop=coding`, `loop=review`, `loop=returned` or `loop=done` | The bead ID, the title and the round | No |
| A session runs longer than `LOOP_SESSION_TIMEOUT` | `<agent> session timed out after <limit> on <bead>` | Yes |
| 3 sessions in a row exit with an error, not counting timeouts | `<agent>: 3 sessions in a row failed, last exit <code>`, once until a session exits 0 | Yes |
| The loop stops, for example after Ctrl-C or a startup error | `<agent> loop stopped (exit <code>)` | Yes |

The last note skips the `Session cost:` notes. Each message starts with the project name and is plain text. A bead gets one message per session at most. A hard kill of `run.sh` sends nothing. If a send fails, `notify.py` tries again after 5 seconds, or after the `retry_after` time that Telegram gives, up to 60 seconds. After the third failed try, it logs one line and drops the message. `notify.py` always exits 0, so a failed message never stops the loop.

`notify.py` reads no replies. `reply.py` reads them, see [Telegram replies](#telegram-replies).

To turn the messages on, do these steps:

1. In Telegram, open a chat with @BotFather, send `/newbot` and follow its questions. BotFather gives a bot token.
2. Send any message to the new bot, so that the bot gets a chat with you.
3. Open `https://api.telegram.org/bot<token>/getUpdates` in a browser, with your token in place of `<token>`. Copy the number at `message.chat.id`. That number is the chat ID.
4. Export `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` in a git-ignored `.envrc` in the primary checkout. If direnv is installed, run `direnv allow` once in the primary checkout, so that `direnv exec` loads the file. Without direnv, export the two variables in the shell that starts herdr.
5. Restart both loops. The startup block of `run.sh` shows `notifications on` when `notify.py check` reaches the bot, and `notifications off` otherwise.

`run.sh` runs `notify.py` with `direnv exec <primary checkout>` when direnv is on `PATH`, so that `.envrc` supplies the variables. Otherwise it runs `uv run .loop/notify.py` with the variables from its own environment. `run.sh` removes every `TELEGRAM_` variable from the environment of the agent sessions. If either variable is not set, `notify.py` sends nothing and prints nothing. The bot token is part of each request URL. `notify.py` never prints the token, a request URL or a raw error. For a dropped message, it logs only the method, the HTTP status and the Telegram error code and description. Do not commit the token, and do not paste it into a bead.

### Telegram replies

A decision message opens the reply box on the phone. Reply to the message with your decision. `reply.py` reads the reply, adds the note `Decision from <human> (Telegram): <text>` to the bead and assigns the bead to an agent:

- If the reply starts with `<coder>:` or `<reviewer>:`, in any case, that agent gets the bead, and the note leaves out the name.
- Otherwise, an escalated bead goes to the coder. A parked bead goes to the reviewer if the reviewer parked it with "Review not run", and to the coder otherwise.

The reader answers each reply with one line, for example `demo lpe-abc: note added, assigned to Ralph.` If the bead no longer waits for a decision, or a message is not a reply to a decision message, the reader changes nothing and says so. A reply to an older decision message of a bead gets the answer `<project> <bead>: this message is out of date; reply to the newest message for this bead.` and changes nothing. It ignores messages from any chat or user other than `TELEGRAM_CHAT_ID`. Replies work only in the private chat with the bot, because `reply.py` accepts a message only when its `from.id` equals `TELEGRAM_CHAT_ID`. Group chats are out of scope. The assignment uses `--if-assignee=<human>`, so it does not take a bead that someone already moved.

One reader serves every repository that uses the same bot, because Telegram lets only one reader confirm the replies of a bot. `notify.py` records each decision message that it sends in `~/.local/state/loop-telegram/sent.jsonl`, and the reader finds each bead and its primary checkout there. `layout.sh` does not start the reader. Start it by hand from the primary checkout of any project that has the harness, with the same two variables:

```bash
direnv exec . uv run .loop/reply.py
```

A lock file stops a second reader: it prints that a reader already runs and exits 1. The reader saves its position in `~/.local/state/loop-telegram/offset`, so a restart does not apply a reply twice. Telegram keeps a reply for 24 hours. If the reader is down for longer, the reply is lost, and you must answer from the terminal. If either variable is not set, the reader prints that replies are off and exits 0. Like `notify.py`, it never prints the token.

### run.sh variables

| Variable | Effect |
|---|---|
| `LOOP_STREAM_LOG=1` | Write each session as JSONL to `$LOOP_LOG_DIR`, with a `current.jsonl` link to the newest log. After each session, also append a cost note to the bead. |
| `LOOP_LOG_DIR` | The log directory. The default is `/tmp/loop-sessions`. Give each agent its own. |
| `LOOP_SHOW_BEAD=1` | Print `bd show` for each in-progress bead between sessions. |
| `LOOP_SESSION_TIMEOUT` | The wall-clock limit per session. The default is `2h`. The value is a whole number with an optional suffix `s`, `m`, `h` or `d`. `0` means no limit. Any other value stops the loop at startup. See [Session time limit](#session-time-limit). |
| `LOOP_KEEP_AWAKE=1` | Run each session under `caffeinate -i`, so that the Mac does not idle-sleep during a session. It is off by default. Without `caffeinate` on `PATH`, the loop prints one warning and runs without it. |
| `LOOP_ENGINE` | `claude` (default), `fw` or `freehand` for either role, or `codex` for the reviewer. |
| `LOOP_MODEL` | The model for each session. A direct `run.sh` launch defaults to `claude-opus-5-5` on `claude` and leaves model selection to the CLI on `codex`. Required on `fw` and `freehand`. |
| `LOOP_OVERLAY` | The overlay file. The default is `project.md` beside the prompt file. `none` turns it off. |
| `LOOP_PRINT_PROMPT=1` | Print the combined prompt and exit. |

Every agent uses the same variables. `LOOP_ENGINE` and `LOOP_REVIEWER_ENGINE` are different variables. `LOOP_ENGINE` is the engine of one `run.sh` process, and `layout.sh` sets it for each loop. `LOOP_CODER_ENGINE` and `LOOP_REVIEWER_ENGINE` are inputs to `bootstrap.sh`, which writes them into `.loop/loop.toml` as `engine` under `[coder]` and `[reviewer]`. `layout.sh` reads them and the two model fields back, and passes each agent's values to its `run.sh` as `LOOP_ENGINE` and `LOOP_MODEL`.

Before lpe-wh5, these variables started with `RALPH_`. `run.sh` and `watch.py` read only the `LOOP_` names. If you set an old name, the loop uses the default value and does not warn you. Rename each old variable that you set:

| Old name | New name |
|---|---|
| `RALPH_STREAM_LOG` | `LOOP_STREAM_LOG` |
| `RALPH_LOG_DIR` | `LOOP_LOG_DIR` |
| `RALPH_SHOW_BEAD` | `LOOP_SHOW_BEAD` |
| `RALPH_SESSION_TIMEOUT` | `LOOP_SESSION_TIMEOUT` |
| `RALPH_KEEP_AWAKE` | `LOOP_KEEP_AWAKE` |
| `RALPH_ENGINE` | `LOOP_ENGINE` |
| `RALPH_MODEL` | `LOOP_MODEL` |
| `RALPH_OVERLAY` | `LOOP_OVERLAY` |
| `RALPH_PRINT_PROMPT` | `LOOP_PRINT_PROMPT` |

The default log directory changed from `/tmp/ralph-sessions` to `/tmp/loop-sessions`. The first line of each session log now has the type `loop.session`. `watch.py` also reads the old type `ralph.session`, so it can replay an old log.

### Startup block

After every startup check passes, and before it polls for beads, `run.sh` prints its configuration once. For example, the reviewer on `fw` in `pr` mode prints this block:

```text
=== Alice (reviewer) ===
harness  cc@fw/glm-fast-latest[1m]
ship     pr, as rbastian
prompt   .loop/REVIEWER.md + .loop/project.md
logs     /tmp/loop-alice
timeout  2h
version  b7e1166 (up to date)
notifications on
```

The rows have these values:

| Row | Value |
|---|---|
| title | The agent name and its role. If the name equals `coder.name` in `.loop/loop.toml`, the role is `coder`. If it equals `reviewer.name`, the role is `reviewer`. Otherwise, the role is `unknown role`. |
| `harness` | The label in the same form as the watcher: `cc/<model>` on `claude`, `codex/<model>` on `codex` (`codex/codex default` with no model), `cc@fw/<model>` on `fw`, and `fh/<model>` on `freehand`. |
| `ship` | `pr, as <GITHUB_ACCOUNT>` in `pr` mode, and `local` in `local` mode. |
| `prompt` | The prompt file and the overlay file. If `LOOP_OVERLAY=none`, the value is `+ no overlay`. |
| `logs` | `LOOP_LOG_DIR`, or `off` without `LOOP_STREAM_LOG`. |
| `timeout` | `LOOP_SESSION_TIMEOUT`, or `none` for `0`. |
| `version` | The short commit from `HARNESS_VERSION`, with `up to date` or the drift text. `unknown` without a stamp. |
| `notifications` | `notifications on` when `notify.py check` reaches the Telegram bot at start, `notifications off` otherwise. See [Telegram messages](#telegram-messages). |

A path inside the primary checkout (`PRIMARY` in the overlay) shows relative to it. Every other path shows in full. The block never shows `GH_TOKEN` or an API key. `LOOP_PRINT_PROMPT=1` prints only the prompt, without the block.

Each session starts with one line that names the agent, the role and the same label:

```text
=== 2026-11-05 14:02:11 === Alice (reviewer) on cc@fw/glm-fast-latest[1m]: session starts ===
```

### GitHub account

In `pr` mode, `run.sh` pins the GitHub account that the agents use. A wrong active `gh` account then cannot open a pull request or post a comment. At start, before the first session, `run.sh` does these steps:

1. It reads `github_account` under `[ship]` from `.loop/loop.toml`. If the value is empty, the check of `loop.toml` stops the loop with the error `ship.github_account: must be set in pr mode`.
2. It gets the token of that account with `gh auth token --user <account>`. If that fails, it stops and tells you to run `gh auth login` for that account.
3. It exports the token as `GH_TOKEN` for every session. `gh` uses it, and so does `git` over HTTPS through the credential helper of `gh`. `run.sh` does not print the token.
4. If `origin` is an SSH URL (`git@<host>:...` or `ssh://git@<host>/...`), it runs `ssh -T git@<host>` once. If the reply does not greet `GITHUB_ACCOUNT`, it stops with an error that shows both account names. An HTTPS `origin` gets no SSH check.

Each failure stops the loop with exit code 1. `run.sh` does not change the SSH or git configuration. In `local` mode, `run.sh` skips all of these steps and calls neither `gh` nor `ssh`.

### Session time limit

`run.sh` starts each session in its own process group (the agent and every process it starts). A watchdog compares the clock with the start time every 5 seconds. When the limit passes, it sends INT to the process group, and KILL 60 seconds later if the group still exists. The loop then prints `<engine> session timed out after <limit>` and starts the next iteration.

The limit counts wall-clock time, including time while the Mac sleeps. If the Mac sleeps during a session, the first check after it wakes stops the session. Set `LOOP_KEEP_AWAKE=1` to keep the Mac awake while a session runs.

### Cost notes

An agent cannot record what its own session cost. The cost arrives in the session's closing event, after the agent exits. So `run.sh` records it. When `LOOP_STREAM_LOG=1` is set, `run.sh` reads the finished log with `watch.py --summary` and appends one note to the bead:

```text
Session cost: Ralph, cc/claude-opus-5-5, $1.84 est., 12m30s wall, 41 turns, 18.2k out, 3.1k think, 412k ctx
```

The second field is the label `<harness>[@<provider>]/<model>`. Its first part is the agent CLI: `cc` for Claude Code, `codex` for Codex and `fh` for Freehand. If the requests go to a provider that is not the CLI's own, the label includes `@<provider>`. For example, `cc@fw/deepseek-flash-latest[1m]` names the `fw` engine on Fireworks. The watcher shows the same label in its header and on the `── session ──` line. Notes written before lpe-6v6.6 show the model alone, for example `claude-opus-5-5`. A tool that reads cost notes must accept both forms.

The dollar figure is Claude Code's API-equivalent estimate, not a bill. Codex on a ChatGPT plan reports tokens and no dollar figure, and the note says so. Antigravity (`agy`) reports tokens and no dollar figure either, so `watch.py` estimates an `agy` session from its token counts and the `google` entries in `loop/prices.json`, for example `$2.43 est. (Google prices of 2026-11-29)`. The `gemini-4-hydrogen` entry prices Gemini 4 Hydrogen at every effort level: an effort suffix on the model ID (`-low`, `-medium`, `-high` or `-xhigh`) is stripped before the lookup. `agy` reports uncached input in `input_tokens` and the cache reads separately in `cache_read_tokens`, so each bills once, the cache reads at `cached_input`, and thinking tokens bill at the output rate. An `agy` session on a model without an entry keeps `no cost reported (Antigravity)`. Freehand reports its own dollar figure in `cost_usd`, so a `freehand` session needs no entry in `loop/prices.json`. A `freehand` session on a model that Freehand has no price for gets `cost unknown (freehand)`. Each session of a bead adds one note: the coder's rounds, the reviewer's rounds and any rebase. The sum of the notes is what the bead cost.

`run.sh` takes the bead from the log: the coder's claim or commit tag, or the reviewer's review note. If the log names no bead, `run.sh` uses the one bead that the agent held when the session started. In these cases `run.sh` prints a warning and writes no note:

- The session did not reach its closing event, for example after a crash or a timeout.
- `run.sh` cannot tell which bead the session worked on.
- `bd` is still locked after three tries.

A missing cost note never stops the loop. The note needs `uv` to run `watch.py`. Agents route on the state dimensions, not on notes, so a cost note never changes what a session does.

### Workload metrics

`metrics.py` reports five measurements for each bead:

- Human time: the sum of the `Human time: <n>m <activity>` notes.
- Lead time: the time from the first `State change: loop → coding` event to the merge.
- Review returns: the number of `Review round <n> failed:` notes.
- Escapes: the number of bug beads with the label `escaped` and a `discovered-from` dependency on the bead.
- Token cost: the sum of the `Session cost:` notes of both agents.

Run it in the primary checkout:

```bash
uv run .loop/metrics.py
```

By default, the table shows the beads with a merged pull request. The `--all` option also shows beads in flight, with blank cells where data is missing. The `--since YYYY-MM-DD` option limits the report to beads merged on or after that date. With `--all`, it leaves out only the beads merged before that date, and it keeps the beads in flight and the beads whose merge state is unknown because `gh` failed. The `--json` option prints the same data as JSON, and `--by-agent` separates the coder's cost from the reviewer's.

The script reads the queue with `bd list --all --json`. It reads each pull request with `gh pr view <n> --json mergedAt`, as the account in `github_account` under `[ship]` in `.loop/loop.toml`. If `gh` fails, the script prints a warning, leaves the lead time blank and continues.

The lead time comes from the merge time of the pull request. A bead with no pull request, as in `local` mode, uses its close time, and the cell has a `*`. A `Session cost:` note with no dollar figure, for example `cost unknown (fw)`, marks the cost with a `+`.

The interactive section of `CLAUDE.md` and `AGENTS.md` defines the two recording conventions. The agent asks the person for the minutes of a refine, troubleshoot or merge, then writes a `Human time:` note. When someone finds a problem in merged work, the agent creates a bug bead. The bead has the label `escaped` and a `discovered-from` dependency on the original bead.

## Running an agent on Fireworks (fw)

`fw` starts one Claude Code process against the Fireworks endpoint. It uses a temporary configuration file for that process. It does not change `~/.claude/settings.json`.

This repository ships `fw` as `tools/fw`. To install it, copy `tools/fw` to `~/.local/bin/fw`:

```bash
mkdir -p ~/.local/bin
cp tools/fw ~/.local/bin/fw
```

Make sure that `~/.local/bin` is on `PATH`. Both `fw` and `claude` must be on `PATH`. Set `FIREWORKS_API_KEY` in the shell that starts the loop.

The launcher also has a Nexus credential fallback. Nexus v0.10.1 does not support `nexus key export --stored-only`. Set `FIREWORKS_API_KEY` instead.

Set `engine` to `fw` under `[coder]` or `[reviewer]` in `.loop/loop.toml`. TOML strings take double quotes.

```toml
[coder]
engine = "fw"
model = "accounts/fireworks/models/kimi-k3p1-pro[1m]"

[reviewer]
engine = "fw"
model = "glm-fast-latest[1m]"
```

Quote a model only on a command line or in an environment assignment, for example `LOOP_REVIEWER_MODEL='glm-fast-latest[1m]'`, because the shell reads `[1m]` as a glob pattern.

At startup, `run.sh` runs `fw --model <model> --check`. A failed check stops the loop before the first session.

The `[1m]` suffix belongs to Claude Code, not to the Fireworks model name. It tells Claude Code that the model has a 1M-token context window. Use it only for a model with at least 1M tokens of context on Fireworks. Kimi K3.1 Pro provides 1,048,576 tokens of context.

Kimi K3.1 Pro has no short alias. Use its full model ID, `accounts/fireworks/models/kimi-k3p1-pro`.

When stream logging is on, the session cost note estimates dollars from `loop/prices.json`. A model without an entry gets `cost unknown (fw)`. To add a price, copy an existing entry in `loop/prices.json`. Use the model ID without `[1m]` as its key. Set `provider` to `fireworks`. Give `input`, `cached_input` and `output` as prices per million tokens. Record the price date in `checked`. The entries for Kimi K3.1 Pro and GLM 5.3 exist from PR #47.

The watcher labels an fw session `cc@fw/<model>`. The fw session logs report 0 tokens on each message. The totals arrive only in the final result event. The watcher header shows `0.0k out` during an fw session.

An fw session cannot use claude.ai connectors. Claude Code prints an `unrecognized_model` warning for a Fireworks model.

The recommended reviewer model is `glm-fast-latest[1m]` (GLM 5.3). In the reviewer trial (`lpe-6v6.5`), it made no protocol errors and missed no blocking finding. Each review cost about $0.45. Its reviews catch fewer non-blocking details than a Claude review.

In the coder trial (`lpe-6v6.7`), `deepseek-flash-latest[1m]` worked. It cost about a quarter of the Opus cost. One session needed 311 small turns.

This repository now runs its coder on Kimi K3.1 Pro, `accounts/fireworks/models/kimi-k3p1-pro[1m]`. That choice is in trial. No measured result is available.

## Running an agent on Freehand (freehand)

[Freehand](https://github.com/microsoft/FreeHand) is a minimal agent harness. It gives the model a short runtime description and one bash tool. The loop runs it with `freehand -p`.

Install it with uv:

```bash
uv tool install freehand-ai
```

Make sure that `freehand` is on `PATH`. Then sign in to the provider of each model that you use:

- For OpenAI models, run `freehand login`.
- For Anthropic models, run `freehand login anthropic`.
- For Gemini models, set `GEMINI_API_KEY` in the shell that starts the loop.

Set `engine` to `freehand` under `[coder]` or `[reviewer]` in `.loop/loop.toml`. `freehand` has no default model, so each agent on `freehand` must have one.

```toml
[coder]
engine = "freehand"
model = "claude-opus-5-5"

[reviewer]
engine = "freehand"
model = "gemini-4-neon"
```

Freehand does not get the provider from the model name, so `run.sh` gets it from the model prefix:

- A `claude-*` model uses the `anthropic` provider.
- A `gpt-*` model, for example `gpt-6.2-sol`, uses the `openai-responses` provider.
- A `gemini-*` model uses the OpenAI-compatible endpoint of Google with `GEMINI_API_KEY`.

A model with another prefix stops the loop at start. A `gemini-*` model without `GEMINI_API_KEY` in the environment also stops the loop at start.

The watcher labels a Freehand session `fh/<model>`. Freehand reports the session cost in `cost_usd` in its result event, so the cost note needs no entry in `loop/prices.json`. If Freehand has no price for the model, the note says `cost unknown (freehand)`.

A Freehand session gets only the prompt from `CODER.md` or `REVIEWER.md`. The loop does not mark the worktree as trusted, so Freehand does not load `CLAUDE.md`, `AGENTS.md` or project skills, and it runs no skills or slash commands. The coder does its Phase 2 review pass itself, and the reviewer uses `freehand-review`, a review method that the prompt writes out step by step. Freehand has no sandbox. The agent runs every bash command with your user's permissions.

## Operations

### Stop and restart

Stop both the shell loop and its headless session before restarting. Ctrl-C on a loop sends INT to its session's process group, and KILL 10 seconds later. A session runs in its own process group, so it can outlive a closed terminal tab or a killed `run.sh`. Checkpoint commits, saved files and bead notes provide recovery state for the next session.

1. Press Ctrl-C in each loop pane to stop the shell loop. Make sure that the loop stops instead of starting another session.
2. From another terminal, list candidate agent processes:

   ```bash
   pgrep -fl '.loop/run.sh|.loop/run.py|claude|codex'
   ```

3. Identify each old session by its working directory and parent process. Replace `12345` with a candidate process ID:

   ```bash
   lsof -a -p 12345 -d cwd
   ps -p 12345 -o pid,ppid,pgid,command
   pgrep -P 12345
   ```

   Match the directory to the coder or reviewer worktree in `.loop/loop.toml`. If necessary, inspect the parent process. Record the child process IDs and inspect their children too before stopping the session. The list can include unrelated interactive sessions or agents from other projects.
4. Stop only the identified old session and any remaining child processes. For each identified process, replace `12345` with its process ID:

   ```bash
   kill -TERM 12345
   ```

5. Repeat the process checks. Make sure that no shell loop, agent session or child process from the old loops remains before restarting. Do not stop unrelated sessions.

For a restart with `layout.sh`, close the project's loop tab, both watcher panes and the Beads pane. `layout.sh` refuses to start while that tab or those panes exist, and while a `run.sh` loop of the project runs on this computer, in any terminal. It prints the PID of each such loop. It does not find loops on another computer. From a Herdr or Rex pane that fills its tab, run the setup skill's layout script:

```bash
/path/to/loop-engineering/skills/dev-env-setup/scripts/layout.sh /path/to/project
```

The script picks the terminal manager from the environment: `HERDR_ENV=1` selects Herdr, and a non-empty `REX_BLOCK` selects Rex. Herdr wins when both are set. Outside both, it opens nothing and prints one block for each terminal, with a `cd` line and the command, in the order to start them. Paste each block into a new terminal. The script reads names, paths, engines and models from `.loop/loop.toml`. The environment variables `CODER_ENGINE`, `CODER_MODEL`, `REVIEWER_ENGINE` and `REVIEWER_MODEL` override them for one start. For a manual restart, use the commands under [Running](#running) from each agent's worktree. In-progress beads take priority over new work.

### Session logs

The setup layout writes logs to `/tmp/<project>-<coder>-sessions` and `/tmp/<project>-<reviewer>-sessions`, with lowercase agent names. Each directory contains session JSONL files and a `current.jsonl` link to the latest session. These temporary files are not a durable archive.

Use the watcher commands under [Running](#running) for a live view. To read an older log, run:

```bash
uv run .loop/watch.py --agent Ralph --prefix <prefix> --file /path/to/session.jsonl --replay
```

Use your configured agent name in place of `Ralph`.

### Update an installed harness

`bootstrap.sh` keeps the files that `.loop/` already holds, so a rerun does not install newer copies of the runner, the watcher or the prompts. `update.sh` in the setup skill does the update. It copies each file that `loop/harness-files` in your loop-engineering clone lists from `loop/` into `.loop/`. A file that is new in the list gets installed. It changes `.loop/project.md` only to migrate it (see [Migrate an old project.md](#migrate-an-old-projectmd)), and it commits nothing.

Git tracks only `.loop/project.md`, the shared prose. Two lines in the project's `.gitignore`, under the comment `# Installed loop harness; only project.md is shared`, ignore the rest of `.loop/`: the installed copies, `HARNESS_VERSION` and `loop.toml`:

```gitignore
.loop/*
!.loop/project.md
```

`bootstrap.sh` adds the lines to `.gitignore`. `update.sh` adds them when `.gitignore` lacks them, and runs `git rm --cached` on each tracked file in `.loop/` except `project.md`. The files stay on disk. `update.sh` prints each file that it untracked and the command that commits the change. A later run that changes nothing in git prints nothing about git.

The version stamp `.loop/HARNESS_VERSION` tells `update.sh` which version is installed. The stamp has two lines: `commit=`, the full SHA of the clone's HEAD, and `clone=`, the absolute path of the clone. `bootstrap.sh` and `update.sh` write it. If `loop/` in the clone contains uncommitted changes, `bootstrap.sh` adds the line `dirty=1` and prints a warning.

When the clone has newer commits on `loop/` than the stamp, `layout.sh` prints one line. Only a commit to a file that `.loop/harness-files` lists, to `loop/interactive.template.md` or under `skills/review-bead/`, counts. If `.loop/harness-files` is missing, every commit under `loop/` or `skills/review-bead/` counts, and `update.sh` installs the list:

```text
harness is 3 commits behind loop-engineering; run update.sh
```

`run.sh` prints the same text once at start, in the `version` row of its [startup block](#startup-block). The text is only a warning and never stops a loop. If the stamp is missing, the `version` row shows `unknown`. If the clone path does not exist or the clone does not have the stamped commit, the row shows only the short commit.

To update a project, do these steps:

1. Stop both loops and their sessions with the procedure under [Stop and restart](#stop-and-restart).
2. In the primary checkout, start a branch for the update in `pr` mode. In `local` mode, stay on `main`.
3. Run the update:

   ```bash
   /path/to/loop-engineering/skills/dev-env-setup/scripts/update.sh /path/to/project
   ```

   `update.sh` finds the clone from its own location, like `bootstrap.sh`. Set `LOOP_HOME` to use another clone.
4. Read the diff that `update.sh` prints. Make sure that neither combined prompt contains unresolved `{{...}}` placeholders: run `LOOP_PRINT_PROMPT=1 .loop/run.sh <agent> .loop/CODER.md`, and the same for `.loop/REVIEWER.md`.
5. Commit only when a tracked file changed: `.gitignore`, `.loop/project.md`, `CLAUDE.md`, `AGENTS.md`, `.claude/skills/review-bead/SKILL.md` or `.claude/agents/cold-reader.md`. `update.sh` lists them and prints the next steps. In `pr` mode, open a pull request, merge it, and pull `main` in the primary checkout.
6. Only after such a commit, reset each worktree to `main`. The coder's worktree is on the branch `loop`, so run `git reset --hard origin/main` there in `pr` mode, or `git reset --hard main` in `local` mode.
7. Restart the loops and the watchers.

When no tracked file changed, `update.sh` prints `update.sh changed no tracked file. Restart the loops and the watchers.`, and steps 2, 5 and 6 are not needed. The loops and the watchers read `.loop/` in the primary checkout, never in a worktree.

Apart from the migration, `update.sh` runs every check before it changes a file. If a check fails, it prints every failure, changes nothing more and exits 1. It checks these conditions:

- A loop of the project runs: a `run.sh` process whose arguments name the project's `.loop/` or `ralph/`, or whose working directory is one of the project's worktrees. `update.sh` never stops a process.
- The install has an old `PROMPT.md` or `ALICE.md`. Migrate them by hand.
- `loop/` in the clone contains uncommitted changes. Commit or stash them in the clone first.
- `.loop/loop.toml` is missing or fails `config.py check`. `update.sh` prints the error of each key path.
- An installed file differs from the same file at the stamped commit: a local edit. `update.sh` prints each diff. Move the edit into `loop/` in the clone, or run `update.sh --force` to overwrite it.
- The stamp is missing, says `dirty=1`, or names a commit that the clone does not have. Then `update.sh` cannot tell a local edit from an old version, so it prints each file's diff against the clone's current version. `--force` overwrites them.
- `CLAUDE.md` or `AGENTS.md` has a BEGIN marker of the interactive section with no END marker after it.

`--force` skips only the local-edit check. All other checks still run.

`update.sh` also refreshes the interactive section of `CLAUDE.md` and `AGENTS.md`. It fills `interactive.template.md` with the names in `.loop/loop.toml` and replaces the text between the `<!-- BEGIN LOOP INTERACTIVE -->` and `<!-- END LOOP INTERACTIVE -->` markers. A file without the section gets one, in the same place that `bootstrap.sh` puts it. Text outside the markers does not change.

`update.sh` also replaces `.claude/skills/review-bead/SKILL.md` and `.claude/agents/cold-reader.md` with the clone's `skills/review-bead/`, and writes the agent's `model` line from `.loop/loop.toml`. See [Review a bead before assignment](#review-a-bead-before-assignment).

### Move routing state from notes to bd state

Before lpe-0y3, the agents routed on the last marker in the bead notes. The human queues were the labels `merge`, `accept` and `escalated`. The new prompts route only on the `loop` and `round` dimensions, and they have no fallback to note markers. Before you restart the loops on the new prompts, set the state of each bead that is in flight:

1. Stop both loops and their sessions with the procedure under [Stop and restart](#stop-and-restart).
2. List the in-flight beads: `bd list --status=in_progress`, and the beads with the old labels: `bd list --label merge`, `bd list --label accept` and `bd list --label escalated`.
3. For each bead, read its last note marker and set `loop` from the table under [Routing state](#routing-state). For example, "Returned to Ralph after review round 1" becomes `loop=returned`, and "Review passed, awaiting merge" becomes `loop=merge-wait`.
4. For each bead that the reviewer saw, set `round` to the number in its newest "Review round <n> started" note: `bd set-state <id> round=<n>`.
5. Replace each old label with its state: run `bd set-state <id> loop=<value>`, then `bd label remove <id> <old label>`.
6. Update the installed prompts as in [Update an installed harness](#update-an-installed-harness), then restart the loops.

### Move an install from ralph/ to .loop/

Before lpe-wh5, `bootstrap.sh` installed the harness into `ralph/`. It now installs into `.loop/`. If a project has `ralph/` and no `.loop/`, `update.sh` moves the install and then updates it in the same run:

1. It runs every check from [Update an installed harness](#update-an-installed-harness) against `ralph/`. If a check fails, it stops before the move.
2. It moves the folder to `.loop/`. Git keeps tracking only `project.md`, as `.loop/project.md`, and the rest of `ralph/` leaves the index.
3. It changes each `ralph/` path in `.loop/project.md` to `.loop/`.
4. It prints each line outside the interactive section of `CLAUDE.md` and `AGENTS.md` that still names `ralph/`. Change those lines by hand. The interactive section itself gets the new text.
5. It prints the `RALPH_` to `LOOP_` renames from the table under [run.sh variables](#runsh-variables). Rename each variable that your shell or herdr setup sets.
6. It does the update.

Then exclude `.loop` from ruff, as in step 3 of [Install in a project](#install-in-a-project). Commit the change as in the update steps.

## Rules of engagement

- The coder implements and the reviewer reviews. In `pr` mode the human approves and merges. In `local` mode the reviewer merges and the human accepts.
- The reviewer's default method always runs on every branch: the `/code-review` skill at high effort on `claude`, `codex exec review` on `codex`, or `freehand-review` on `freehand`. The Project section only adds checks to it. The `Review summary:` note gives the number of findings that the default method returned.
- The reviewer checks each acceptance criterion itself. A coder's note alone is not evidence. Before the `Review summary:` note, the reviewer writes one `Acceptance evidence:` note, with one entry per criterion. Each entry is verified, trusted or not verified. A verified entry names the test, command or line that supports it. If the reviewer cannot repeat the check, a trusted entry names the coder's note that reports the result. A criterion that is not verified is a blocking finding. In `pr` mode the pull request comment carries the same list as a table, one row per criterion.
- The coder reads the acceptance criteria with the description and the design. For each criterion that it checks by a means the reviewer cannot repeat, it writes an "Acceptance <k>:" note with what it ran and the result. The reviewer names that note in a trusted entry.
- A test is required where the project has a test harness for the changed file. The Project section names the files that no test covers. For those files, the coder records a manual check in an "Acceptance <k>:" note, and the reviewer applies the Project section's review checks and does not raise "new behaviour with no test".
- At handoff the coder writes one "Departure:" note for each departure from the bead, with its reason. It can also write one "Note for <reviewer>:" note, for another fact that the diff cannot give: a criterion that was hard to check, or a risk. It is not a summary. The reviewer judges each note on its merits. A departure with no note is blocking. A departure with an unsound reason is blocking. A routine departure with a sound reason passes in `pr` mode, named first under `### Departures from the design` in the comment and in the `Review summary:` note. In `local` mode the reviewer does not merge it. It escalates the bead to the human without a bounce and writes no "Review round <n> failed:" note.
- A choice is material when it makes a change that the bead does not ask for to behavior that a user sees, to a public interface, a command line or a stored or shared format, to the dependencies, to the loop's states or note markers, or to security, spending or access. Every other choice is routine, also a detail of a change that the bead asks for. The human settles material choices. The agent that does the work settles routine choices with the simplest option that fits the bead. The coder never parks for a routine choice, and writes a "Decision: <choice> because <reason>" note for each one that a reader of the diff could question. When the bead leaves a material choice open, the coder parks it with a "Spec change proposed: <change> because <evidence>" note as the newest note, so that the human can answer yes or no. The reviewer blocks a material choice that the bead does not settle and that the human did not approve, in both ship modes.
- If a rebase conflicts, the coder resolves the conflicts, runs the gate, writes a "Rebase conflicts resolved: <files>" note and hands the bead back as `rebased`. If a conflict needs a design decision, the coder aborts the rebase and parks the bead.
- If the reviewer finds a blocking problem, it returns the bead to the coder once. After a second failed round, it escalates the bead to the human.
- The human has these queues. Each queue is a `loop` state label, and `bd list --label <label>` lists it. The `loop:accept` beads are closed, so list that queue with `bd list --label loop:accept --status=closed`:
  - `loop:merge` (`pr` mode): reviewed pull requests that wait for approval and merge. After the merge, run `bd close <id>` and `bd set-state <id> loop=done`.
  - `loop:accept` (`local` mode): merged work that waits for acceptance. If you are satisfied, run `bd set-state <id> loop=done`. Otherwise, reopen the bead.
  - `loop:escalated`: unmerged work where the coder and the reviewer disagree. Read the findings and disputes, add a note with your decision, and assign the bead back to the coder. To let the reviewer judge the findings by your decision, start the note with `Decision from <human>` and assign the bead to the reviewer.
  - `loop:parked`: work that the coder cannot continue, for example a gate that fails twice, a failed push, an unclear design or a proposed spec change. Read the coder's note, fix the cause or add a note, and assign the bead back to the coder. For a "Spec change proposed:" note, add a note that approves or rejects the proposal. If its default review method cannot run, the reviewer also parks a bead. For a `Review not run:` note, fix the cause and assign the bead back to the reviewer.
  - `broken-main`: a bug bead that says `main` fails the gate. The coder files it or reuses an open one. The coder assigns it to the human and makes its own bead depend on it. The coder sets `loop=blocked` and puts its bead back to `open`. A bead with an open dependency is not ready, so the coder sleeps. When the human fixes `main` and closes the bug bead, each blocked bead becomes ready again.
- The rule for closing a bead is that its code must be on `main`. A dependent bead becomes ready only after its blocker closes. In `pr` mode, the human closes the bead after the merge. In `local` mode, the reviewer closes it at the merge.
- The primary checkout belongs to the human. In `pr` mode no agent runs commands in it. In `local` mode, the reviewer first makes sure that it is on `main` with no modified or staged tracked files. Then the reviewer merges there. If it is not, the reviewer sets `loop=merge-wait` and keeps the bead. The next reviewer session writes a "Review round <n> resumed for merge" note, runs the gate again and merges. `run.sh` waits for a clean primary before it starts the next reviewer session, and prints `primary checkout busy: <reason>; waiting to start <reviewer>`.
- Bead notes are an append-only log for humans. The `loop` and `round` state tells where the bead stands. Use `bd note`, not `bd update --notes`, on a live bead. In `pr` mode the pull request comments copy the review, but the bead notes stay the record.
- Assign a bead to the coder only after the spec ritual: "Read bead `<id>`. Settle the routine questions about the spec yourself, and write each one into the design as "Decision by the agent: <choice> because <reason>". Ask me the material questions together, each with a recommendation. Then update the bead's design field with the final spec." The reviewer reviews against the same design field.
- The loop runs headless with `--dangerously-skip-permissions`. Keep beads small. In `local` mode, the reviewer and the gate are the only checks before `main`.

## Add an agent

`run.sh` knows nothing about the roles. The agent name is the assignee filter, and `run.sh` exports it as `BEADS_ACTOR` so that `bd update --claim` works. A new agent needs these parts:

1. A role prompt in this folder, for example `TESTER.md`. Keep it to the loop protocol. Refer to agents by the names in the Roles and paths block, never by a fixed name.
2. A name and a worktree path in `loop.toml`. `config.py` knows only `[coder]` and `[reviewer]`, so add a table for the new role to its schema first.
3. A handoff in and a handoff out. Decide which agent assigns beads to the new one. Then decide which agent gets each bead after the new one finishes. Write both handoffs into the prompts as a `bd note` and a `bd update <id> --assignee=<Name>`.
4. Its own worktree. An agent that reads or changes code needs one, and two agents must never share a worktree.
5. Its own `LOOP_LOG_DIR`, and a watcher started with `--agent <Name>`.

`watch.py` finds the current bead from a claim, a commit tag or the reviewer's `Review round <n> started`, `restarted` or `resumed` note. If the new agent does none of these, add its first status note to `watch.py`. The `dev-env-setup` scripts start only the coder and the reviewer. Add the new role to `bootstrap.sh` (the files it copies), `worktrees.sh` and `layout.sh`.

## Tests

```bash
cd loop
uv run --python 3.13 --with pytest --with rich pytest -q tests
```
