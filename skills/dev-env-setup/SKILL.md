---
name: dev-env-setup
description: "Set up a project for the multi-agent loop with the loop CLI, with a coder agent (default Ralph) and a reviewer agent (default Alice). Both roles can run on Claude Code, Codex, fw (Claude Code on a Fireworks model), agy (Antigravity CLI) or freehand (the Freehand harness). It installs the loop CLI with uv, or pins a version per project through uvx. It runs `loop init`, which sets up beads, writes .loop/loop.toml with the agent names, the human who approves merges, the engine and the model of each agent, and the GitHub account that opens the pull requests, writes .loop/project.md from a template, installs the review-bead skill, and creates two git worktrees. Then it fills .loop/project.md and starts both loops and both watchers with `loop layout` in Rex, or prints the commands to start them by hand outside Rex. Use it to set up a development environment or bootstrap a project for the agent loop. Use it to start the agent loop in a new repository."
---

# Development environment setup

This skill drives the `loop` command line from the loop-engineering package. Read `docs/loop.md` in the loop-engineering repository for the rules of the loop.

The loop has two agents. The coder (default name Ralph) implements one bead per session in its own worktree. The reviewer (default name Alice) reviews the coder's branch. Each agent runs on an engine, the CLI of its loop. `fw` is a launcher that runs Claude Code on a Fireworks model, `agy` is the Antigravity CLI, and `freehand` is the Freehand harness. Both roles can run on `claude`, `codex`, `fw`, `agy` or `freehand`. `coder.model` and `reviewer.model` in `.loop/loop.toml` hold the model of each agent. On `claude`, an empty model gives `claude-opus-5-5` for the coder and `claude-sonnet-5-5` for the reviewer, so the reviewer reviews with a different model. On `codex` and `agy`, an empty model gives the CLI's default model. `fw` and `freehand` have no default model, so an agent on `fw` or `freehand` must have one. On `freehand`, the model picks the provider: `claude-*`, `gpt-*` or `gemini-*`. The coder pushes the branch and opens a pull request. The reviewer comments on it, and a human approves and merges it.

The `loop` command does the mechanical work. Each subcommand checks `.loop/loop.toml` first and stops with the error of each key path if the file is not valid.

| Command | What it does |
|---|---|
| `loop init [PROJECT_DIR] --prefix PREFIX --github-account ACCOUNT [options]` | Runs `bd init`, `bd setup claude` and `bd setup codex`. Writes `.loop/loop.toml` and `.loop/project.md`, the `.gitignore` rules, the interactive section of `CLAUDE.md` and `AGENTS.md`, and the review-bead skill in `.claude/`. Then it commits those files, pushes `main` to `origin`, and creates the two worktrees: the coder on branch `loop`, the reviewer on a detached HEAD |
| `loop run <coder\|reviewer>` | one agent's loop |
| `loop watch` | the live view of one agent's session log |
| `loop queue [--watch] AGENT` | one agent's beads, grouped into In progress, Ready next and Waiting sections |
| `loop layout [PROJECT_DIR]` | a `<name> loop` tab with a queue above each agent's loop. The calling tab holds both watchers and a Beads pane |
| `loop config check` | checks `.loop/loop.toml`. `loop config get <table.key>` prints one value |
| `loop resume <id> --to <coder\|reviewer> --note "<decision>"` | hands a parked or escalated bead back to an agent |

`loop init` is safe to run twice. When `.loop/loop.toml` exists, its values win over the flags, and it never overwrites `.loop/loop.toml` or `.loop/project.md`. Every check runs before the first change. `loop init` is stack-agnostic: it sets up no package, test or lint tools, and it copies no harness code into `.loop/`. The prompts and the prices come from the installed package.

The other `loop init` flags: `--human` (default `$USER`), `--coder` and `--reviewer` (default Ralph and Alice), `--coder-engine`, `--coder-model`, `--reviewer-engine` and `--reviewer-model`, `--harness-version`, `--no-push` (commit and create the worktrees, but do not push), `--no-worktrees` (no commit, push or worktrees) and `--update-interactive` (replace an existing interactive section).

`loop init` installs the review-bead skill from the package and prints each file it wrote:

- `SKILL.md` goes to `.claude/skills/review-bead/SKILL.md`.
- `agents/cold-reader.md` goes to `.claude/agents/cold-reader.md`. When `coder.engine` is `claude` and `coder.model` is set, the agent's frontmatter gets `model: <coder.model>`. For any other engine, it gets no `model` line.

Git tracks both files, unlike the rest of `.loop/`, so they travel with the repository.

