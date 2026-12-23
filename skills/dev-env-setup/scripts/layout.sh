#!/bin/bash
# Start both loops and their queues in their own tab, and both watchers and
# the beads list in the caller's tab, in the terminal manager of the caller:
#   loop tab:      coder queue (1/3) | reviewer queue (1/3)           (top)
#                  coder loop (2/3)  | reviewer loop (2/3)            (bottom)
#   caller's tab:  coder watcher (1/2)  | reviewer watcher (1/2)       (top third)
#                  calling pane (2/3)   | Beads (1/3)                  (bottom two thirds)
# Usage: layout.sh PROJECT_DIR
# The agent names, the worktree paths and the bead prefix come from
# .loop/loop.toml, through loop/config.py of the clone. layout.sh checks the
# file first and stops with the error of each key path when it is not valid.
# The engine and the model of [coder] and [reviewer] pick each agent's CLI and
# model. The environment variables CODER_ENGINE, CODER_MODEL, REVIEWER_ENGINE
# and REVIEWER_MODEL override them for one start. Both roles run on claude,
# codex, fw, agy or freehand. A missing or empty field gives the default: engine claude,
# model claude-opus-5-5 for the coder and claude-sonnet-5-5 for the reviewer
# on claude, so the reviewer reviews with a different model. On codex and agy
# the model has no default, and run.sh uses the CLI's default model. fw and
# freehand have no default model, so an agent on fw or freehand needs one.
# The environment picks the terminal manager: HERDR_ENV=1 selects Herdr, and a
# non-empty REX_BLOCK selects Rex. Herdr wins when both are set, because Herdr
# panes inside a Rex pane inherit REX_BLOCK. layout.sh keeps the checks, the
# arrangement and the commands, and sources layout-herdr.sh or layout-rex.sh,
# which make every call to the terminal manager. With neither, layout.sh runs
# the same checks, prints the command for each terminal and exits 0; it opens
# and starts nothing.
# Refuses to run while a run.sh loop of the project runs on this computer, in
# any terminal, and while a tab or pane of this layout exists.
set -euo pipefail

if [ "${HERDR_ENV:-}" = 1 ]; then
    TERMINAL=herdr
elif [ -n "${REX_BLOCK:-}" ]; then
    TERMINAL=rex
else
    TERMINAL=
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
LOOP_HOME="${LOOP_HOME:-$(cd "$SCRIPT_DIR/../../.." && pwd)}"
# shellcheck source=lib.sh
. "$SCRIPT_DIR/lib.sh"

PROJECT="$(cd "${1:?Usage: layout.sh PROJECT_DIR}" && pwd)"
NAME="$(basename "$PROJECT")"
LABEL="$NAME loop"

lower() { tr '[:upper:]' '[:lower:]' <<<"$1"; }

# The environment overrides the engines and the models for one start. Keep
# its values before the values of loop.toml replace them.
for v in CODER_ENGINE CODER_MODEL REVIEWER_ENGINE REVIEWER_MODEL; do
    printf -v "ENV_$v" '%s' "${!v:-}"
done
load_loop_config "$PROJECT/.loop/loop.toml" || exit 1

# Set ROLE_ENGINE and ROLE_MODEL for ROLE (CODER or REVIEWER). CLAUDE_MODEL
# is the role's default model on claude. A model in .loop/loop.toml belongs
# to the engine in that file, so an engine override in the environment does
# not take it. Usage: pick_engine ROLE CLAUDE_MODEL
pick_engine() {
    local engine_var="${1}_ENGINE" model_var="${1}_MODEL"
    local env_engine="ENV_${1}_ENGINE" env_model="ENV_${1}_MODEL"
    local file_engine="${!engine_var}" file_model="${!model_var}" engine model
    engine="${!env_engine:-$file_engine}"
    model="${!env_model}"
    if [ -z "$model" ] && [ "$engine" = "$file_engine" ]; then
        model="$file_model"
    fi
    check_engine "" "$1" "$engine" "$model" || exit 1
    case "$engine" in
        claude) model="${model:-$2}" ;;
        codex)
            command -v codex >/dev/null 2>&1 || { echo "ERROR: $engine_var=codex, but codex is not installed"; exit 1; }
            ;;
        agy)
            command -v agy >/dev/null 2>&1 || { echo "ERROR: $engine_var=agy, but agy is not installed"; exit 1; }
            ;;
        fw)
            command -v fw >/dev/null 2>&1 || { echo "ERROR: $engine_var=fw, but fw is not on PATH (usually ~/.local/bin/fw)"; exit 1; }
            ;;
        freehand)
            command -v freehand >/dev/null 2>&1 || { echo "ERROR: $engine_var=freehand, but freehand is not on PATH"; exit 1; }
            ;;
    esac
    printf -v "$engine_var" '%s' "$engine"
    printf -v "$model_var" '%s' "$model"
}
pick_engine CODER claude-opus-5-5
pick_engine REVIEWER claude-sonnet-5-5

