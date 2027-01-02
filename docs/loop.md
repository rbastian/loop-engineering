# loop

This guide covers the multi-agent loop that the `loop` command runs. Each agent is a headless session that `loop run` starts again and again. Each agent works only on the beads that are assigned to it. To hand a bead to the next agent, an agent changes the assignee.

The loop has three roles: CODER, REVIEWER and HUMAN. The coder and the reviewer are agents. The coder implements and the reviewer reviews. The human specs, merges and settles escalations. Each project gives the names for all three roles in `.loop/loop.toml`. The default agent names are Ralph for the coder and Alice for the reviewer.

- The coder implements one bead per session in its own git worktree, on the home branch `loop`.
- The reviewer reads the coder's branch in its own worktree, on a detached HEAD.
- The coder opens a pull request, and the human approves and merges it after the review passes.

You write the spec interactively, and the agents implement it headlessly. Each session starts fresh and reads its bead, prompts, project configuration and repository. Beads records task progress and handoffs between sessions.

## Pull requests

Pull requests are the only workflow.

1. The coder pushes the branch to `origin` and opens a pull request against `main`.
2. The reviewer reviews the branch and posts the result as a pull request comment.
3. If the review passes, the reviewer sets `loop=merge` and assigns the bead to the human.
4. The human approves and merges the pull request, then runs `bd close <id>` and `bd set-state <id> loop=done`.

The reviewer comments but does not approve. The agents act as the GitHub account in `github_account` under `[ship]` in `.loop/loop.toml`, usually the human's own account. GitHub does not let an account approve its own pull request. Any CI on the pull request runs in addition to the gate.

`.loop/project.md` also holds the one list of the remote actions that each role can do, under "Remote actions". An action that is not on the list is not allowed.

### Pull request text

The coder's pull request description and the reviewer's pull request comments are Markdown. Each agent passes the text with `--body-file -` and a quoted heredoc (`<<'EOF'`). The shell expands nothing inside a quoted heredoc, so backticks, `$` and quotes reach GitHub unchanged. The agent types the bead ID, the round and the sha into the text itself. The bead notes stay plain text with the same markers, because the routing, the watchers and `loop run` read them.

When it opens the pull request, the coder writes the description once. It has a bead line, a summary, one bullet per changed file or area, and one checklist line per acceptance criterion:

```markdown
Bead: lpe-415

## Summary

The PR description and the review comments are structured Markdown. Each body goes through a quoted heredoc.

## Changes

- `src/loop/data/CODER.md`: step 13 opens the PR with `--body-file -`.
- `src/loop/data/REVIEWER.md`: each `gh pr comment` uses the headed layout.

## Acceptance criteria

- [x] 1. The PR body uses a quoted heredoc (`test_the_coder_opens_the_pr_with_a_body_file_heredoc`)
- [ ] 2. A live PR shows the layout (not checked: no network in the test run)
```

The reviewer posts one comment for each pass, round 1 fail and escalation. The heading names the outcome and the round: `passed`, `changes needed` or `escalated to <human>`. A short block gives the method, the finding counts and the gate result. Then come `### Blocking findings` (a numbered list, left out on a pass), `### Departures from the design` (only on a pass, one bullet for each "Departure:" note of the coder, and left out when there is no departure), `### Decisions` (only on a pass, one bullet for each "Decision:" note of the coder), `### Checked`, `### Non-blocking findings` and `### Acceptance evidence` as a table:

