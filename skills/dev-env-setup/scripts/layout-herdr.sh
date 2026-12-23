#!/bin/bash
# The Herdr adapter of layout.sh. layout.sh sources it when HERDR_ENV is 1.
# layout-rex.sh defines the same names, and layout.sh calls no herdr or rex
# command itself. A pane is a Herdr pane, and the loop tab is a Herdr tab.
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
# tm_new_tab and tm_split fail when herdr returns no pane ID.

CALLER_PANE="$HERDR_PANE_ID"

tm_refuse_existing() {
    local panes queue
    if herdr tab list --workspace "$HERDR_WORKSPACE_ID" \
        | jq -e --arg l "$1" '.result.tabs[] | select(.label == $l)' >/dev/null; then
        echo "ERROR: a tab named '$1' already exists in this workspace; close it first"
        exit 1
    fi
    panes="$(herdr pane list --workspace "$HERDR_WORKSPACE_ID")"
    if jq -e --arg t "$HERDR_TAB_ID" \
        '.result.panes[] | select(.tab_id == $t and (.label // "" | endswith(" watcher") or . == "Beads"))' \
        >/dev/null <<<"$panes"; then
        echo "ERROR: this tab already has watcher or Beads panes; close them first"
        exit 1
    fi
    queue="$(jq -r 'first(.result.panes[] | select((.label // "") | endswith(" queue")) | .label) // empty' <<<"$panes")"
    if [ -n "$queue" ]; then
        echo "ERROR: a pane named '$queue' already exists in this workspace; close it first"
        exit 1
    fi
}

# Print PANE, or fail with an error when it is empty. Usage: need_pane_id PANE WHAT
need_pane_id() {
    [ -n "$1" ] || { echo "ERROR: herdr returned no pane ID for $2" >&2; return 1; }
    echo "$1"
}

tm_new_tab() {
    local pane
    pane=$(herdr tab create --workspace "$HERDR_WORKSPACE_ID" --cwd "$2" --label "$1" --no-focus \
        | jq -r '.result.root_pane.pane_id // empty')
    need_pane_id "$pane" "the tab '$1'" >/dev/null || return 1
    herdr pane rename "$pane" "$3" >/dev/null || return 1
    echo "$pane"
}

# herdr --ratio is the share that the existing pane keeps, and herdr splits
# only right or down. For "above", the anchor keeps the top SIZE percent, then
# the swap moves the new pane up there. Pane IDs follow their processes
# through a swap. A swap moves the focus to the new pane.
tm_split() {
    local direction=right keep=$((100 - $3)) ratio pane
    case "$2" in
        below) direction=down ;;
        above) direction=down keep=$3 ;;
    esac
    ratio=$(printf '0.%02d' "$keep")
    ratio=${ratio%0}
    pane=$(herdr pane split "$1" --direction "$direction" --ratio "$ratio" --cwd "$4" --no-focus \
        | jq -r '.result.pane.pane_id // empty')
    need_pane_id "$pane" "the split of $1" >/dev/null || return 1
    if [ "$2" = above ]; then
        herdr pane swap --source-pane "$pane" --target-pane "$1" >/dev/null || return 1
    fi
    herdr pane rename "$pane" "$5" >/dev/null || return 1
    echo "$pane"
}

tm_run() {
    herdr pane run "$1" "$2" >/dev/null
}

# The swap of an "above" split left the focus on the pane above the caller.
tm_focus_caller() {
    herdr pane focus --direction down --pane "$1" >/dev/null
}
