#!/usr/bin/env bash
# Rewrite the expected output of the golden replay tests from their logs.
#
# For each <name>.jsonl here, writes <name>.replay.txt (watch.py --replay) and
# <name>.summary.json (watch.py --summary), in the environment that
# loop/tests/test_watch_golden.py runs them in. Runs from anywhere. An expected
# file changes only when a bead says so: review the diff before committing it.
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../../../.." && pwd)
log_dir=$(mktemp -d "${TMPDIR:-/tmp}/watch-golden.XXXXXX")
trap 'rm -rf "$log_dir"' EXIT

export TZ=UTC NO_COLOR=1 COLUMNS=120 LOOP_LOG_DIR="$log_dir"
export PATH="$here/bin:$PATH"

cd "$root"
for log in "$here"/*.jsonl; do
    name=$(basename "$log" .jsonl)
    rel="loop/tests/fixtures/watch/$name.jsonl"
    uv run --quiet loop/watch.py --file "$rel" --replay --agent Ralph --prefix lpe \
        >"$here/$name.replay.txt"
    uv run --quiet loop/watch.py --summary "$rel" --agent Ralph --prefix lpe \
        >"$here/$name.summary.json"
done