```markdown
## Review by Alice: changes needed (round 1)

/code-review: 3 findings (1 blocking). Gate: passed on `a1b2c3d`, 343 tests.

### Blocking findings

1. `src/loop/data/REVIEWER.md`: the escalation comment still uses `--body "..."`.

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

The notes stay the human-readable log, with the same markers as before, for example "Returned to Ralph after review round 1". `loop watch` and the human read them. No agent routes on them.

This table is the one source for the `loop` values. `CODER.md` and `REVIEWER.md` must agree with it. If they do not, `tests/test_routing_state.py` fails.

| `loop` value | Set by | When | Assignee after | Status |
|---|---|---|---|---|
| `coding` | coder | The coder sets it at claim (Phase 1 step 3). When the coder resumes a bead in state `parked`, `escalated` or `blocked`, the coder also sets it. A bead in state `returned` or `rebase` keeps that state until the handoff at step 14. | coder | `in_progress` |
| `review` | coder | At handoff (step 14) after new work or after it addresses review findings | reviewer | `in_progress` |
| `rebased` | coder | At handoff after a rebase only, with any conflicts that the coder resolved in it | reviewer | `in_progress` |
| `reviewing` | reviewer | A review round started (Phase 1 step 1), after the reviewer sets the round | reviewer | `in_progress` |
| `returned` | reviewer | Round 1 failed | coder | `in_progress` |
| `rebase` | reviewer | Pull request `CONFLICTING` | coder | `in_progress` |
| `merge` | reviewer | Review passed | human | `in_progress` |
| `escalated` | reviewer | Round 2 or later failed, or the gate fails or a blocking finding remains after a decision from the human | human | `in_progress` |
| `parked` | coder or reviewer | The coder: gate fails twice at step 12, push or `gh` fails at step 13, no code written at step 10, a proposed spec change (a "Spec change proposed:" note), design unclear, or a rebase conflict that needs a design decision. The reviewer: Review not run, because its default review method cannot run. | human | If a branch with work exists, use `in_progress`. Otherwise, use `open` with the branch deleted. |
| `blocked` | coder | Gate fails on `main` (broken main), beside the dependency on the `broken-main` bug bead | coder | `open` |
| `done` | human, or coder in recovery | After the merge and `bd close`. In one recovery case the coder sets it: its Phase 0 finds the pull request already merged. | unchanged | `closed` |

The `round` dimension follows these rules:

1. When the reviewer takes a bead in state `review`, it sets `round=<n>` with n = round + 1, then sets `loop=reviewing`. It writes the "Review round <n> started" note.
2. When the reviewer takes a bead in state `rebased`, it keeps the round. It writes a "Review round <n> resumed after rebase" note. If the rebased diff differs from the reviewed diff, for example where a "Rebase conflicts resolved:" note says that the coder resolved conflicts, it reads only the parts that differ. A blocking problem there takes the normal fail path of the current round. It runs the gate again and goes to the outcome. It writes no new "started" note.
3. A failed round 1 sets `loop=returned`. A failed round 2 or later sets `loop=escalated`.
4. When the coder resumes a bead from `escalated`, it sets `round=0`, so that the next review is round 1 with one bounce available. No other resume resets the round.
5. When the reviewer resumes a bead from `parked`, it keeps the round, because the round did not run. It writes a "Review round <n> restarted" note instead of a new "started" note. A bead in state `reviewing` at the start of a reviewer session had a round that ended before an outcome, for example in a crash. The reviewer resumes it the same way. A crash between the two `bd set-state` commands of the round start still adds a round.
6. When the reviewer resumes a bead from `escalated`, it keeps the round. It writes a "Review round <n> resumed after decision from <human>" note. If the branch did not change, it runs only the gate and judges the findings of the escalated round by the decision. If the branch changed, it runs a full round with the same number. If the decision asks for code changes, it assigns the bead to the coder and leaves `loop=escalated`.

A parked or escalated bead goes to the human, so `loop run` does not wake the coder for it. To resume it, run `loop resume` in the project with your decision:

```bash
loop resume <id> --to coder --note "<what the coder should do>"
```

`loop resume` writes a note that starts with `Decision from <human>` and assigns the bead to the agent. It runs bd as the human, with `BEADS_ACTOR` set to `human` under `[project]` in `.loop/loop.toml`. It does not change the state. The coder reads your newest note, sets `loop=coding` and continues. A parked bead with status `open` becomes ready and goes through Phase 1, which reuses an existing `feat/` branch.

To give an escalated bead to the reviewer instead, run `loop resume <id> --to reviewer --note "<your decision>"`. The reviewer judges the findings of the escalated round by your decision (round rule 6).

If its default review method cannot run, the reviewer parks a bead with a "Review not run: <error>" note. Fix the cause, then run `loop resume <id> --to reviewer --note "<what you fixed>"`. The reviewer runs the same round again.

## Files

The `loop` package lives in `src/loop/`. `uv tool install` puts the `loop` command on `PATH`.

| File | Purpose |
|---|---|
| `cli.py` | The `loop` command. It dispatches to the subcommands `config`, `init`, `layout`, `queue`, `resume`, `run` and `watch`. |
| `run.py` | `loop run <coder\|reviewer>`: the loop. It polls beads for work assigned to one agent name and starts one headless session per iteration. |
| `engines.py` | The engine adapter: it resolves the engine and the model of a role, checks the prerequisites of `fw` and `freehand`, builds the agent command of a session, and finds the review method of each engine in a session log. |
| `init.py` | `loop init`: sets up a project and creates both worktrees. See [Install in a project](#install-in-a-project). |
| `layout.py` | `loop layout`: opens both loops, both queues, both watchers and the Beads list in Rex, or prints their commands. |
| `queue.py` | `loop queue <agent>`: one agent's in-progress, ready and blocked beads. |
| `resume.py` | `loop resume`: hands a parked or escalated bead back to an agent with a decision. |
| `config.py` | `loop config`: the one reader of `.loop/loop.toml`, the local configuration. It checks the file and prints its values. See [Configuration](#configuration). |
| `watch.py` | `loop watch`: the watcher. It shows a live session log as one line per tool call. |
| `watcher/` | The watcher's package: one reporter per harness in `reporters/`, the shared events, the fold and the session in `core.py`, the screen in `render.py` and the cost note in `summary.py`. See [Adding a harness to the watcher](#adding-a-harness-to-the-watcher). |
| `resources.py` | Reads the data files bundled in `data/`. |
| `data/CODER.md` | The coder's prompt: the loop protocol for the coder role. |
| `data/REVIEWER.md` | The reviewer's prompt: the loop protocol for the reviewer role. |
| `data/project.template.md` | The template for `.loop/project.md`, the project overlay. It holds prose only. |
| `data/interactive.template.md` | The template for the interactive section of `CLAUDE.md` and `AGENTS.md`. The section tells an interactive agent to orient a new person, to refine and assign beads, and not to implement them. |
| `data/prices.json` | The per-million-token prices that the watcher uses to estimate the cost of an engine that reports no trusted figure, for example fw and agy. |
| `data/review-bead/` | The review-bead skill and its cold-reader agent, the same bytes as `skills/review-bead/`. `loop init` installs them into the project's `.claude/`. See [Review a bead before assignment](#review-a-bead-before-assignment). |

The tests are in `tests/` at the top of the repository.

## The project overlay

The agent prompts hold only the loop protocol. They contain no facts about a project. At the start of every session, `loop run` builds each prompt from three parts, in this order:

1. The role prompt. `loop run` uses `--prompt <file>` when you give it. Otherwise it uses `.loop/CODER.md` or `.loop/REVIEWER.md` in the primary checkout when that file exists, a local override. Otherwise it uses the prompt bundled in the package.
2. `project.md`, the overlay. It is prose that the whole team shares: what the project is, the meaning of each role, the pull request workflow and the remote actions, the tech stack, the gate, the external services and the extra review checks.
3. The "Roles and paths" block that `loop config roles` prints from `.loop/loop.toml`. It gives the values of the twelve names, for example `CODER`, `GITHUB_ACCOUNT` and `CODER_WORKTREE`. The block comes last, so it stays in the Project section that the role prompts name.

`project.md` holds no values. Either role can run on `claude`, `codex`, `fw`, `agy` or `freehand`. See [Configuration](#configuration) for the values.

To rename an agent, change its `name` in `loop.toml` and restart its loop with the new name. Then assign each open bead of the old name to the new name. Worktree and log paths do not need to follow the name.

These variables control the overlay:

- `LOOP_OVERLAY` points `loop run` at another overlay file.
- `LOOP_OVERLAY=none` runs the prompt with no overlay.
- `LOOP_PRINT_PROMPT=1` prints the combined prompt, with the Roles and paths block, and exits. Use it to check an overlay.

## Configuration

`.loop/loop.toml` is the local configuration of the loop. It holds the facts that differ between machines: the paths, the agent names, the engines, the models and the GitHub account. `loop.config` is the one module that reads it. `loop run`, `loop layout`, `loop init` and `loop resume` call its `load` function, and `loop config` prints its values. Each of them checks the file first. If the file is not valid, the command prints the error of each key path and stops before any loop, pane or worktree starts.

The schema:

```toml
[project]
primary = "/path/to/project"        # required
bead_prefix = "lpe"                 # required
human = "Rob Bastian"               # required: the bd assignee for the human's queues
harness_version = ""                # default "": the loop version that uvx pins

