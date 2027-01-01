#!/bin/bash
# Functions that bootstrap.sh, update.sh and layout.sh share. Source this file.
# It sets no shell options and runs nothing by itself. bash 3.2 and BSD tools.

INTERACTIVE_BEGIN='<!-- BEGIN LOOP INTERACTIVE -->'
INTERACTIVE_END='<!-- END LOOP INTERACTIVE -->'

# Fill the name placeholders of a template: interactive.template.md or
# project.template.md. Usage: fill_names TEMPLATE CODER REVIEWER HUMAN >OUT
fill_names() {
    sed -e "s#{{CODER}}#$2#g" -e "s#{{REVIEWER}}#$3#g" -e "s#{{HUMAN}}#$4#g" "$1"
}

# The same awk rule finds the section everywhere: it starts at a BEGIN marker
# line and ends at the next END marker line.
# Fails when DOC has a BEGIN marker line with no END marker line after it.
interactive_markers_ok() {
    awk -v begin="$INTERACTIVE_BEGIN" -v end="$INTERACTIVE_END" '
        !inside && $0 == begin { inside = 1; next }
        inside && $0 == end { inside = 0 }
        END { exit inside }
    ' "$1"
}

# Print each line of DOC outside the interactive section as NUMBER: LINE.
lines_outside_section() {
    awk -v begin="$INTERACTIVE_BEGIN" -v end="$INTERACTIVE_END" '
        !inside && $0 == begin { inside = 1; next }
        inside { if ($0 == end) inside = 0; next }
        { print FNR ": " $0 }
    ' "$1"
}