# Per-project log directories, so two projects never share a current.jsonl.
# The names do not end in "<agent>-sessions", so the watchers get --agent.
CODER_LOG="/tmp/$NAME-$(lower "$CODER")-sessions"
REVIEWER_LOG="/tmp/$NAME-$(lower "$REVIEWER")-sessions"

for tree in "$CODER_WORKTREE" "$REVIEWER_WORKTREE"; do
    [ -e "$tree/.git" ] || { echo "ERROR: $tree missing; run worktrees.sh first"; exit 1; }
done

# One line when the clone has newer commits on loop/ than the installed harness.
# The check never stops the layout.
HARNESS_PATHS=$(harness_paths "$PROJECT/.loop")
drift_line "$PROJECT/.loop/HARNESS_VERSION" || true

LOOPS="$(project_loops "$PROJECT" .loop)"
if [ -n "$LOOPS" ]; then
    echo "ERROR: loops of this project are running; stop them first:"
    echo "$LOOPS"
    exit 1
fi

# Each pane's shell parses its command once more, so every value is quoted.
# printf %q keeps a space, a glob and an empty value as one argument, in bash
# and in zsh.
q() { printf '%q' "$1"; }
# Usage: watch_cmd LOG AGENT
watch_cmd() {
    echo "LOOP_LOG_DIR=$(q "$1") uv run .loop/watch.py --agent $(q "$2") --prefix $(q "$BEAD_PREFIX") --tui"
}
# Usage: queue_cmd AGENT
queue_cmd() { echo "$(q "$SCRIPT_DIR/queue.sh") --watch $(q "$1")"; }
# The loops read the primary's harness files, so prompt changes merged to
# main take effect without touching the worktrees.
# Usage: loop_cmd ENGINE MODEL LOG AGENT PROMPT
loop_cmd() {
    echo "LOOP_ENGINE=$(q "$1") LOOP_MODEL=$(q "$2") LOOP_STREAM_LOG=1 LOOP_SHOW_BEAD=1 LOOP_LOG_DIR=$(q "$3") $(q "$PROJECT/.loop/run.sh") $(q "$4") $(q "$PROJECT/.loop/$5")"
}
CODER_WATCH_CMD="$(watch_cmd "$CODER_LOG" "$CODER")"
REVIEWER_WATCH_CMD="$(watch_cmd "$REVIEWER_LOG" "$REVIEWER")"
CODER_QUEUE_CMD="$(queue_cmd "$CODER")"
REVIEWER_QUEUE_CMD="$(queue_cmd "$REVIEWER")"
CODER_CMD="$(loop_cmd "$CODER_ENGINE" "$CODER_MODEL" "$CODER_LOG" "$CODER" CODER.md)"
REVIEWER_CMD="$(loop_cmd "$REVIEWER_ENGINE" "$REVIEWER_MODEL" "$REVIEWER_LOG" "$REVIEWER" REVIEWER.md)"

# The beads list redraws only when it changes. bd list takes about 0.6 s, so a
# loop that clears first leaves the pane blank on every cycle. bd turns color
# off when it writes into a command substitution, so CLICOLOR_FORCE=1 keeps the
# colors. Set it on the bd call only, not for the whole pane shell.
BEADS_LOOP='clear; prev=; while true; do out=$(CLICOLOR_FORCE=1 bd list --status open,blocked,in_progress 2>&1); if [ "$out" != "$prev" ]; then clear; date "+updated %H:%M:%S"; printf "%s\n" "$out"; prev=$out; fi; sleep 5; done'