[ship]
github_account = "rbastian"         # required: the GitHub account that the agents use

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

Every path must be absolute. `loop config check` reports an error for each of these problems:

- An unknown table or key, or a missing required key.
- An engine outside its allowed values.
- A value that is not a string, or a value that contains `{{`.
- A `harness_version` that contains whitespace.
- Engine `fw` or `freehand` with an empty model.
- A relative path.
- An empty `bead_prefix`, `human`, `github_account` or agent `name`, or one that holds only whitespace.
- The same name for the coder and the reviewer.
- The same path twice among `primary` and the two `worktree` values. A trailing slash does not make two paths differ.
- A TOML syntax error, with its line number.

Each error names the key path, for example `loop.toml: coder.engine: must be claude, codex, fw, agy or freehand (got: gemini)`. One run prints every error, not only the first.

The subcommands:

- `loop config check` exits 0 and prints nothing if the file is valid. Otherwise it prints the errors and exits 1.
- `loop config get <table.key>` prints one value, with its default applied. An unknown key exits 1.
- `loop config export` prints one shell assignment per line, for `eval` in bash 3.2. The names are `PRIMARY`, `BEAD_PREFIX`, `HUMAN`, `GITHUB_ACCOUNT`, `CODER`, `CODER_ENGINE`, `CODER_MODEL`, `CODER_WORKTREE`, `REVIEWER`, `REVIEWER_ENGINE`, `REVIEWER_MODEL` and `REVIEWER_WORKTREE`. Each value is in single quotes.
- `loop config roles` prints a `## Roles and paths` heading and one bash code block with the same names and unquoted values. `loop run` adds this block to each prompt.

Each subcommand checks the file first and exits 1 if the file is not valid. By default, `loop config` reads `.loop/loop.toml` of the primary checkout, which it finds with git from the current directory, also from a worktree. `--file <path>` reads another file. A Python script can call `loop.config.load(path)`, which returns the values with defaults applied or raises `ConfigError`. The `errors` attribute of `ConfigError` holds the list of error lines.

`loop init` writes `loop.toml` from its flags, and it keeps an existing file. To change a value, edit `loop.toml` and restart the loops.

## Install in a project

Install the `loop` command once per machine:

```bash
uv tool install git+https://github.com/rbastian/loop-engineering
```

To pin a project to one version instead, set `harness_version` under `[project]` in `.loop/loop.toml`, or pass `--harness-version <version>` to `loop init`. `loop layout` then starts every pane with `uvx --from git+https://github.com/rbastian/loop-engineering@<version> loop ...`. `LOOP_REPO_URL` names another repository. Without a version, every pane runs the `loop` command on `PATH`.

The `dev-env-setup` skill in `skills/dev-env-setup` does the setup with you. See the root README for how to install it. To set up a project by hand, follow these steps:

1. Make sure that the repository has an `origin` remote, that `main` is on it, and that `gh` is authenticated.
2. Run `loop init` in the primary checkout:

   ```bash
   loop init --prefix <prefix> --github-account <account> --human "<your bd name>"
   ```

   The flags `--coder`, `--reviewer`, `--coder-engine`, `--coder-model`, `--reviewer-engine` and `--reviewer-model` set the agents. `loop init` runs `bd init`, `bd setup claude` and `bd setup codex`. It writes `.loop/loop.toml`, `.loop/project.md` from the template, the `.gitignore` rules that keep `.loop/` local except `project.md`, the interactive section of `CLAUDE.md` and `AGENTS.md` between the `<!-- BEGIN LOOP INTERACTIVE -->` and `<!-- END LOOP INTERACTIVE -->` markers, and the review-bead skill in `.claude/`. Then it commits those files, pushes `main` and creates both worktrees: the coder's on the branch `loop`, the reviewer's detached at `main`. `--no-push` skips the push, and `--no-worktrees` skips the commit, the push and the worktrees.