# Put the rendered SECTION file into DOC and print what it did.
# Usage: install_interactive DOC SECTION keep|replace
# A missing DOC becomes a copy of SECTION. A DOC without a section gets one
# after its first H1 outside a code fence and before any beads block, or at
# the top if there is none. A DOC with a section keeps it (keep), or gets the
# text between the markers replaced (replace). Text outside the markers never
# changes.
install_interactive() {
    local doc="$1" section="$2" mode="$3" done replace=0
    if [ ! -f "$doc" ]; then
        cp "$section" "$doc"
        echo "wrote $doc with the interactive section"
        return 0
    fi
    if grep -qxF "$INTERACTIVE_BEGIN" "$doc"; then
        if [ "$mode" = keep ]; then
            echo "$doc holds the interactive section; keeping it"
            return 0
        fi
        done="refreshed the interactive section in"
        replace=1
    else
        done="added the interactive section to"
    fi
    # A section between the markers is replaced in place. Without one, pass 1
    # finds the first H1 outside a code fence and before any beads block, and
    # pass 2 puts the section after it, or at the top if there is none.
    awk -v section="$section" -v begin="$INTERACTIVE_BEGIN" -v end="$INTERACTIVE_END" -v replace="$replace" '
        function emit(line) {
            while ((getline line <section) > 0) print line
            close(section)
        }
        NR == FNR {
            if (stop || replace) next
            if ($0 ~ /^(```|~~~)/) fence = !fence
            else if (!fence && $0 ~ /^<!-- BEGIN BEADS/) stop = 1
            else if (!fence && $0 ~ /^# /) { h1 = FNR; stop = 1 }
            next
        }
        replace {
            if (!inside && $0 == begin) { emit(); inside = 1; next }
            if (inside) { if ($0 == end) inside = 0; next }
            print
            next
        }
        FNR == 1 && !h1 { emit(); print "" }
        skip && $0 == "" { next }
        skip { print ""; skip = 0 }
        { print }
        FNR == h1 { print ""; emit(); skip = 1 }
    ' "$doc" "$doc" >"$doc.tmp"
    if cmp -s "$doc" "$doc.tmp"; then
        rm -f "$doc.tmp"
        echo "$doc holds the current interactive section"
    else
        mv "$doc.tmp" "$doc"
        echo "$done $doc"
    fi
}

# Fails unless $1 is a git repository with at least one commit.
clone_has_commit() {
    git -C "$1" rev-parse --verify -q HEAD >/dev/null 2>&1
}

# Fails when loop/ in the clone at $1 has uncommitted changes.
clone_clean() {
    [ -z "$(git -C "$1" status --porcelain -- loop/)" ]
}

# Write the version stamp FILE for the clone at HOME: the clone's HEAD and its
# path, and dirty=1 when loop/ in the clone has uncommitted changes.
# Usage: write_stamp FILE HOME
write_stamp() {
    {
        echo "commit=$(git -C "$2" rev-parse HEAD)"
        echo "clone=$2"
        clone_clean "$2" || echo "dirty=1"
    } >"$1"
}

# Add the rules that ignore the installed harness to GITIGNORE, when it lacks
# them. Only .loop/project.md stays tracked. Fails when GITIGNORE has them
# already. Usage: add_loop_ignore GITIGNORE
add_loop_ignore() {
    if grep -qxF '.loop/*' "$1" 2>/dev/null && grep -qxF '!.loop/project.md' "$1"; then
        return 1
    fi
    [ -s "$1" ] && echo >>"$1"
    printf '%s\n' '# Installed loop harness; only project.md is shared' '.loop/*' '!.loop/project.md' >>"$1"
}

# One KEY=value line of FILE, a stamp such as .loop/HARNESS_VERSION. Prints
# nothing when it has none. Usage: key_value FILE KEY
key_value() {
    sed -n "s/^$2=//p" "$1" 2>/dev/null | head -1
}

# Run loop/config.py of the clone at LOOP_HOME. Usage: config_py ARGS...
config_py() {
    uv run --quiet "$LOOP_HOME/loop/config.py" "$@"
}

# Set the shell variables that config.py export prints (CODER, REVIEWER,
# HUMAN, CODER_WORKTREE and the others) from FILE, a loop.toml.
# When FILE is not valid, config.py prints each error with its key path, and
# the function prints one more line and fails. Usage: load_loop_config FILE
load_loop_config() {
    local values
    if ! values=$(config_py --file "$1" export); then
        echo "ERROR: $1 is not valid; fix the errors above"
        return 1
    fi
    eval "$values"
}

# The shell names of the KEY=value lines of an old .loop/project.md, as an
# extended regular expression. SHIP_MODE is not in loop.toml any more, but
# update.sh still strips its old line.
LOOP_KEYS_RE='CODER|REVIEWER|HUMAN|CODER_ENGINE|CODER_MODEL|REVIEWER_ENGINE|REVIEWER_MODEL|BEAD_PREFIX|SHIP_MODE|GITHUB_ACCOUNT|PRIMARY|CODER_WORKTREE|REVIEWER_WORKTREE'

# Print one TOML table: the [TABLE] line, then KEY = "value" for each
# VARIABLE=KEY pair whose shell variable is set. An unset variable leaves its
# key out, so that config.py applies the default or reports the missing key.
# Usage: toml_table TABLE VARIABLE=KEY...
toml_table() {
    local pair var
    echo "[$1]"
    shift
    for pair in "$@"; do
        var="${pair%%=*}"
        [ -n "${!var+x}" ] || continue
        printf '%s = "%s"\n' "${pair#*=}" "$(printf '%s' "${!var}" | sed 's/[\\"]/\\&/g')"
    done
}

# Write FILE, a loop.toml, from the shell variables that config.py export
# names. Usage: write_loop_toml FILE
write_loop_toml() {
    {
        toml_table project PRIMARY=primary BEAD_PREFIX=bead_prefix HUMAN=human
        echo
        toml_table ship GITHUB_ACCOUNT=github_account
        echo
        toml_table coder CODER=name CODER_ENGINE=engine CODER_MODEL=model CODER_WORKTREE=worktree
        echo
        toml_table reviewer REVIEWER=name REVIEWER_ENGINE=engine REVIEWER_MODEL=model REVIEWER_WORKTREE=worktree
    } >"$1"
}

# The names in a harness-files list, on one line with one space between
# them. Blank lines and lines that start with # are ignored.
# Usage: harness_files FILE
harness_files() {
    local name list=""
    while read -r name || [ -n "$name" ]; do
        case "$name" in '' | '#'*) continue ;; esac
        list="$list${list:+ }$name"
    done <"$1"
    echo "$list"
}

# The paths in the loop-engineering clone whose commits count as drift for
# the harness installed in DIR: loop/<name> for each line of
# DIR/harness-files, plus loop/interactive.template.md, which update.sh renders
# into CLAUDE.md and AGENTS.md, and skills/review-bead, which it installs into
# .claude/. Without the list (an install from before loop/harness-files),
# every commit under loop/ or skills/review-bead counts. harness_paths in
# loop/run.py returns the same text, and a test checks that the two agree.
# Usage: HARNESS_PATHS=$(harness_paths DIR)
harness_paths() {
    local name list="loop/interactive.template.md skills/review-bead"
    [ -f "$1/harness-files" ] || {
        echo loop skills/review-bead
        return 0
    }
    while read -r name || [ -n "$name" ]; do
        case "$name" in '' | '#'*) continue ;; esac
        list="$list loop/$name"
    done <"$1/harness-files"
    echo "$list"
}

# The drift line for the stamp FILE, or nothing when the harness is current.
# A missing stamp or clone, or a commit that the clone lacks, prints nothing.
# drift_line in loop/run.py returns the same text, because it cannot source
# this file. A test checks that the two agree.
drift_line() {
    local commit clone count
    commit=$(sed -n 's/^commit=//p' "$1" 2>/dev/null | head -1)
    clone=$(sed -n 's/^clone=//p' "$1" 2>/dev/null | head -1)
    [ -n "$commit" ] && [ -d "$clone" ] || return 0
    count=$(git -C "$clone" rev-list --count "$commit..HEAD" -- $HARNESS_PATHS 2>/dev/null) || return 0
    case "$count" in 0) return 0 ;; 1) count="1 commit" ;; *) count="$count commits" ;; esac
    echo "harness is $count behind loop-engineering; run update.sh"
}

# The review-bead skill and its cold-reader agent: the source paths in the
# clone, and the installed paths in a project.
REVIEW_BEAD_SKILL=skills/review-bead/SKILL.md
REVIEW_BEAD_AGENT=skills/review-bead/agents/cold-reader.md
REVIEW_BEAD_SKILL_DEST=.claude/skills/review-bead/SKILL.md
REVIEW_BEAD_AGENT_DEST=.claude/agents/cold-reader.md

# Print an error for each review-bead source file that the clone at LOOP_HOME
# lacks, and fail when one is missing.
review_bead_sources_ok() {
    local f ok=0
    for f in "$REVIEW_BEAD_SKILL" "$REVIEW_BEAD_AGENT"; do
        [ -f "$LOOP_HOME/$f" ] || { echo "ERROR: $LOOP_HOME/$f not found (set LOOP_HOME)"; ok=1; }
    done
    return "$ok"
}

# Copy the review-bead skill and its cold-reader agent from the clone at
# LOOP_HOME into .claude/ of the project at PROJECT, replace what is there,
# and print each file it wrote. When coder.engine in TOML is claude and
# coder.model is set, the agent gets model: <coder.model>. Else the line
# goes, and the agent runs on the session's model. Commits nothing.
# Usage: install_review_bead PROJECT TOML
install_review_bead() {
    local engine model
    engine=$(config_py --file "$2" get coder.engine) || return 1
    model=$(config_py --file "$2" get coder.model) || return 1
    mkdir -p "$1/${REVIEW_BEAD_SKILL_DEST%/*}" "$1/${REVIEW_BEAD_AGENT_DEST%/*}"
    cp "$LOOP_HOME/$REVIEW_BEAD_SKILL" "$1/$REVIEW_BEAD_SKILL_DEST"
    echo "wrote $REVIEW_BEAD_SKILL_DEST"
    # valid_model allows no # in a model, so it is safe as the sed delimiter.
    if [ "$engine" = claude ] && [ -n "$model" ]; then
        sed "s#^model: {{CODER_MODEL}}\$#model: $model#" "$LOOP_HOME/$REVIEW_BEAD_AGENT"
    else
        sed '/^model: {{CODER_MODEL}}$/d' "$LOOP_HOME/$REVIEW_BEAD_AGENT"
    fi >"$1/$REVIEW_BEAD_AGENT_DEST"
    echo "wrote $REVIEW_BEAD_AGENT_DEST"
}

# Succeeds when MODEL is safe to write into .loop/loop.toml and into a pane
# command: letters, digits and . _ : / @ - [ ], for example
# deepseek-flash-latest[1m]. An empty MODEL passes. Usage: valid_model MODEL
valid_model() {
    local re='^[][A-Za-z0-9._:/@-]*$'
    [[ "$1" =~ $re ]]
}

# Check the engine and the model of one agent, ROLE CODER or REVIEWER. Both
# roles can run on claude, codex, fw, agy or freehand. fw and freehand have no
# default model. PREFIX goes before the variable names in the errors: LOOP_
# for bootstrap.sh, empty for layout.sh. Prints the error and fails.
# Usage: check_engine PREFIX ROLE ENGINE MODEL
check_engine() {
    local engine_var="$1${2}_ENGINE" model_var="$1${2}_MODEL" engines
    engines="claude codex fw agy freehand"
    case " $engines " in
        *" $3 "*) ;;
        *) echo "ERROR: $engine_var must be one of: $engines (got: $3)"; return 1 ;;
    esac
    if ! valid_model "$4"; then
        echo "ERROR: $model_var must be letters, digits and . _ : / @ - [ ] (got: $4)"
        return 1
    fi
    if [ "$3" = fw ] && [ -z "$4" ]; then
        echo "ERROR: $engine_var=fw needs $model_var, for example deepseek-flash-latest[1m]"
        return 1
    fi
    if [ "$3" = freehand ] && [ -z "$4" ]; then
        echo "ERROR: $engine_var=freehand needs $model_var, for example claude-opus-5-5"
        return 1
    fi
}

# Print one line for each run.sh loop of the project at PROJECT, with the
# harness installed in PROJECT/INSTALL, on this computer. A candidate has
# run.sh (bare or as a path) as its first word, or as its second word after
# bash or sh (including login shells). run.sh execs uv run .loop/run.py, so a
# loop of the new form is a process whose first word is python* or Python*
# and whose second word ends in /.loop/run.py; its uv parent does not count.
# A loop of the old form still shows run.sh. It belongs to this project if
# its arguments name the install or its cwd is in a worktree. Loops of other
# projects and loops on other computers do not count. It never stops a
# process. Usage: project_loops PROJECT INSTALL
project_loops() (
    project="$1" install="$2"
    project_real="$(cd "$project" && pwd -P)"
    tmp="$(mktemp -d)"
    trap 'rm -rf "$tmp"' EXIT
    candidates="$tmp/candidates" cwds="$tmp/cwds"
    : >"$candidates"
    ps -Ao pid=,args= | while read -r pid args; do
        read -r first second _ <<<"$args"
        case "${first##*/}" in
            python* | Python*)
                case "$second" in */.loop/run.py) ;; *) continue ;; esac
                ;;
            *)
                case "${first##*/}" in
                    bash | sh | -bash | -sh) script="$second" ;;
                    *) script="$first" ;;
                esac
                case "$script" in run.sh | */run.sh) ;; *) continue ;; esac
                ;;
        esac
        case "$args" in
            *"$project/$install/"* | *"$project_real/$install/"*) echo "  PID $pid: $args" ;;
            *) echo "$pid $args" >>"$candidates" ;;
        esac
    done
    [ -s "$candidates" ] || exit 0
    # The working directory of every other loop, as "PID CWD" lines, from
    # /proc on Linux or one lsof call on macOS.
    if [ -d /proc/self ]; then
        while read -r pid args; do
            cwd="$(readlink "/proc/$pid/cwd" 2>/dev/null)" && echo "$pid $cwd"
        done <"$candidates" >"$cwds" || true
    else
        lsof -a -d cwd -Fpn -p "$(cut -d' ' -f1 "$candidates" | paste -sd, -)" 2>/dev/null \
            | awk '/^p/ { pid = substr($0, 2) } /^n/ { print pid " " substr($0, 2) }' >"$cwds" || true
    fi
    trees="$(git -C "$project" worktree list --porcelain 2>/dev/null | sed -n 's/^worktree //p' \
        | while IFS= read -r tree; do (cd "$tree" 2>/dev/null && pwd -P) || true; done)"
    while read -r pid cwd; do
        while IFS= read -r tree; do
            [ -n "$tree" ] || continue
            case "$cwd/" in
                "$tree/"*)
                    echo "  PID $pid in $cwd: $(sed -n "s/^$pid //p" "$candidates")"
                    break
                    ;;
            esac
        done <<<"$trees"
    done <"$cwds"
)
