# loop-engineering

**Specify interactively. Implement headlessly.**

loop-engineering runs a coder and a reviewer through a queue of small, specified tasks. You work with an interactive agent to define the work, answer questions and set dependencies. The agents then implement and review it in headless sessions—sessions that run without you answering prompts.

[Beads](https://github.com/gastownhall/beads) holds the task graph, specifications and handoff history. A shell loop starts fresh agent sessions, with the role prompts directing each session to work on one bead. By default, reviewed work reaches you as a pull request to approve and merge.

Both roles can run on [Claude Code](https://claude.com/claude-code) directly or through `fw` (Claude Code on a Fireworks model), on [Codex](https://github.com/openai/codex), on the Antigravity CLI (`agy`), or on [Freehand](https://github.com/microsoft/FreeHand) (`freehand`).

An agent can also run on a Fireworks model through `fw`. See [Running an agent on Fireworks (fw)](loop/README.md#running-an-agent-on-fireworks-fw). An agent can also run on a Claude, GPT or Gemini model through `freehand`. See [Running an agent on Freehand (freehand)](loop/README.md#running-an-agent-on-freehand-freehand).

## Start here

If the loop already runs in a repository and you are new to it, open Claude Code or Codex in that repository. Ask the agent what to do. The agent explains the loop in a few sentences and offers the jobs that the human does: refine and assign the next bead, check on the coder and the reviewer, and merge a reviewed pull request. It then does each step with you.

## Why this exists

A large specification can outlast an agent's conversation. Decisions become harder to recover as context fills, and compaction can lose details.

This workflow puts the specification and progress in records that the next session can read:

- **Small tasks with explicit dependencies.** Each bead describes one implementation step. A dependent bead becomes ready only after its blockers close, which happens after their code reaches `main`.
- **Fresh sessions with saved state.** Each session reads its bead, role prompt, project configuration and repository. Checkpoint commits and append-only bead notes let later sessions resume work.
- **A separate review role.** The reviewer checks the implementation against the same specification, runs a code review and reruns the project's required checks.
- **A record of the reasoning.** Beads retain requirements, constraints, review findings and disputes. Commit messages include bead IDs, so later work can trace code back to its specification.

Small beads reduce reliance on conversation history. The runner does not enforce a context budget or prevent compaction, and recovery depends on what a previous session saved.

## The workflow

The human owns the specification, initial assignment and escalations. In the default `pr` mode, the human also owns the merge. Only material choices reach the human: a change that the bead does not ask for to behavior that a user sees, a public interface or stored format, the dependencies, the loop's states and note markers, or security, spending or access. The agents settle every other choice and record it, and when a bead leaves a material choice open, the coder parks it with a "Spec change proposed:" note for the human to approve or reject.

| Role | Runs on | Responsibility |
| --- | --- | --- |
| Human + interactive agent | An interactive Claude Code or Codex session | Break the specification into beads, resolve open questions and approve the task graph. |
| Coder (Ralph by default) | Headless `claude`, `codex`, `fw`, `agy` or `freehand` | Implement one bead test-first, run the Phase 2 cleanup pass (`/simplify` on Claude Code) and the project checks, open or update its PR in `pr` mode, and hand it to the reviewer. |
| Reviewer (Alice by default) | Headless `claude`, `codex`, `fw`, `agy` or `freehand` | Check each acceptance criterion, review the code and rerun the checks. Pass, return or escalate the bead. |
| Human | You | Assign specified work, handle reviewed PRs and settle escalations. |

```mermaid
flowchart TD
    S["Human specifies and assigns a bead"] --> C["Coder implements and runs checks"]
    C --> R["Reviewer checks spec, code and tests"]
    R -->|Pass| M["Human approves and merges"]
    R -->|First failed review| C
    R -->|Second failed review| E["Human resolves escalation"]
```

The diagram shows the default `pr` mode. In `local` mode, the reviewer merges passing work and the human accepts it afterward.

Each agent has its own Git worktree: a separate checkout sharing the repository's Git history. Both loops use the same `run.sh`, with different names and role prompts. The assignee determines who picks up a bead. The [`loop` and `round` states](loop/README.md#routing-state) track where it is in the workflow, and notes record decisions and evidence.

The reviewer returns blocking findings to the coder once. A second failed review goes to the human. A rebase does not count as another review round. Non-blocking findings are recorded for human triage. Before the review, the coder explains each deliberate departure from the design in a "Departure:" note. A "Note for <reviewer>:" note is for a risk or a criterion that was hard to check. If the departure is routine and the reviewer finds the reason sound, it does not cost a bounce: in `pr` mode the review passes and names it first, and in `local` mode the bead goes to the human for a decision instead of a merge.

See the [operating guide](loop/README.md#rules-of-engagement) and [reviewer prompt](loop/REVIEWER.md) for the full review protocol.

## Requirements and scope

The runner is reusable across projects. **The supplied setup skill bootstraps a Python project using uv, Ruff and pytest**, with the primary checkout on `main`. Adapting another stack requires configuring its project facts and validation commands.

Every project needs:

| Tool | Used for |
| --- | --- |
| [Claude Code](https://claude.com/claude-code), authenticated | The coder, the default reviewer and the setup skill. |
| [Beads](https://github.com/gastownhall/beads) (`bd`), installed system-wide | Task state, dependencies and handoffs. |
| Git, with a commit name and email configured | Branches, worktrees and checkpoints. |
| [uv](https://docs.astral.sh/uv/) | Python setup, project checks and the watcher. |
| `jq` | Reading JSON in the runner and setup scripts. |

The coder uses `/simplify`. A Claude Code reviewer uses `/code-review`, a Codex reviewer uses `codex exec review`, and a Freehand reviewer runs `freehand-review` from its prompt.

Additional tools depend on your setup:

| Tool | When needed |
| --- | --- |
| [GitHub CLI](https://cli.github.com/) (`gh`), authenticated, and a GitHub `origin` remote | `pr` mode. `gh` must be logged in to the account in `GITHUB_ACCOUNT`, which must be able to open PRs. |
| [Codex](https://github.com/openai/codex), authenticated | A Codex reviewer. Before its first headless run, open Codex in the primary checkout, trust the project and approve its hooks. |
| `fw` launcher on `PATH`, with Fireworks configured | Either role when using a Fireworks model. Set an explicit model for each role using `fw`. |
| `freehand` on `PATH` (`uv tool install freehand-ai`), signed in to the model's provider | Either role when using Freehand. Set an explicit model for each role using `freehand`. |
| Telegram account and bot | Optional notifications and decision replies from your phone. Configure `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` using the [setup instructions](loop/README.md#telegram-messages), and start the [reply reader](loop/README.md#telegram-replies) to send decisions back to the agents. |
| [herdr](https://herdr.dev/) or Rex | The setup skill's automatic terminal layout. `layout.sh` opens it in the terminal manager that runs the setup. Without either, `layout.sh` prints the command for each terminal, to paste into a new terminal such as Terminal or Ghostty. See [Running](loop/README.md#running). |

The watcher requires Python 3.13 or later and Rich. Running `uv run .loop/watch.py` supplies its script dependencies.

## Get started

### 1. Install the setup skill

Clone this repository, then link its skill into Claude Code:

```bash
git clone https://github.com/rbastian/loop-engineering.git
cd loop-engineering
mkdir -p ~/.claude/skills
ln -s "$(pwd)/skills/dev-env-setup" ~/.claude/skills/dev-env-setup
```

The skill finds `loop/` relative to its own directory. Keep the clone at that location while the link is in use.

### 2. Set up the target project

In an interactive Claude Code session in your target project, inside Herdr or Rex, run:

```text
/dev-env-setup
```

The skill asks for the bead prefix, ship mode, human assignee, agent names and each role's engine. In `pr` mode it also asks for the GitHub account. Each role using `fw` needs a model. It configures Git, uv and Beads, installs the harness as `.loop/`, installs the review-bead skill and its cold-reader agent in `.claude/`, creates the agent worktrees and starts the loops and watchers. The loops wait until you assign work.

**Before running setup:** bootstrap adds Python development dependencies. It runs formatting and lint fixes for new projects and runs the check-only gate for existing projects. The worktree script stages and commits all current changes; in `pr` mode, it also pushes `main` to `origin`. Run it only with changes you intend to include.

For manual installation, see [Install in a project](loop/README.md#install-in-a-project).

### 3. Turn a specification into beads

Open an interactive Claude Code or Codex session in the target project. Start with a document or a description of what you want to build:

> Read the specification in `<file>` (or: here is what I want to build: ...). Break it into beads. Create one epic for the whole specification. Under it, create one child bead per implementation step, small enough for one coding session. Give each child a description, a design and acceptance criteria. Add a dependency wherever one step needs another step's code first. Before you create anything, ask me about each gap in the specification. Do not assign any bead. When you finish, show me the graph.

Review the graph before implementation. Each bead needs enough context to implement independently, including requirements, acceptance criteria and constraints the change must preserve. The prompts call these constraints the **trap list**.

Useful commands:

```bash
bd graph <epic-id>
bd ready
bd show <id>
```

### 4. Resolve questions before assigning work

For the first ready bead, enter this in your interactive session:

> Read bead `<id>`. Settle the routine questions about the spec yourself, and write each one into the design as "Decision by the agent: <choice> because <reason>". Ask me the material questions together, each with a recommendation. Then update the bead's design field with the final spec.

This is the **spec ritual**. The coder implements against that design; the reviewer checks against it. Each question answered here removes a decision the headless coder would otherwise have to guess.

Then assign the bead:

```bash
bd update <id> --assignee=Ralph
```

Use your configured coder name if you changed the default. Repeat the spec ritual before assigning each new bead.

### 5. Review and merge

In `pr` mode, each bead in the merge queue has a reviewed PR waiting for you. List the queue:

```bash
bd list --label loop:merge
```

Inspect the PR, review findings and acceptance evidence. Merge the PR after approval, then close the bead and mark it done:

```bash
bd close <id>
bd set-state <id> loop=done
```

**Close the bead only after its code is on `main`**, so dependent work starts against merged code.

The reviewer posts a PR comment rather than a GitHub approval. The agents act as the account in `GITHUB_ACCOUNT`, usually the human's own account, and an account cannot approve its own PR.

## Ship modes and human queues

Set the mode in `.loop/loop.toml`.

| Mode | After review passes | Human queue |
| --- | --- | --- |
| `pr` (default) | The reviewer hands the PR to the human for approval and merge. The human closes the bead after merging. Use this for shared repositories. | `loop:merge` |
| `local` | The reviewer merges into `main` in the primary checkout, closes the bead and assigns it to the human for acceptance. Intended for single-user repositories; no remote is required. | `loop:accept` |

In either mode, a second failed review sets `loop=escalated` and assigns the unmerged bead to the human. A bead that the coder cannot continue, for example after a gate fails twice, gets `loop=parked` and goes to the human too. The reviewer parks a bead the same way when its default review method cannot run. List each queue with `bd list --label <queue>`. The `loop:accept` beads are already closed, so that queue also needs `--status=closed`:

```bash
bd list --label loop:merge       # pr mode: reviewed PRs to approve and merge
bd list --label loop:accept --status=closed   # local mode: merged work to accept with bd set-state <id> loop=done
bd list --label loop:escalated   # review failed twice: decide, add a note, assign back to the coder or the reviewer
bd list --label loop:parked      # an agent is stuck: fix the cause, add a note, assign back to the agent that parked it
```

In `local` mode, the reviewer waits for the primary checkout to be on `main` with no modified or staged tracked files before merging. See [Rules of engagement](loop/README.md#rules-of-engagement) for queue handling and merge preconditions.

## What's in this repository

| Path | Purpose |
| --- | --- |
| [`loop/`](loop/) | Reusable runner, role prompts, watcher, Telegram tools, configuration validator and tests. |
| [`skills/dev-env-setup/`](skills/dev-env-setup/) | Claude Code setup skill and scripts that install the harness into a target project. |
| [`.loop/`](.loop/) | This repository's installed harness. The repository runs its own loop; reusable harness changes belong in `loop/` or `skills/`. |

An installed project's `.loop/project.md` holds the prose that the team shares: the stack, the meaning of each role and the **gate**, the required validation command. The default gate checks Ruff formatting, Ruff lint and pytest. Its local `.loop/loop.toml` holds the values: the agent names, the paths, the ship mode, the engines and the models. `loop/config.py` checks the file, and every script stops on an error before any loop starts. The runner appends the prose and a "Roles and paths" block with the values to each role prompt at the start of every session. `update.sh` migrates the `KEY=value` lines of an older `project.md` into `loop.toml`. See [Configuration](loop/README.md#configuration).

Set each role's engine and model under `[coder]` and `[reviewer]` in `.loop/loop.toml` for `layout.sh` launches. When starting a loop manually, use `LOOP_ENGINE`, `LOOP_MODEL` and `LOOP_EFFORT` (`low`, `medium` or `high`).

## Operating the loop

The [operating guide](loop/README.md) covers:

- [Starting loops and watchers](loop/README.md#running), including engine, model, log and timeout settings.
- [Agent queues](loop/README.md#agent-queues). The layout shows each role's in-progress, ready and blocked beads above its loop.
- [Telegram notifications](loop/README.md#telegram-messages) and [decision replies](loop/README.md#telegram-replies). With a bot configured, the runner sends progress and items that need human attention. Start the reply reader separately to add decisions to parked or escalated beads and send them back to an agent.
- [Session cost notes](loop/README.md#cost-notes). With stream logging enabled, the runner appends available cost and token information to the bead after a completed session. Claude's dollar figure estimates equivalent API usage.
- [Stopping, restarting and recovering sessions](loop/README.md#stop-and-restart).
- [Updating an installed harness](loop/README.md#update-an-installed-harness) with `update.sh`, which copies the files listed in `loop/harness-files`. Bootstrap keeps existing harness files. `layout.sh` and `run.sh` print a warning when the installed harness is behind the clone.
- [Adding another agent role](loop/README.md#add-an-agent).

## Safety

Headless sessions bypass permission prompts: Claude Code and Antigravity (`agy`) use `--dangerously-skip-permissions`, and Codex uses `--dangerously-bypass-approvals-and-sandbox`. Freehand has no sandbox and asks for no permission. Each agent needs its own worktree and narrowly scoped credentials.

In `pr` mode, the human controls every merge. In `local` mode, the reviewer and gate are the checks before code reaches `main`. Use that mode only where you accept automated merges.

## Contributing

Keep documentation aligned with the scripts and role prompts. Reusable harness changes belong in `loop/` or `skills/`; `.loop/` is the installed copy.

See [Tests](loop/README.md#tests) for the test command. For documentation changes, verify the commands, links and workflow descriptions against the implementation.

## Sources and history

Two writeups shaped this workflow:

- Steve Yegge, [Introducing Beads](https://steve-yegge.medium.com/introducing-beads-a-coding-agent-memory-system-637d7d92514a): a dependency graph and persistent task records that agents can query across sessions.
- Geoffrey Huntley, [everything is a ralph loop](https://ghuntley.com/loop/): fresh iterations, with engineering effort spent observing the loop and removing recurring failures.

The original single-agent runner and AI Guild demo material are in commit [`194238a`](https://github.com/rbastian/loop-engineering/tree/194238a). Claude Code reviewed and hardened later versions; the commit history records the fixes.