# No terminal manager: one block for each terminal, in the order to start
# them. Usage: print_block HEADING DIR COMMAND
print_block() {
    printf '==> %s\ncd %s\n%s\n\n' "$1" "$(q "$2")" "$3"
}
if [ -z "$TERMINAL" ]; then
    echo "No terminal manager found (HERDR_ENV is not 1 and REX_BLOCK is empty)."
    echo "Open a new terminal for each block below, in this order, and paste the"
    echo "lines under its heading."
    echo
    print_block "$CODER watcher" "$PROJECT" "$CODER_WATCH_CMD"
    print_block "$REVIEWER watcher" "$PROJECT" "$REVIEWER_WATCH_CMD"
    print_block "Beads" "$PROJECT" "$BEADS_LOOP"
    print_block "$CODER queue" "$PROJECT" "$CODER_QUEUE_CMD"
    print_block "$REVIEWER queue" "$PROJECT" "$REVIEWER_QUEUE_CMD"
    print_block "$CODER" "$CODER_WORKTREE" "$CODER_CMD"
    print_block "$REVIEWER" "$REVIEWER_WORKTREE" "$REVIEWER_CMD"
    exit 0
fi

# The adapters fail with this when the terminal manager returns no pane ID.
# Usage: need_pane_id PANE WHAT
need_pane_id() {
    [ -n "$1" ] || { echo "ERROR: $TERMINAL returned no pane ID for $2" >&2; return 1; }
}
# shellcheck source=layout-herdr.sh
. "$SCRIPT_DIR/layout-$TERMINAL.sh"
tm_refuse_existing "$LABEL"

# Loops: a tab of their own, side by side.
CODER_PANE=$(tm_new_tab "$LABEL" "$CODER_WORKTREE" "$CODER")
REVIEWER_PANE=$(tm_split "$CODER_PANE" right 50 "$REVIEWER_WORKTREE" "$REVIEWER")

# Queues: the top third, above each loop. Their working directory is the
# primary checkout, so bd reads its beads.
CODER_QUEUE=$(tm_split "$CODER_PANE" above 33 "$PROJECT" "$CODER queue")
REVIEWER_QUEUE=$(tm_split "$REVIEWER_PANE" above 33 "$PROJECT" "$REVIEWER queue")

# Watchers: the top third of the caller's tab, half each.
CODER_WATCH=$(tm_split "$CALLER_PANE" above 33 "$PROJECT" "$CODER watcher")
REVIEWER_WATCH=$(tm_split "$CODER_WATCH" right 50 "$PROJECT" "$REVIEWER watcher")
tm_focus_caller "$CODER_WATCH"
# Beads: the right third of the bottom area, beside the calling pane.
BEADS_PANE=$(tm_split "$CALLER_PANE" right 33 "$PROJECT" "Beads")

# Watchers first: they wait for current.jsonl, so nothing is missed. They
# match only this project's bead IDs. The queue panes start before the loops.
tm_run "$CODER_WATCH" "$CODER_WATCH_CMD"
tm_run "$REVIEWER_WATCH" "$REVIEWER_WATCH_CMD"
tm_run "$BEADS_PANE" "$BEADS_LOOP"
tm_run "$CODER_QUEUE" "$CODER_QUEUE_CMD"
tm_run "$REVIEWER_QUEUE" "$REVIEWER_QUEUE_CMD"
tm_run "$CODER_PANE" "$CODER_CMD"
tm_run "$REVIEWER_PANE" "$REVIEWER_CMD"

echo "opened tab '$LABEL'"
echo "  $CODER queue: $CODER_QUEUE   $REVIEWER queue: $REVIEWER_QUEUE"
echo "  $CODER: $CODER_PANE ($CODER_ENGINE)   $REVIEWER: $REVIEWER_PANE ($REVIEWER_ENGINE)"
echo "watchers in this tab"
echo "  $CODER watcher: $CODER_WATCH   $REVIEWER watcher: $REVIEWER_WATCH   Beads: $BEADS_PANE"
