#!/bin/bash
# The Rex adapter of layout.sh. layout.sh sources it when REX_BLOCK is set,
# and layout.sh calls no rex command itself. A pane is a Rex block, and the
# loop tab is a Rex window.
#   CALLER_PANE                   the pane that runs layout.sh
#   tm_refuse_existing TAB_LABEL  exit 1 when a tab or pane of the layout exists
#   tm_new_tab LABEL CWD PANE     open the loop tab without focus, label its
#                                 pane PANE and print its pane ID
#   tm_split ANCHOR DIR SIZE CWD LABEL
#                                 split ANCHOR: the new pane goes right, below
#                                 or above it, with SIZE percent of the space;
#                                 print the new pane ID
#   tm_run PANE COMMAND           run COMMAND in the shell of PANE
#   tm_focus_caller ABOVE         give the focus back to the calling pane;
#                                 ABOVE is the pane right above it
# tm_new_tab and tm_split fail through need_pane_id of layout.sh when rex
# returns no pane ID.
# Every call selects the session of the caller through REX_BLOCK, and reads
# the IDs from --json output. rex split --ratio is the percentage of the new
# block, and rex split --split=above places it directly, so Rex needs no swap.

CALLER_PANE="$REX_BLOCK"

tm_refuse_existing() {
    local blocks window queue
    if rex window ls -s "$REX_BLOCK" --json --short=false \
        | jq -e --arg l "$1" '.windows[] | select(.label == $l)' >/dev/null; then
        echo "ERROR: a window named '$1' already exists in this session; close it first"
        exit 1
    fi
    blocks="$(rex block ls -s "$REX_BLOCK" --json --short=false)"
    window="$(jq -r --arg b "$REX_BLOCK" '.blocks[] | select(.block_id == $b) | .window_id' <<<"$blocks")"
    if jq -e --arg w "$window" \
        '.blocks[] | select(.window_id == $w and (.label // "" | endswith(" watcher") or . == "Beads"))' \
        >/dev/null <<<"$blocks"; then
        echo "ERROR: this window already has watcher or Beads panes; close them first"
        exit 1
    fi
    queue="$(jq -r 'first(.blocks[] | select((.label // "") | endswith(" queue")) | .label) // empty' <<<"$blocks")"
    if [ -n "$queue" ]; then
        echo "ERROR: a pane named '$queue' already exists in this session; close it first"
        exit 1
    fi
}

tm_new_tab() {
    local block
    block=$(rex window new -s "$REX_BLOCK" --focus=false --cwd "$2" --json "$1" \
        | jq -r '.block_ids[0] // empty')
    need_pane_id "$block" "the window '$1'" || return 1
    rex block rename -s "$REX_BLOCK" "$block" "$3" >/dev/null || return 1
    echo "$block"
}

tm_split() {
    local block
    block=$(rex split -s "$REX_BLOCK" -b "$1" --split="$2" --ratio "$3" --cwd "$4" \
        --label "$5" --focus=false --json | jq -r '.block_ids[0] // empty')
    need_pane_id "$block" "the split of $1" || return 1
    echo "$block"
}

tm_run() {
    rex send -s "$REX_BLOCK" -b "$1" --submit "$2" >/dev/null
}

# The splits keep the focus, so this only makes sure that it is on the caller.
tm_focus_caller() {
    rex focus -s "$REX_BLOCK" "$REX_BLOCK" >/dev/null
}
