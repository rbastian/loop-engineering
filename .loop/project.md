# Project

This section gives the facts about this project. The prompt above refers to it as "the Project section". The prompt also uses names that this section defines, for example "the gate", `$PRIMARY` and `$CODER`.

## What the project is

loop-engineering is the `loop` Python CLI and prompt package that runs two headless coding agents, a coder and a reviewer, as a team working through a beads queue. Developers install it with `uv tool install` (or pin per project via `uvx`) and set up projects with `loop init` / `/dev-env-setup`.

Do not change `.loop/`. It is this repository's live loop config/harness. Make every harness change in `src/loop/`, `tests/`, `docs/`, or `skills/`. Do not change `.beads/`, `.claude/`, `.codex/` or `.agents/`, and do not change the beads section of `CLAUDE.md` or `AGENTS.md`. `bd setup` writes those.

## Roles

`$CODER` is the agent that implements beads. `$REVIEWER` is the agent that reviews them. Each name is the bead assignee that the agent's loop polls for. `$HUMAN` is the bd assignee for the human's queues: merge approval and escalation. `BEAD_PREFIX` is the prefix of every bead ID in this project, and the watchers match bead IDs with it.

## GitHub and pull requests

`$CODER` pushes each branch to `origin` and opens a pull request against `main`. `$REVIEWER` reviews the branch and comments on the pull request. `$HUMAN` approves and merges it. `$BASE` is `origin/main`.

`GITHUB_ACCOUNT` is the GitHub account that `$CODER` and `$REVIEWER` use, for every `gh` command and every push. It is usually `$HUMAN`'s own account. The agents do not use separate bot accounts. `run.sh` pins this account at start: it exports the account's token as `GH_TOKEN`, and it checks that an SSH push uses the same account.

### Remote actions

This list is the only place that says what each role can do on the GitHub remote. An action that is not on the list is not allowed.

- `$CODER` can push its own `feat/` branches to `origin`. After a rebase, it pushes with `git push --force-with-lease`, never with a plain `--force`. It can open a pull request against `main` with `gh pr create`, and it can read pull requests with `gh pr view`.
- `$REVIEWER` can read pull requests with `gh pr view`, and it can post comments with `gh pr comment`. It does not push, approve, merge, close, edit or label a pull request on GitHub, and it does not delete branches. A GitHub account cannot approve its own pull request, so the review result is a comment, not `gh pr review --approve`.
- `$HUMAN` approves and merges pull requests, deletes remote branches, and changes anything else on the remote, for example the settings, the releases and the tags.
- No agent pushes to `main`, creates or deletes tags or releases, changes the repository settings, or closes a pull request that another author opened.

## Paths

`PRIMARY` is the primary checkout, which belongs to `$HUMAN`. `CODER_WORKTREE` is the worktree of `$CODER`. `REVIEWER_WORKTREE` is the worktree of `$REVIEWER`.

There are no exceptions to the rule that agents do not write in the primary checkout.

## Tech stack

- Python 3.13 (`src/loop/`), built with `hatchling` and run through `uv`. Uses Rich for watcher display.
- Markdown for the bundled prompts/templates (`src/loop/data/`), skills (`skills/`), `docs/loop.md`, and `README.md`.
- pytest, Hypothesis, and ruff (`tests/`).
- The CLI invokes `bd`, `git`, `gh`, `claude`, `codex`, `agy`, `fw`, `freehand`, `rex`, and `caffeinate` (macOS).

## Key directories

- `src/loop/`: the `loop` CLI package (`cli.py`, `config.py`, `run.py`, `watch.py`, `queue.py`, `layout.py`, `init.py`, `resume.py`, `resources.py`, `watcher/`, and bundled `data/`).
- `tests/`: the pytest + Hypothesis suite.
- `skills/`: Claude Code skills (`dev-env-setup`, `review-bead`).
- `docs/`: operating guide (`docs/loop.md`) and design notes.
- `.loop/`: this repository's live loop config/harness. Out of scope.

## Format commands and gate

Format commands:

```bash
uv run ruff format . && uv run ruff check --fix .
```

The gate:

```bash
uv run ruff format --check . && uv run ruff check . && uv run pytest -q
```

## External services

GitHub, through `gh` as the account `rbastian` and `git` over the `origin` remote. The human logs in. The code under test calls no service. If a bead needs a service and it is unavailable, follow "When Things Go Wrong".

## Review method (for the reviewer)

Always run the default method for your engine on every branch: the `/code-review` skill at high effort on `claude`, `codex exec review` on `codex`, `agy-review` on `agy`, or `freehand-review` on `freehand`. The checks below add to that method. They never replace it. In the `Review summary:` note, give the number of findings that the default method returned.

If the branch changes a bundled prompt in `src/loop/data/`, check that `docs/loop.md` and the top-level `README.md` still agree with it.
