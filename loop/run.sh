#!/bin/bash
# Reusable agent loop. Run from the target repo (or worktree).
# Usage: run.sh [AGENT_NAME] [PROMPT_FILE]
#   AGENT_NAME  — bd assignee filter (default: Ralph)
#   PROMPT_FILE — prompt file path, relative to cwd (default: CODER.md)
#
# This launcher starts run.py beside it through uv. run.py holds the loop, and
# its docstring describes the LOOP_* variables, loop.toml, the Telegram
# messages and the GitHub account. uv passes INT, TERM and HUP to run.py and
# returns its exit code, so the launcher needs no signal code.
set -euo pipefail

# run.py, watch.py, notify.py and config.py sit beside this script, in the
# primary checkout's .loop/ folder.
HARNESS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if ! command -v uv >/dev/null 2>&1; then
    echo "ERROR: uv is required to read $HARNESS_DIR/loop.toml (brew install uv)"
    exit 1
fi
exec uv run --quiet "$HARNESS_DIR/run.py" "$@"