3. Fill every `{{...}}` placeholder in `.loop/project.md`, including the gate and `## How to verify`. Commit it.
4. Check each combined prompt: `LOOP_PRINT_PROMPT=1 loop run coder` and `LOOP_PRINT_PROMPT=1 loop run reviewer`. Neither may contain an unresolved `{{...}}`.
5. Start the loops with `loop layout`. See [Running](#running).

`loop init` copies no harness code into `.loop/`. The prompts, the watcher and the prices come from the installed package. `loop init` is stack-agnostic: it sets up no package, test or lint tool. The gate in `.loop/project.md` names the project's own checks.

When `.loop/loop.toml` exists, its values win over the flags, so a re-run with no flags does the same setup again. `--update-interactive` replaces an existing interactive section.

## Review a bead before assignment

Use the review-bead skill after a bead has a design and acceptance criteria, and before you assign it to the coder. In an interactive Claude Code session in the project, run `/review-bead <id>`, or ask the agent to review the bead for readiness. The skill starts the cold-reader agent, a fresh agent that reads the bead as the coder would and does not see the conversation. It then checks the bead against a checklist, settles the routine design questions itself, asks you the material ones, writes the answers into the bead and adds a `Readiness review` note. It assigns the bead to the coder only after you agree that the bead is ready.

The cold reader runs on the coder's model when `coder.engine` is `claude`. For a coder on another engine, it runs on the session's model, and the note says that the cold read ran on a different model. After you change `coder.engine` or `coder.model` in `.loop/loop.toml`, run `loop init --no-worktrees` again to rewrite the agent's `model` line.

The cold reader also proposes up to five candidate properties for each bead. A candidate property is a rule that must hold for all inputs of a kind, and a property test generates the inputs and searches for one that breaks it. The skill accepts or rejects each candidate that restates the bead, and asks you about a material one that adds new behavior. An accepted candidate becomes an acceptance criterion that ends with "Prove it with a property test.", and the coder may not narrow its inputs to make the test pass. For example:

- Good: "For any valid loop.toml and any set of names in it that are empty or only whitespace, loop config check reports exactly those names. Prove it with a property test." It names the inputs, and a wrong answer is easy to see.
- Weak: "For any loop.toml, loop config check works correctly." No input can break it, because it does not say what correct is.

## Running

`loop layout` starts both loops, both queues, both watchers and the Beads list in Rex. Run it from a Rex pane in the primary checkout, or give the checkout as its argument. Outside Rex, it starts nothing and prints the commands with the values of `.loop/loop.toml`, one block for each terminal. See [Stop and restart](#stop-and-restart).

To start a loop by hand, run `loop run` with the role from the agent's worktree. It finds the primary checkout and its `.loop/loop.toml` with git, also from a worktree. The role picks the agent name, the engine and the model from `loop.toml`:

```bash
cd ../<name>-ralph
LOOP_SHOW_BEAD=1 LOOP_LOG_DIR=/tmp/<name>-ralph-sessions loop run coder

cd ../<name>-alice
LOOP_SHOW_BEAD=1 LOOP_LOG_DIR=/tmp/<name>-alice-sessions loop run reviewer
```

`--project <dir>` names the primary checkout, and `--prompt <file>` names another prompt file. Prompt changes take effect at the next session, because `loop run` reads the prompt and the overlay again before each session.

Each loop must have its own `LOOP_LOG_DIR`. `loop run` points `$LOOP_LOG_DIR/current.jsonl` at each new session log. Two loops that share one directory move the link under each other.

Follow a session with the watcher:

```bash
LOOP_LOG_DIR=/tmp/<name>-ralph-sessions loop watch --agent Ralph --prefix <prefix> --tui
LOOP_LOG_DIR=/tmp/<name>-alice-sessions loop watch --agent Alice --prefix <prefix> --tui
```

`--prefix` is `bead_prefix` under `[project]` in `.loop/loop.toml`. With it, the watcher matches only that project's bead IDs. Without it, the watcher matches any prefix, can name the wrong bead, and prints a warning. `loop run` passes the prefix to the watcher's summary.

`LOOP_ENGINE` overrides the role's engine for a manual launch. Use `claude` (the default), `codex`, `fw`, `agy` or `freehand` for either role. `claude` and `fw` run Claude Code and support the coder's `/simplify` and reviewer's `/code-review` skills. For `fw`, put the launcher on `PATH` and set an explicit Fireworks model. `codex` runs `codex exec` (and `codex exec review` as reviewer) and uses the CLI's model selection when the model is empty. `agy` runs the [Antigravity CLI](https://antigravity.google/docs/cli/reference) (`agy -p`, passing `--output-format stream-json` for stream logging and `--effort` when `LOOP_EFFORT` is set) and uses its default model when the model is empty. `freehand` runs `freehand -p` with the provider that the model prefix picks, and needs a model. See [Running an agent on Freehand (freehand)](#running-an-agent-on-freehand-freehand). `LOOP_EFFORT` optionally sets reasoning effort (`low`, `medium` or `high`), passed as `--effort` on `claude`/`agy`/`freehand` and `-c model_reasoning_effort=` on `codex`. Before the first headless Codex session, open `codex` once in the primary checkout, trust the project and approve its hooks.

### Agent queues

`loop layout` puts an agent queue above each loop in the loop tab:

```text
+-------------------+-------------------+
| coder queue       | reviewer queue    |
+-------------------+-------------------+
| coder loop        | reviewer loop     |
+-------------------+-------------------+
```

An agent queue lists the beads assigned to one agent. In progress lists the agent's active beads with their `loop` state labels. Ready next lists the unblocked beads that wait for the agent. Waiting lists the agent's blocked beads and their blockers.

To run a queue by hand, start in the project's primary checkout:

```bash
cd /path/to/project
loop queue --watch Ralph
```

Use your coder or reviewer name in place of Ralph. Leave out `--watch` to print the queue once.

### loop run variables

| Variable | Effect |
|---|---|
| `LOOP_LOG_DIR` | The log directory. The default is `/tmp/loop-sessions`. Give each agent its own. Stream logging is always on: `loop run` writes each session as JSONL to this directory, with a `current.jsonl` link to the newest log, and after each session appends a cost note to the bead. |
| `LOOP_SHOW_BEAD=1` | Print `bd show` for each in-progress bead between sessions. |
| `LOOP_SESSION_TIMEOUT` | The wall-clock limit per session. The default is `2h`. The value is a whole number with an optional suffix `s`, `m`, `h` or `d`. `0` means no limit. Any other value stops the loop at startup. See [Session time limit](#session-time-limit). |
| `LOOP_KEEP_AWAKE=1` | Run each session under `caffeinate -i`, so that the Mac does not idle-sleep during a session. It is off by default. Without `caffeinate` on `PATH`, the loop prints one warning and runs without it. |
| `LOOP_ENGINE` | `claude`, `codex`, `fw`, `agy` or `freehand`. It overrides the role's engine in `loop.toml`. |
| `LOOP_MODEL` | It overrides the role's model. Unset, the role's model applies only on the role's own engine. Then `claude` defaults to `claude-opus-5-5` for the coder and `claude-sonnet-5-5` for the reviewer, and `codex` and `agy` use the CLI's default. Required on `fw` and `freehand`. |
| `LOOP_EFFORT` | `low`, `medium` or `high`. Any other value stops the loop at startup. |
| `LOOP_OVERLAY` | The overlay file. The default is `.loop/project.md` in the primary checkout. `none` turns it off. |
| `LOOP_PRINT_PROMPT=1` | Print the combined prompt and exit. |

Every agent uses the same variables. `LOOP_ENGINE` is the engine of one `loop run` process. `loop layout` reads `engine` and `model` under `[coder]` and `[reviewer]` in `.loop/loop.toml`, and passes each agent's values to its `loop run` as `LOOP_ENGINE` and `LOOP_MODEL`. `CODER_ENGINE`, `CODER_MODEL`, `REVIEWER_ENGINE` and `REVIEWER_MODEL` in the environment of `loop layout` override them for one start.

Before lpe-wh5, these variables started with `RALPH_`. `loop run` and `loop watch` read only the `LOOP_` names. If you set an old name, the loop uses the default value and does not warn you. Rename each old variable that you set:

| Old name | New name |
|---|---|
| `RALPH_STREAM_LOG` | None. Stream logging is always on. |
| `RALPH_LOG_DIR` | `LOOP_LOG_DIR` |
| `RALPH_SHOW_BEAD` | `LOOP_SHOW_BEAD` |
| `RALPH_SESSION_TIMEOUT` | `LOOP_SESSION_TIMEOUT` |
| `RALPH_KEEP_AWAKE` | `LOOP_KEEP_AWAKE` |
| `RALPH_ENGINE` | `LOOP_ENGINE` |
| `RALPH_MODEL` | `LOOP_MODEL` |
| `RALPH_OVERLAY` | `LOOP_OVERLAY` |
| `RALPH_PRINT_PROMPT` | `LOOP_PRINT_PROMPT` |

The default log directory changed from `/tmp/ralph-sessions` to `/tmp/loop-sessions`. The first line of each session log now has the type `loop.session`. `loop watch` also reads the old type `ralph.session`, so it can replay an old log.

### Startup block

After every startup check passes, and before it polls for beads, `loop run` prints its configuration once. For example, the reviewer on `fw` prints this block:

```text
=== Alice (reviewer) ===
harness  cc@fw/glm-fast-latest[1m]
ship     pr, as rbastian
prompt   bundled REVIEWER.md + .loop/project.md
logs     /tmp/loop-alice
timeout  2h
version  2.0.0
```

The rows have these values:

| Row | Value |
|---|---|
| title | The agent name from `.loop/loop.toml` and the role given to `loop run`. |
| `harness` | The label in the same form as the watcher: `cc/<model>` on `claude`, `codex/<model>` on `codex` (`codex/codex default` with no model), `agy/<model>` on `agy` (`agy/agy default` with no model), `cc@fw/<model>` on `fw`, and `fh/<model>` on `freehand`. |
| `ship` | `pr, as <GITHUB_ACCOUNT>`. |
| `prompt` | The prompt file, or `bundled CODER.md` or `bundled REVIEWER.md` for the prompt in the package, and the overlay file. If `LOOP_OVERLAY=none`, the value is `+ no overlay`. |
| `logs` | `LOOP_LOG_DIR`, or `/tmp/loop-sessions` when it is unset. |
| `timeout` | `LOOP_SESSION_TIMEOUT`, or `none` for `0`. |
| `version` | The version of the installed `loop-engineering` package. |

A path inside the primary checkout shows relative to it. Every other path shows in full. The block never shows `GH_TOKEN` or an API key. `LOOP_PRINT_PROMPT=1` prints only the prompt, without the block.

Each session starts with one line that names the agent, the role and the same label:

```text
=== 2026-11-05 14:02:11 === Alice (reviewer) on cc@fw/glm-fast-latest[1m]: session starts ===
```

### GitHub account

`loop run` pins the GitHub account that the agents use. A wrong active `gh` account then cannot open a pull request or post a comment. At start, before the first session, `loop run` does these steps:

1. It reads `github_account` under `[ship]` from `.loop/loop.toml`. If the value is empty, the check of `loop.toml` stops the loop with the error `ship.github_account: must not be empty`.
2. It gets the token of that account with `gh auth token --user <account>`. If that fails, it stops and tells you to run `gh auth login` for that account.
3. It exports the token as `GH_TOKEN` for every session. `gh` uses it, and so does `git` over HTTPS through the credential helper of `gh`. `loop run` does not print the token.
4. If `origin` of the primary checkout is an SSH URL (`git@<host>:...` or `ssh://git@<host>/...`), it runs `ssh -T git@<host>` once. If the reply does not greet `GITHUB_ACCOUNT`, it stops with an error that shows both account names. An HTTPS `origin` gets no SSH check.

Each failure stops the loop with exit code 1. `loop run` does not change the SSH or git configuration.

### Session time limit

`loop run` starts each session in its own process group (the agent and every process it starts). A watchdog compares the clock with the start time every 5 seconds. When the limit passes, it sends INT to the process group, and KILL 60 seconds later if the group still exists. The loop then prints `<engine> session timed out after <limit>` and starts the next iteration.

The limit counts wall-clock time, including time while the Mac sleeps. If the Mac sleeps during a session, the first check after it wakes stops the session. Set `LOOP_KEEP_AWAKE=1` to keep the Mac awake while a session runs.

### Cost notes

An agent cannot record what its own session cost. The cost arrives in the session's closing event, after the agent exits. So `loop run` records it. Cost notes are always on: after each session, `loop run` reads the finished log in `LOOP_LOG_DIR` (default `/tmp/loop-sessions`) with the watcher's summary code (the same code as `loop watch --summary`) and appends one note to the bead:

```text
Session cost: Ralph, cc/claude-opus-5-5, $1.84 est., 12m30s wall, 41 turns, 18.2k out, 3.1k think, 412k ctx
```

The second field is the label `<harness>[@<provider>]/<model>`. Its first part is the agent CLI: `cc` for Claude Code, `codex` for Codex and `fh` for Freehand. If the requests go to a provider that is not the CLI's own, the label includes `@<provider>`. For example, `cc@fw/deepseek-flash-latest[1m]` names the `fw` engine on Fireworks. The watcher shows the same label in its header and on the `── session ──` line. Notes written before lpe-6v6.6 show the model alone, for example `claude-opus-5-5`. A tool that reads cost notes must accept both forms.

The dollar figure is Claude Code's API-equivalent estimate, not a bill. Codex on a ChatGPT plan reports tokens and no dollar figure, and the note says so. Antigravity (`agy`) reports tokens and no dollar figure either, so the watcher estimates an `agy` session from its token counts and the `google` entries in `prices.json`, for example `$2.43 est. (Google prices of 2026-11-29)`. The `gemini-4-hydrogen` entry prices Gemini 4 Hydrogen at every effort level: an effort suffix on the model ID (`-low`, `-medium`, `-high` or `-xhigh`) is stripped before the lookup. `agy` reports uncached input in `input_tokens` and the cache reads separately in `cache_read_tokens`, so each bills once, the cache reads at `cached_input`, and thinking tokens bill at the output rate. An `agy` session on a model without an entry keeps `no cost reported (Antigravity)`. Freehand reports its own dollar figure in `cost_usd`, so a `freehand` session needs no entry in `prices.json`. A `freehand` session on a model that Freehand has no price for gets `cost unknown (freehand)`. Each session of a bead adds one note: the coder's rounds, the reviewer's rounds and any rebase. The sum of the notes is what the bead cost.

`loop run` takes the bead from the log: the coder's claim or commit tag, or the reviewer's review note. If the log names no bead, `loop run` uses the one bead that the agent held when the session started. In these cases `loop run` prints a warning and writes no note:

- The session did not reach its closing event, for example after a crash or a timeout.
- `loop run` cannot tell which bead the session worked on.
- `bd` is still locked after three tries.

A missing cost note never stops the loop. Agents route on the state dimensions, not on notes, so a cost note never changes what a session does.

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

At startup, `loop run` runs `fw --model <model> --check`. A failed check stops the loop before the first session.

The `[1m]` suffix belongs to Claude Code, not to the Fireworks model name. It tells Claude Code that the model has a 1M-token context window. Use it only for a model with at least 1M tokens of context on Fireworks. Kimi K3.1 Pro provides 1,048,576 tokens of context.

Kimi K3.1 Pro has no short alias. Use its full model ID, `accounts/fireworks/models/kimi-k3p1-pro`.

The session cost note estimates dollars from `prices.json`. A model without an entry gets `cost unknown (fw)`. To add a price, copy an existing entry in `prices.json`. Use the model ID without `[1m]` as its key. Set `provider` to `fireworks`. Give `input`, `cached_input` and `output` as prices per million tokens. Record the price date in `checked`. The entries for Kimi K3.1 Pro and GLM 5.3 exist from PR #47.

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

Freehand does not get the provider from the model name, so `loop run` gets it from the model prefix:

- A `claude-*` model uses the `anthropic` provider.
- A `gpt-*` model, for example `gpt-6.2-sol`, uses the `openai-responses` provider.
- A `gemini-*` model uses the OpenAI-compatible endpoint of Google with `GEMINI_API_KEY`.

A model with another prefix stops the loop at start. A `gemini-*` model without `GEMINI_API_KEY` in the environment also stops the loop at start.

The watcher labels a Freehand session `fh/<model>`. Freehand reports the session cost in `cost_usd` in its result event, so the cost note needs no entry in `prices.json`. If Freehand has no price for the model, the note says `cost unknown (freehand)`.

A Freehand session gets only the prompt from `CODER.md` or `REVIEWER.md`. The loop does not mark the worktree as trusted, so Freehand does not load `CLAUDE.md`, `AGENTS.md` or project skills, and it runs no skills or slash commands. The coder does its Phase 2 review pass itself, and the reviewer uses `freehand-review`, a review method that the prompt writes out step by step. Freehand has no sandbox. The agent runs every bash command with your user's permissions.

## Operations

### Stop and restart

Stop both the shell loop and its headless session before restarting. Ctrl-C on a loop sends INT to its session's process group, and KILL 10 seconds later. A session runs in its own process group, so it can outlive a closed terminal tab or a killed `loop run`. Checkpoint commits, saved files and bead notes provide recovery state for the next session.

1. Press Ctrl-C in each loop pane to stop the shell loop. Make sure that the loop stops instead of starting another session.
2. From another terminal, list candidate agent processes:

   ```bash
   pgrep -fl 'loop run|claude|codex'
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

For a restart with `loop layout`, close the project's loop tab, both watcher panes and the Beads pane. `loop layout` refuses to start while that tab or those panes exist, and while a `loop run` loop of the project runs on this computer, in any terminal. It prints the PID of each such loop. It does not find loops on another computer. From a Rex pane that fills its tab, run:

```bash
loop layout /path/to/project
```

The command picks the terminal manager from the environment: a non-empty `REX_BLOCK` selects Rex. Outside Rex, it opens nothing and prints one block for each terminal, with a `cd` line and the command, in the order to start them. Paste each block into a new terminal. It reads names, paths, engines and models from `.loop/loop.toml`. The environment variables `CODER_ENGINE`, `CODER_MODEL`, `REVIEWER_ENGINE` and `REVIEWER_MODEL` override them for one start. For a manual restart, use the commands under [Running](#running) from each agent's worktree. In-progress beads take priority over new work.

### Session logs

The setup layout writes logs to `/tmp/<project>-<coder>-sessions` and `/tmp/<project>-<reviewer>-sessions`, with lowercase agent names. Each directory contains session JSONL files and a `current.jsonl` link to the latest session. These temporary files are not a durable archive.

Use the watcher commands under [Running](#running) for a live view. To read an older log, run:

```bash
loop watch --agent Ralph --prefix <prefix> --file /path/to/session.jsonl --replay
```

Use your configured agent name in place of `Ralph`.

### Upgrade the loop

The prompts, the watcher and the prices come from the installed `loop` package, so an upgrade of the package changes them in every project. Nothing in `.loop/` needs a copy. Git tracks only `.loop/project.md`, the shared prose. Two lines in the project's `.gitignore` ignore the rest of `.loop/`, for example `loop.toml` and any local prompt override:

```gitignore
.loop/*
!.loop/project.md
```

To upgrade, do these steps:

1. Stop both loops and their sessions with the procedure under [Stop and restart](#stop-and-restart).
2. Upgrade the command with `uv tool upgrade loop-engineering`. For a project that pins `harness_version` under `[project]` in `.loop/loop.toml`, change the version there instead.
3. Check each combined prompt for unresolved `{{...}}` placeholders: `LOOP_PRINT_PROMPT=1 loop run coder`, and the same for `reviewer`. A local `.loop/CODER.md` or `.loop/REVIEWER.md` overrides the bundled prompt and does not change with the upgrade. Delete it to use the new bundled prompt.
4. To refresh the interactive section of `CLAUDE.md` and `AGENTS.md` and the review-bead skill in `.claude/`, run `loop init --no-worktrees --update-interactive` in the primary checkout. Commit the files that changed, open a pull request, merge it, and pull `main` in the primary checkout.
5. Restart the loops and the watchers with `loop layout`.

### Move routing state from notes to bd state

Before lpe-0y3, the agents routed on the last marker in the bead notes. The human queues were the labels `merge`, `accept` and `escalated`. The new prompts route only on the `loop` and `round` dimensions, and they have no fallback to note markers. Before you restart the loops on the new prompts, set the state of each bead that is in flight:

1. Stop both loops and their sessions with the procedure under [Stop and restart](#stop-and-restart).
2. List the in-flight beads: `bd list --status=in_progress`, and the beads with the old labels: `bd list --label merge`, `bd list --label accept` and `bd list --label escalated`.
3. For each bead, read its last note marker and set `loop` from the table under [Routing state](#routing-state). For example, "Returned to Ralph after review round 1" becomes `loop=returned`.
4. For each bead that the reviewer saw, set `round` to the number in its newest "Review round <n> started" note: `bd set-state <id> round=<n>`.
5. Replace each old label with its state: run `bd set-state <id> loop=<value>`, then `bd label remove <id> <old label>`.
6. Restart the loops.

## Rules of engagement

- The coder implements and the reviewer reviews. The human approves and merges.
- The reviewer's default method always runs on every branch: the `/code-review` skill at high effort on `claude`, `codex exec review` on `codex`, or `freehand-review` on `freehand`. The Project section only adds checks to it. The `Review summary:` note gives the number of findings that the default method returned.
- The reviewer checks each acceptance criterion itself. A coder's note alone is not evidence. Before the `Review summary:` note, the reviewer writes one `Acceptance evidence:` note, with one entry per criterion. Each entry is verified, trusted, not verified or deferred to the merge check. A verified entry names the test, command or line that supports it. If the reviewer cannot repeat the check, a trusted entry names the coder's note that reports the result. A criterion that is not verified is a blocking finding. A criterion whose text, after its number, starts with `Merge check:` is always deferred to the merge check: the human verifies it in the running app at merge time, and it is never a blocking finding. The pull request comment carries the same list as a table, one row per criterion.
- The coder reads the acceptance criteria with the description and the design. For each criterion that it checks by a means the reviewer cannot repeat, it writes an "Acceptance <k>:" note with what it ran and the result. The reviewer names that note in a trusted entry.
- A test is required where the project has a test harness for the changed file. The Project section names the files that no test covers. For those files, the coder records a manual check in an "Acceptance <k>:" note, and the reviewer applies the Project section's review checks and does not raise "new behaviour with no test".
- At handoff the coder writes one "Departure:" note for each departure from the bead, with its reason. It can also write one "Note for <reviewer>:" note, for another fact that the diff cannot give: a criterion that was hard to check, or a risk. It is not a summary. The reviewer judges each note on its merits. A departure with no note is blocking. A departure with an unsound reason is blocking. A routine departure with a sound reason passes, named first under `### Departures from the design` in the comment and in the `Review summary:` note.
- A choice is material when it makes a change that the bead does not ask for to behavior that a user sees, to a public interface, a command line or a stored or shared format, to the dependencies, to the loop's states or note markers, or to security, spending or access. Every other choice is routine, also a detail of a change that the bead asks for. The human settles material choices. The agent that does the work settles routine choices with the simplest option that fits the bead. The coder never parks for a routine choice, and writes a "Decision: <choice> because <reason>" note for each one that a reader of the diff could question. When the bead leaves a material choice open, the coder parks it with a "Spec change proposed: <change> because <evidence>" note as the newest note, so that the human can answer yes or no. The reviewer blocks a material choice that the bead does not settle and that the human did not approve.
- If a rebase conflicts, the coder resolves the conflicts, runs the gate, writes a "Rebase conflicts resolved: <files>" note and hands the bead back as `rebased`. If a conflict needs a design decision, the coder aborts the rebase and parks the bead.
- If the reviewer finds a blocking problem, it returns the bead to the coder once. After a second failed round, it escalates the bead to the human.
- The human has these queues. Each queue is a `loop` state label, and `bd list --label <label>` lists it:
  - `loop:merge`: reviewed pull requests that wait for approval and merge. The reviewer's `Review passed at <full sha>, PR #<number> awaiting merge approval` note names the commit that it reviewed. Verify each `Merge check:` criterion in the running app, as `## How to verify` in `.loop/project.md` says. After the merge, run `bd close <id>` and `bd set-state <id> loop=done`.
  - `loop:escalated`: unmerged work where the coder and the reviewer disagree. Read the findings and disputes, then run `loop resume <id> --to coder --note "<your decision>"`. To let the reviewer judge the findings by your decision, run `loop resume <id> --to reviewer --note "<your decision>"` instead.
  - `loop:parked`: work that the coder cannot continue, for example a gate that fails twice, a failed push, an unclear design or a proposed spec change. Read the coder's note, fix the cause, and run `loop resume <id> --to coder --note "<what to do>"`. For a "Spec change proposed:" note, the note approves or rejects the proposal. If its default review method cannot run, the reviewer also parks a bead. For a `Review not run:` note, fix the cause and run `loop resume <id> --to reviewer --note "<what you fixed>"`.
  - `broken-main`: a bug bead that says `main` fails the gate. The coder files it or reuses an open one. The coder assigns it to the human and makes its own bead depend on it. The coder sets `loop=blocked` and puts its bead back to `open`. A bead with an open dependency is not ready, so the coder sleeps. When the human fixes `main` and closes the bug bead, each blocked bead becomes ready again.
- The rule for closing a bead is that its code must be on `main`. A dependent bead becomes ready only after its blocker closes. The human closes the bead after the merge.
- The primary checkout belongs to the human. No agent runs commands in it.
- Bead notes are an append-only log for humans. The `loop` and `round` state tells where the bead stands. Use `bd note`, not `bd update --notes`, on a live bead. The pull request comments copy the review, but the bead notes stay the record.
- Assign a bead to the coder only after the spec ritual: "Read bead `<id>`. Settle the routine questions about the spec yourself, and write each one into the design as "Decision by the agent: <choice> because <reason>". Ask me the material questions together, each with a recommendation. Then update the bead's design field with the final spec." The reviewer reviews against the same design field.
- The loop runs headless with `--dangerously-skip-permissions`. Keep beads small.

## Adding a harness to the watcher

`watch.py` in `src/loop/` is only the command line of `loop watch`. The watcher itself is the `watcher/` package beside it, and it reads each harness's log through a reporter. A reporter turns the harness's raw JSON lines into shared events. Nothing outside the reporter knows the harness's log format. A new harness needs these parts:

1. **A reporter** in `watcher/reporters/<harness>.py`. It implements the `Reporter` interface in `watcher/reporters/__init__.py`:
   - `feed(event)` takes one raw log line, already parsed to a dict, and returns a list of shared events. It never raises.
   - `flush()` returns the events for anything the reporter still holds at the end of a log, for example text that it joins across lines.
   - `has_clock` says whether the harness's events carry a time of their own. When it is false, the live watcher stamps each line with its own clock, and a replay shows no time.

   The constructor takes the keyword arguments `engine`, `estimate`, `cwd` and `model`. `estimate` prices token counts from `prices.json`, for a harness that reports no trusted cost. The reporter imports neither `loop.watch` nor `rich`.
2. **The shared events** in `watcher/events.py`: `SessionStarted`, `Marker`, `ToolCall`, `Text`, `Thinking`, `Notice`, `Usage`, `Tick` and `Closed`. Use these. Add an event only when no existing one fits, and then also teach `fold` in `watcher/core.py` and `Renderer.show_event` in `watcher/render.py` about it.
3. **The registry entry**: add the engine name and the reporter class to `REPORTERS` in `watcher/reporters/__init__.py`. An engine with no entry prints `no reporter for engine <name>` once per log, and the watcher ignores the rest of the log.
4. **The labels and the cost wording** in `watcher/core.py`:
   - `HARNESS` gives the short harness name in the label `<harness>[@<provider>]/<model>`.
   - `_NO_FIGURE` gives the wording for an engine with no dollar figure to trust, on the footer, in the cost note and in the watcher total.
   - `_PRICED_AT` names the provider whose prices the watcher uses when it estimates the engine's cost from `prices.json`.
5. **The golden tests**: write a full session log and a crashed one as `tests/fixtures/watch/<harness>.jsonl` and `<harness>-crash.jsonl`. Add the engine to `ENGINES` in `test_watch_golden.py`, `test_summary.py` and `test_watcher_object.py`. Then run `tests/fixtures/watch/regenerate.sh` to write the expected `.replay.txt` and `.summary.json` files, and review them before you commit them.
6. **The reporter tests** in `tests/test_reporter_<harness>.py`: raw events in, shared events out, as in the other reporter test files.

## Add an agent

`loop run` knows two roles, `coder` and `reviewer`. The agent name is the assignee filter, and `loop run` exports it as `BEADS_ACTOR` so that `bd update --claim` works. A new agent needs these parts:

1. A role prompt in `src/loop/data/`, for example `TESTER.md`, and the role in `ROLE_FILES` in `src/loop/run.py`. Keep the prompt to the loop protocol. Refer to agents by the names in the Roles and paths block, never by a fixed name.
2. A name and a worktree path in `loop.toml`. `config.py` in `src/loop/` knows only `[coder]` and `[reviewer]`, so add a table for the new role to its schema first.
3. A handoff in and a handoff out. Decide which agent assigns beads to the new one. Then decide which agent gets each bead after the new one finishes. Write both handoffs into the prompts as a `bd note` and a `bd update <id> --assignee=<Name>`.
4. Its own worktree. An agent that reads or changes code needs one, and two agents must never share a worktree.
5. Its own `LOOP_LOG_DIR`, and a watcher started with `--agent <Name>`.

The watcher finds the current bead from a claim, a commit tag or the reviewer's `Review round <n> started`, `restarted` or `resumed` note. The patterns are in `bead_patterns` in `watcher/classify.py`. If the new agent does none of these, add its first status note there. `loop init` and `loop layout` set up only the coder and the reviewer. Add the new role to `src/loop/init.py` (the worktrees) and `src/loop/layout.py` (the panes).

## Tests

Run the tests from the top of the repository:

```bash
uv run pytest -q
```