`loop layout` arranges the loop tab like this:

```text
+-------------------+-------------------+
| coder queue       | reviewer queue    |
+-------------------+-------------------+
| coder loop        | reviewer loop     |
+-------------------+-------------------+
```

An agent queue holds the beads assigned to one agent. In progress lists the agent's active beads with their `loop` state labels. Ready next lists the unblocked beads that wait for the agent. Waiting lists the agent's blocked beads and their blockers. To run a queue by hand, start in the project's primary checkout and run `loop queue --watch Ralph`. Use your coder or reviewer name in place of Ralph. Leave out `--watch` to print the queue once.

## Procedure

1. Get the project directory. If the user gives none, use the current working directory.
2. Make sure that `loop` is on `PATH`. If it is not, offer to install it with `uv tool install git+https://github.com/rbastian/loop-engineering`. Ask the user before the install. If the user wants this project pinned to one loop version, pass `--harness-version <version>` to `loop init` in step 5. `loop layout` then runs every pane through `uvx --from git+https://github.com/rbastian/loop-engineering@<version> loop ...`, so the installed `loop` and the project's version can differ.
3. Ask the user these questions in one message:
   - The bead prefix. It can have lowercase letters, digits, `-` and `_`, and it must start with a letter. It must not end with `-` or `_`, or have two of them in a row. Suggest a short consonant abbreviation of the project name, four letters at most, for example `rsvc` for `resolution-service`.
   - Who approves and merges the pull requests? Get the bd assignee name for that person. The default is `$USER`. The same person gets the escalation queue.
   - Which GitHub account do the agents use? The agents use one account for every `gh` command and every push, usually the human's own account. If `gh` is logged in to the account that owns the `origin` repository, suggest that account. `gh auth status` lists the logged-in accounts.
   - The agent names. The defaults are Ralph for the coder and Alice for the reviewer. Each name must be letters only, and the two names must differ.
   - The coder's engine: `claude` (the default), `codex`, `fw`, `agy` or `freehand`. If `codex` is installed, offer `codex`. If `agy` is on `PATH`, offer `agy`. If `fw` is on `PATH`, offer `fw`. If `freehand` is on `PATH`, offer `freehand`.
   - The reviewer's engine: `claude` (the default), `codex`, `fw`, `agy` or `freehand`. Offer the installed engines the same way.
   - For each agent on `fw`, the model. For a coder on `fw`, suggest `deepseek-flash-latest[1m]`. For a reviewer on `fw`, suggest `glm-fast-latest[1m]`. `fw` has no default model. For each agent on `freehand`, the model. `freehand` has no default model, and the model picks the provider: `claude-*` for Anthropic, `gpt-*` for OpenAI and `gemini-*` for Google. Suggest `claude-opus-5-5`, `gpt-6.2-sol` or `gemini-4-neon`. A `gemini-*` model needs `GEMINI_API_KEY` in the shell environment. For an agent on `claude`, `codex` or `agy`, leave the model empty, unless the user asks for another model.
   - A short description of the project, its tech stack and the commands that check it, for `.loop/project.md`.
4. If the user wants `fw` and it is not on `PATH`, offer to copy `tools/fw` to `~/.local/bin/fw`. Ask the user before the copy. Do not copy it without the user's consent. If the user consents, make the copy and make sure that `~/.local/bin` is on `PATH`. `loop init` does not install `fw`.
   If the user wants `freehand` and it is not on `PATH`, tell the user to install it with `uv tool install freehand-ai`. Do not install it yourself.
