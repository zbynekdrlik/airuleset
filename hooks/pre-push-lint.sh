#!/usr/bin/env bash
set -euo pipefail

# Hook: PreToolUse (Bash matcher)
# Blocks git push if local lint checks fail.
# Exit code 2 = block the tool call.

# Read the tool payload from STDIN (current CC contract; $TOOL_INPUT is the dead
# old env var, kept as fallback). See block-sensitive-staging.sh for the rationale.
PAYLOAD=$(cat 2>/dev/null || echo "")
[ -z "$PAYLOAD" ] && PAYLOAD="${TOOL_INPUT:-}"
INPUT=$(printf '%s' "$PAYLOAD" | python3 -c 'import json,sys
try: print(json.load(sys.stdin).get("tool_input",{}).get("command","") or "")
except Exception: pass' 2>/dev/null || echo "")
[ -z "$INPUT" ] && INPUT="$PAYLOAD"

# #682: Claude Code surfaces ONLY stderr to the model on a PreToolUse deny
# (exit 2); stdout is invisible (transcript-only). Every explanation this
# hook prints is a block reason or a diagnostic warning -- it has no
# machine-readable stdout contract -- so route all of fd1 to stderr, and
# the model reads WHY the call was blocked instead of "No stderr output".
# Command substitutions capture their own stdout and are unaffected.
exec 1>&2

# Only act on REAL `git push` commands. Strip quoted substrings FIRST so a
# command that merely CONTAINS the words "git push" inside a commit message,
# echo string, or file path does NOT falsely trigger the lint (that bug wrongly
# blocked/stalled non-push commands like `git commit -m "...git push..."`).
CMD_NOQUOTES=$(printf '%s' "$INPUT" | sed "s/'[^']*'//g; s/\"[^\"]*\"//g")
if ! grep -qE <<<"$CMD_NOQUOTES" 'git([[:space:]]+-[^[:space:]]+)*[[:space:]]+push([[:space:]]|$)'; then
    PUSH_REGEX_HIT=0
else
    PUSH_REGEX_HIT=1
fi

# #503 -- a durability BACKUP push to the refs/autopilot-wip/* namespace (the
# ONE push a worktree worker makes, to survive a lost worktree) triggers NO CI
# (a push to any ref outside refs/heads/*/refs/tags/* fires no GitHub Actions
# workflow), so this lint gate -- which exists solely to keep a CI-triggering
# push clean -- must not block it. A mid-work snapshot is legitimately
# lint-dirty; the backup's whole job is to preserve it AS-IS. Anchor on the push
# DESTINATION refspec (`:refs/autopilot-wip/` or `--delete`/`-d refs/autopilot-wip/`),
# NOT a bare substring anywhere in the command -- a real push whose commit
# message / echo merely MENTIONS the namespace must stay gated (#503 review).
grep -qE <<<"$INPUT" ':refs/autopilot-wip/|(--delete|[[:space:]]-d)[[:space:]]+refs/autopilot-wip/' && exit 0

# #1491 -- lint the directory the push RUNS in, not the session cwd. A
# worktree push is `cd <wt> && git push` or `git -C <wt> push`; the hook runs
# in the session cwd (another checkout, another branch), so judging git state
# there linted 3296 unrelated files on david7@subdev. push_dir.py tracks `cd`
# and `-C` up to the first `git push` (shared tokenizer, git_write_classify).
_HOOK_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"   # before any cd
START_CWD=$(printf '%s' "$PAYLOAD" | python3 -c 'import json,sys
try: print(json.load(sys.stdin).get("cwd","") or "")
except Exception: pass' 2>/dev/null || echo "")
[ -z "$START_CWD" ] && START_CWD="$PWD"
PUSH_DIR=$(printf '%s' "$INPUT" | python3 "$_HOOK_DIR/push_dir.py" - "$START_CWD" 2>/dev/null || echo "")
if [ -n "$PUSH_DIR" ]; then
    cd "$PUSH_DIR" 2>/dev/null || exit 0
elif [ "$PUSH_REGEX_HIT" -ne 1 ]; then
    exit 0
fi

# #1491 -- a linter's output becomes the deny reason the model reads. Uncapped,
# one failing push put 12 MB into the david7 session and killed its context.
# Print the first 40 and last 5 lines and how many were cut.
_capped() {
    local out rc=0 n
    out=$("$@" 2>&1) || rc=$?
    n=$(printf '%s\n' "$out" | wc -l)
    if [ "$n" -le 50 ]; then
        printf '%s\n' "$out"
    else
        head -n 40 <<<"$out"
        echo "... $((n - 45)) more lines (run the linter yourself to see them all) ..."
        printf '%s\n' "$out" | tail -n 5
    fi
    return "$rc"
}

# Must be in a git repo
if ! git rev-parse --is-inside-work-tree &>/dev/null; then
    exit 0
fi

# Detect project type and run appropriate linters
FAILED=0

# #218 -- `git diff --name-only` always returns paths ROOT-relative,
# regardless of this hook's own process cwd. On a nested-repo layout (git
# root at the repo top, the actual project one level down -- pyproject.toml
# lives in a subdirectory, not at the root) this hook's cwd is that
# subdirectory, so a root-relative path piped straight into a linter is
# resolved against the WRONG base and silently doesn't exist. Resolve the
# git root once here and make every changed-file path ABSOLUTE before
# handing it to a linter -- correct regardless of which directory the hook
# itself is running from.
GIT_ROOT="$(git rev-parse --show-toplevel 2>/dev/null || pwd)"

# Rust project (Cargo.toml exists)
if [ -f "Cargo.toml" ]; then
    echo "Pre-push lint: checking Rust formatting..."
    if ! _capped cargo fmt --all --check; then
        echo ""
        echo "BLOCKED: cargo fmt check failed. Run 'cargo fmt --all' to fix."
        FAILED=1
    fi
    # NOTE: clippy is NOT run here — it compiles the project (10-20GB).
    # Clippy runs on CI only. Project CLAUDE.md can override this.
fi

# Python project (pyproject.toml or setup.py or *.py in root)
if [ -f "pyproject.toml" ] || [ -f "setup.py" ]; then
    if command -v ruff &>/dev/null; then
        # #951 item 2: detect CI-pinned ruff version and compare to local.
        # When they differ AND the repo does NOT pin its own `select =`
        # rule set, the failure MAY be version-specific.  Re-run with
        # --select E4,E7,E9,F (ruff's default rules).  If THAT also
        # fails -> BLOCK.  Only findings outside E4,E7,E9,F (from
        # extend-select/per-file config) -> allowed (CI is the authority
        # for those).  A repo WITH a `select =` pin (pyproject.toml,
        # ruff.toml, or .ruff.toml) controls its results across versions,
        # so no concession applies — BLOCK unconditionally.
        # #1479 review: the pin is looked up only when ruff found something
        # (`_ci_ruff_pin` below), so a clean push pays nothing for the scan.
        _ROOT_REAL=$(realpath -e -- "$GIT_ROOT" 2>/dev/null || printf '%s' "$GIT_ROOT")
        _WF_DIR="${GIT_ROOT}/.github/workflows"
        # A file is read only when it resolves to a regular file inside the
        # repo: never a symlink out of it, never a FIFO or a device (/dev/zero
        # named as a workflow hung the hook).
        _in_repo_file() {
            local _r
            _r=$(realpath -e -- "$1" 2>/dev/null) || return 1
            case "$_r" in
                "$_ROOT_REAL"/*) [ -f "$_r" ] ;;
                *) return 1 ;;
            esac
        }
        # The text of a file without its `#` comments (whole-line and trailing).
        _code_lines() {
            grep -vE '^[[:space:]]*#' -- "$1" 2>/dev/null \
                | sed -E 's/[[:space:]]+#.*$//' || true
        }
        # The first ruff pin in a file: `ruff==X.Y.Z` (pip) or `ruff@X.Y.Z`
        # (uvx), never part of another name (`pytest-ruff==`), never in a comment.
        _ruff_pin_in() {
            _code_lines "$1" \
                | grep -oE '(^|[^A-Za-z0-9_.-])ruff(==|@)[0-9]+\.[0-9]+\.[0-9]+' \
                | head -1 | sed -E 's/.*ruff(==|@)//' || true
        }
        # BLUE-1: ci.yml (the canonical workflow name) first, then the others.
        _WFS=()
        if _in_repo_file "${_WF_DIR}/ci.yml"; then _WFS+=("${_WF_DIR}/ci.yml"); fi
        for _WF in "${_WF_DIR}"/*.yml "${_WF_DIR}"/*.yaml; do
            if [ "$_WF" != "${_WF_DIR}/ci.yml" ] && _in_repo_file "$_WF"; then
                _WFS+=("$_WF")
            fi
        done
        # #1479/#1480: the pin may also live in a script a workflow runs
        # (odoo-erp: ci.yml -> `bash scripts/ci/ruff-lint.sh` -> `pip install
        # ruff==0.15.22`). Per workflow in order (ci.yml first): its own code
        # lines, then the scripts they name, relative to the repo root or to a
        # `working-directory:` of that workflow (a `$GITHUB_WORKSPACE/` or
        # `${{ github.workspace }}/` prefix is stripped). ci.yml's script beats
        # a formatter step's inline pin in another workflow (review 2).
        _ci_ruff_pin() {
            local _WF _PIN _SCRIPT _CAND _WDS
            for _WF in "${_WFS[@]+"${_WFS[@]}"}"; do
                _PIN=$(_ruff_pin_in "$_WF")
                if [ -n "$_PIN" ]; then printf '%s' "$_PIN"; return 0; fi
                _WDS=$(_code_lines "$_WF" | sed -nE \
                    "s/^[[:space:]-]*working-directory:[[:space:]]*[\"']?([A-Za-z0-9_./-]+)[\"']?[[:space:]]*\$/\\1/p" || true)
                while IFS= read -r _SCRIPT; do
                    _SCRIPT="${_SCRIPT#./}"
                    _SCRIPT="${_SCRIPT#GITHUB_WORKSPACE/}"
                    _SCRIPT="${_SCRIPT#/}"
                    case "$_SCRIPT" in ""|*..*) continue ;; esac
                    while IFS= read -r _CAND; do
                        [ -n "$_CAND" ] || continue
                        if _in_repo_file "${GIT_ROOT}/${_CAND}"; then
                            _PIN=$(_ruff_pin_in "${GIT_ROOT}/${_CAND}")
                            if [ -n "$_PIN" ]; then printf '%s' "$_PIN"; return 0; fi
                        fi
                    done < <(printf '%s\n' "$_SCRIPT"
                             printf '%s\n' "$_WDS" | sed -e '/^$/d' -e 's|^\./||' -e '/\.\./d' \
                                 -e "s|/*\$|/${_SCRIPT}|")
                done < <(_code_lines "$_WF" | grep -oE '[A-Za-z0-9_./-]+\.(sh|bash|py)\b' \
                             | awk '!seen[$0]++' || true)
            done
            return 0
        }
        # A `select` in ANY ruff config between a changed file and the repo
        # root pins that file's rule set (odoo-erp services/*/pyproject.toml:
        # ruff reads the nearest config), so such a file gets no concession.
        # ruff also spells it `lint.select =` or `lint = { select = ... }`, and
        # `extend = <config>` inherits one: each counts (review 2).
        _select_pinned() {
            local _D _CFG
            _D=$(dirname -- "$1")
            while :; do
                for _CFG in "$_D/pyproject.toml" "$_D/ruff.toml" "$_D/.ruff.toml"; do
                    if [ -f "$_CFG" ] && grep -qE \
                        -e '^\s*(lint\.)?select\s*=' -e '^\s*extend\s*=' \
                        -e '^\s*lint\s*=\s*\{.*\bselect\s*=' "$_CFG" 2>/dev/null; then
                        return 0
                    fi
                done
                case "$_D" in "$GIT_ROOT"|/|.) return 1 ;; esac
                _D=$(dirname -- "$_D")
            done
        }

        # Lint ONLY the Python files this push introduces — NEVER `ruff check .`
        # over the whole repo. A blanket whole-repo check false-positives on
        # pre-existing tech debt the pusher didn't touch (and that CI may not even
        # gate), wrongly blocking every push. The hook's job is "don't push NEW
        # lint errors", not "the entire repo must be clean".
        #
        # #951: the range must be THREE-DOT against the PR TARGET (the branch
        # this work merges into), not TWO-DOT against @{u}. Two-dot diffs the
        # two TIPS — after `git merge origin/develop` it includes files that
        # came FROM upstream (already linted upstream) and falsely blocks. The
        # three-dot range `BASE_REF...HEAD` diffs from the merge-base and gives
        # exactly "files changed on MY side". Same PR-target base resolution
        # as pre-push-test-check.sh / block-test-skips.sh (#847/#909).
        DEFAULT_BRANCH=$(git symbolic-ref refs/remotes/origin/HEAD 2>/dev/null \
            | sed 's@^refs/remotes/origin/@@' || echo "main")
        CUR_BRANCH=$(git rev-parse --abbrev-ref HEAD 2>/dev/null || echo "HEAD")
        BASE_REF="origin/${DEFAULT_BRANCH}"
        _CASE_RESOLVED=false
        case "$CUR_BRANCH" in
            HEAD|"$DEFAULT_BRANCH"|staging) ;;
            develop)
                # #1491: on a fork stream origin is the developer's stale fork;
                # upstream/staging wins when both exist (the #847 rule).
                if git rev-parse -q --verify upstream/staging >/dev/null && \
                   git rev-parse -q --verify origin/staging >/dev/null; then
                    BASE_REF="upstream/staging"
                    _CASE_RESOLVED=true
                elif git rev-parse -q --verify origin/staging >/dev/null; then
                    BASE_REF="origin/staging"
                    _CASE_RESOLVED=true
                fi ;;
            *)
                for CAND in develop dev; do
                    if [ "$CAND" != "$CUR_BRANCH" ]; then
                        # #847: prefer upstream/<CAND> on fork-no-merge streams
                        # (origin = personal fork, stale) when BOTH exist.
                        if git rev-parse -q --verify "upstream/${CAND}" >/dev/null && \
                           git rev-parse -q --verify "origin/${CAND}" >/dev/null; then
                            BASE_REF="upstream/${CAND}"
                            _CASE_RESOLVED=true
                            break
                        elif git rev-parse -q --verify "origin/${CAND}" >/dev/null; then
                            BASE_REF="origin/${CAND}"
                            _CASE_RESOLVED=true
                            break
                        fi
                    fi
                done ;;
        esac
        # #909/#951: fallbacks when the case block found nothing (new-branch-
        # push). NOTE: the origin/<branch> override that block-test-skips.sh
        # applies for per-added-line semantics is deliberately OMITTED here.
        # After `git merge origin/develop`, origin/<branch> points at the OLD
        # push tip, and the three-dot range from it includes merged upstream
        # files — the exact bug #951 fixes. The PR-target base from the case
        # block is the correct scope for lint (files the branch changes
        # relative to the merge target).
        if [ "$_CASE_RESOLVED" = false ]; then
            _TRACKING=$(git rev-parse --abbrev-ref --symbolic-full-name "@{upstream}" 2>/dev/null || echo "")
            if [ -n "$_TRACKING" ] && git rev-parse -q --verify "$_TRACKING" >/dev/null 2>&1; then
                BASE_REF="$_TRACKING"
            else
                for _LOCAL_CAND in develop dev; do
                    if [ "$_LOCAL_CAND" != "$CUR_BRANCH" ] && \
                       git rev-parse -q --verify "$_LOCAL_CAND" >/dev/null 2>&1; then
                        BASE_REF="$_LOCAL_CAND"
                        break
                    fi
                done
            fi
        fi

        # Fall back to HEAD~1 if BASE_REF doesn't resolve (local-only repo
        # with no remotes — the old pre-#951 ultimate fallback).
        CHANGED=$(git diff --name-only --diff-filter=d "${BASE_REF}...HEAD" 2>/dev/null \
            | grep -E '\.py$' || true)
        if [ -z "$CHANGED" ] && ! git rev-parse -q --verify "$BASE_REF" >/dev/null 2>&1; then
            CHANGED=$(git diff --name-only --diff-filter=d "HEAD~1..HEAD" 2>/dev/null \
                | grep -E '\.py$' || true)
        fi
        if [ -n "$CHANGED" ]; then
            echo "Pre-push lint: ruff on $(echo "$CHANGED" | wc -l) changed Python file(s)..."
            # #218 -- $CHANGED paths are ROOT-relative; resolve to absolute
            # paths via $GIT_ROOT so ruff finds them regardless of this
            # hook's own invocation cwd (nested-repo layout).
            ABS_CHANGED=$(printf '%s\n' "$CHANGED" | sed "s|^|${GIT_ROOT}/|")
            if ! printf '%s\n' "$ABS_CHANGED" | _capped xargs -r ruff check; then
                _LOCAL_RUFF_VER=$(ruff --version 2>/dev/null | grep -oE '[0-9]+\.[0-9]+\.[0-9]+' || echo "")
                _CI_RUFF_PIN=$(_ci_ruff_pin)
                if [ -n "$_CI_RUFF_PIN" ] && [ -n "$_LOCAL_RUFF_VER" ] \
                   && [ "$_CI_RUFF_PIN" != "$_LOCAL_RUFF_VER" ]; then
                    # RED-1 fix + #1479 review: a file whose ruff config pins
                    # `select =` (NOT extend-select) has repo-controlled,
                    # version-independent results — no concession for it.
                    _PINNED_FILES=""
                    _FREE_FILES=""
                    while IFS= read -r _F; do
                        [ -n "$_F" ] || continue
                        if _select_pinned "$_F"; then
                            _PINNED_FILES+="${_F}"$'\n'
                        else
                            _FREE_FILES+="${_F}"$'\n'
                        fi
                    done <<< "$ABS_CHANGED"
                    _CONCEDED=true
                    if [ -n "$_PINNED_FILES" ] && ! printf '%s' "$_PINNED_FILES" | _capped xargs -r ruff check; then
                        # Pinned rule set — results are version-controlled, BLOCK.
                        echo ""
                        echo "BLOCKED: ruff found issues in files you're pushing (their ruff config pins select=, version mismatch ignored). Fix them before pushing."
                        FAILED=1
                        _CONCEDED=false
                    fi
                    if [ -n "$_FREE_FILES" ]; then
                        # No pin — re-run with the ruff default rules
                        # (E4,E7,E9,F). Failures outside these families (from
                        # extend-select/per-file config) may be version-
                        # sensitive; CI is the authority for those. BLOCK on
                        # any E4/E7/E9/F hit.
                        echo ""
                        echo "local ruff ${_LOCAL_RUFF_VER} differs from CI pin ${_CI_RUFF_PIN} — re-checking with CI-evaluated rules (E4,E7,E9,F)..."
                        if ! printf '%s' "$_FREE_FILES" | _capped xargs -r ruff check --select E4,E7,E9,F; then
                            echo ""
                            echo "BLOCKED: ruff CI-evaluated rules (E4,E7,E9,F) found errors despite version mismatch (local ${_LOCAL_RUFF_VER} vs CI ${_CI_RUFF_PIN}). Fix them before pushing."
                            FAILED=1
                            _CONCEDED=false
                        fi
                    fi
                    if [ "$_CONCEDED" = true ]; then
                        echo "allowed (transcript-only): local ruff ${_LOCAL_RUFF_VER} ≠ CI pin ${_CI_RUFF_PIN}; CI-evaluated rules (E4,E7,E9,F) re-checked clean."
                    fi
                else
                    echo ""
                    echo "BLOCKED: ruff found issues in files you're pushing. Fix them before pushing."
                    FAILED=1
                fi
            fi
        else
            echo "Pre-push lint: no changed Python files in this push (ruff skipped)."
        fi
    fi
fi

# Node.js project (package.json with lint script)
if [ -f "package.json" ] && grep -q '"lint"' package.json 2>/dev/null; then
    echo "Pre-push lint: running npm lint..."
    if ! _capped npm run lint; then
        echo ""
        echo "BLOCKED: npm lint failed. Fix issues before pushing."
        FAILED=1
    fi
fi

# #1576: one CI run must not take the machines of every other project. Exit 3 = refused,
# any other end of the check (a crash too) lets the push through.
if [ -d "$GIT_ROOT/.github/workflows" ]; then
    _SHARE_RC=0
    _capped python3 "$_HOOK_DIR/ci_machine_share.py" "$GIT_ROOT" || _SHARE_RC=$?
    [ "$_SHARE_RC" -eq 3 ] && FAILED=1
fi

if [ "$FAILED" -ne 0 ]; then
    echo ""
    echo "Fix the lint issues above, then push again."
    exit 2
fi

# All checks passed (or no linter detected)
exit 0