5. Make sure that the repository has an `origin` remote and that `gh auth status` lists the chosen account. If `gh` has no token for that account, `loop run` stops at start. If an SSH `origin` pushes as another account, `loop run` also stops. If there is no remote, ask the user which remote to use. `loop init` commits only its own setup files, then pushes `main` to `origin`. Tell the user about the push before you run it. Then run `loop init` with the answers, for example `loop init <dir> --prefix <prefix> --github-account <account> --human '<name>' --coder Ralph --reviewer Alice --reviewer-engine fw --reviewer-model 'glm-fast-latest[1m]'`. Put a model in single quotes, because the shell reads `[1m]` as a glob. If a check fails, `loop init` prints every error, changes nothing and exits 1. Stop and show the output to the user.
6. Fill the `{{...}}` placeholders in `.loop/project.md` with the facts for this project: what it is, the tech stack, the key directories, the format commands and the gate, the external services and the extra review checks. Fill `## How to verify` too: how to start the app from a pull request's worktree, how to reach it from another machine, a scripted check, and what to inspect. Write "Not applicable" or "None" where a line does not apply. `.loop/project.md` holds the prose that the team shares. The reviewer always runs the default method for its engine, so list only the checks that add to it. The names, the GitHub account, the engines, the models and the paths are in `.loop/loop.toml`, not in `.loop/project.md`. To change one of those values, edit `.loop/loop.toml` and run `loop config check`.
7. The gate is the project's own command. `loop init` sets up no test or lint tools. If the project has no gate yet and the user wants one, set up the project's stack yourself with the user's consent, for example uv, ruff and pytest for a Python project, and write the commands into `.loop/project.md`. Run the gate once and make sure that it passes on `main`. Do not change the user's files without the user's consent.
8. Run `LOOP_PRINT_PROMPT=1 loop run coder` and `LOOP_PRINT_PROMPT=1 loop run reviewer` in the primary checkout, and search the output for `{{`. Make sure that no placeholder remains. Commit `.loop/project.md` and any gate setup, and push them to `main` with the user's consent, so that the worktrees get them.
9. If an agent runs on Codex, ask the user to open `codex` once in the primary checkout, trust the project and approve its hooks. A headless Codex session cannot do this step. Wait for the user's reply before you continue.
10. Run `loop layout` in the primary checkout. It opens the layout in Rex when `REX_BLOCK` is set. Outside Rex, it opens nothing, prints one block for each terminal, with a `cd` line and the command, and exits 0. Show those blocks to the user, who pastes each one into a new terminal. It stops with exit 1 while a loop of the project runs on this computer, and prints the PID of each loop.
11. Report the GitHub account, the engine and the model of each agent, and the loop tab name. Report the log directories `/tmp/<name>-<coder>-sessions` and `/tmp/<name>-<reviewer>-sessions`, with the agent names in lowercase. Remind the user that the loops find no work until a bead gets the spec ritual and an assignment to the coder. Tell the user that an interactive Claude Code or Codex session in the project explains the loop and helps with the jobs of the human. Point the user to "Turn a specification into beads" in the loop-engineering README for the breakdown of a specification into beads. Also tell the user that beads with the state label `loop:merge` wait for them: approve and merge the pull request, then run `bd close <id>` and `bd set-state <id> loop=done`. To hand a parked or escalated bead back to an agent, the user runs `loop resume`.

## Facts the commands depend on

- `bd init` uses the directory name as the default prefix. For `resolution-service`, bead IDs are `resolution-service-abc`. Short IDs are easier to read and type, so the prefix is a flag.
- `loop watch` gets the agent name from the log directory name. The per-project directories do not match its pattern, so `loop layout` passes `--agent`. `loop layout` also passes `--prefix` from `bead_prefix` in `.loop/loop.toml`, so the watchers match only this project's bead IDs.
- Git tracks only `.loop/project.md`, the prose that the team shares. `loop init` adds `.loop/*` and `!.loop/project.md` to `.gitignore`, so git ignores `.loop/loop.toml` and any local prompt override. The loops and the watchers read `.loop/` in the primary checkout, so the worktrees need no copy.
- `loop run` builds each prompt from the role prompt, then `.loop/project.md`, then the "Roles and paths" block with the values of `.loop/loop.toml`. The role prompt is `.loop/CODER.md` or `.loop/REVIEWER.md` when that file exists, else the prompt bundled in the package. `LOOP_OVERLAY` points it at another prose file, and `LOOP_OVERLAY=none` leaves the prose out. The block is always there.
- The loops read the prompts and `project.md` from the primary checkout, not from the worktrees, again before each session. Changes merged to `main` take effect at the next session.
- The reviewer comments on the pull request but does not approve it. The agents act as the account in `github_account` in `.loop/loop.toml`, usually the human's own account. GitHub does not let an account approve its own pull request. `.loop/project.md` lists the remote actions of each role under "Remote actions".
- If a tab named `<name> loop` already exists, `loop layout` refuses to run. If the calling tab already has watcher panes or a Beads pane, it also refuses to run. To restart, close the loop tab, both watcher panes and the Beads pane first.
- `loop layout` splits the calling pane, so the watchers take one third of that pane's height, not of the whole tab. The Beads pane takes one third of the width of the calling pane that remains below the watchers. Run it from a pane that fills the tab.
- The Beads pane runs `CLICOLOR_FORCE=1 bd list --status open,blocked,in_progress` every 5 seconds. It redraws only after the output changes. When the pane captures the output of `bd`, `bd` turns color off. CLICOLOR_FORCE=1 keeps the colors of `bd`. The header line shows the time of the last change, not the time of the last check.
