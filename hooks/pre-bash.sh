#!/usr/bin/env bash
set -euo pipefail
# PreToolUse for Bash: the one door to all guards of a command (#1586).
#
# Claude Code would start every guard for every command, forty processes for an `ls`. On a busy box they then
# miss their time limit, and a hook that is cut off lets the command run unchecked. This reads the call once
# and starts only the guards whose words occur in it, side by side.
#
# The words below are a superset of what a guard looks at, never the rule itself. A guard that learns a new
# word needs it here too: tests/conftest.py holds every refusal a test provokes against `--which`, which
# prints the guards a call would start. Claude Code's own `if` field cannot do this: it sees neither the body
# of a quoted heredoc nor a redirection.
#
# Exit 2 with every refusal on stderr, each with the name of its guard. A guard that gives no answer in time
# or breaks down refuses too, and settings/hooks.json says the same (`onFailure`) for this script.
# AIRULESET_SKIP_GUARDS: names that are left out (agy, `cli_agy.NOT_FOR_AGY`).

HOOKS=${BASH_SOURCE[0]%/*}
WHICH=${1:-}
IFS= read -r -d '' PAYLOAD || true
t=${PAYLOAD#*'"tool_input":'}            # what is run; the folder and the transcript's name are not
case $t in                               # small letters, and no backslash that would split a word
    *\\*) t=$(LC_ALL=C sed 's/\\//g; s/.*/\L&/' < <(printf '%s' "$t")) ;;       # `${t//…}` takes 47 s for 300 KB
    *) t=${t,,} ;;
esac
names=() limits=() fds=() refused="" note=""

run_guard() {           # name, seconds; answers: its stdout, NUL, exit code, NUL, its stderr
    local rc=0 said
    {
        said=$(timeout -k 2 "$2" bash "$HOOKS/$1.sh" 2>&1 >&3 3>&- < <(printf '%s' "$PAYLOAD" 2>/dev/null)) || rc=$?
    } 3>&1
    printf '\0%s\0%s' "$rc" "$said"
}

guard() {               # name, seconds if not 20
    case " ${AIRULESET_SKIP_GUARDS:-} " in *" $1 "*) return 0 ;; esac
    [ "$WHICH" != "--which" ] || { printf '%s\n' "$1"; return 0; }
    local fd
    names+=("$1")
    exec {fd}< <(run_guard "$1" "${2:-20}" 2>/dev/null)
    limits+=("${2:-20}")
    fds+=("$fd")
}

answers() {             # reads what the started guards say
    local i out rc said
    for i in "${!fds[@]}"; do
        out="" rc="" said=""
        IFS= read -r -d '' out <&"${fds[i]}" || true
        IFS= read -r -d '' rc <&"${fds[i]}" || true
        IFS= read -r -d '' said <&"${fds[i]}" || true
        case $rc:${names[i]} in
            0:*) note=${note:-$out} ;;                        # one JSON object; two would be unreadable
            2:*) refused+="hooks/${names[i]}.sh: ${said:-$out}"$'\n' ;;
            124:pre-push-lint | 137:pre-push-lint)            # a slow linter guards nothing; CI lints too
                note=${note:-'{"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": "The linter did not finish in time, so nobody linted this push here. CI does."}}'} ;;
            124:* | 137:* | :*) refused+="hooks/${names[i]}.sh: no answer in ${limits[i]} s (load $(cut -d' ' -f1 /proc/loadavg 2>/dev/null || echo '?') on $(nproc 2>/dev/null || echo '?') cores). That says nothing about the command: run it again. Twice in a row on a box with little load, the guard itself is slow: report it to airuleset with the command."$'\n' ;;
            *) refused+="hooks/${names[i]}.sh: broke down (exit $rc), so nobody checked this command. Report it to airuleset: ${said:-$out}"$'\n' ;;
        esac
    done
    names=() limits=() fds=()
}

guard block-vault-store-read             # it also refuses a call nobody can read
case $t in *.claude/projects*|*.jsonl*) guard block-own-transcript-read ;; esac
case $t in *git*add*|*commit*|*--no-v*|*hookspath*|*git_config_*|*.gitconfig*|*home=*) guard block-sensitive-staging ;; esac
case $t in *git*rebase*|*git*commit*|*git*push*|*git*reset*|*gh*merge*) guard block-history-rewrite ;; esac
case $t in *git*push*)
    guard pre-push-lint 120
    guard pre-push-test-check
    guard block-test-skips
    guard pre-push-base-sync 30 ;;
esac
case $t in *git*commit*)
    guard block-commit-without-design
    guard block-worker-close-trigger ;;
esac
case $PAYLOAD in *airuleset*|*'"agent_id"'*) guard block-foreign-airuleset-write ;; esac

case $t in *gh*--json*) guard block-gh-invalid-json-flag ;; esac
case $t in *gh*repo*|*gh*api*) guard block-repo-create-outside-airuleset ;; esac
case $t in *gh*merge*) guard block-stream-direct-pr-merge ;; esac
case $t in *gh*issue*create*|*gh*api*issue*) guard block-ungated-issue-filing ;; esac
case $t in *issue*edit*|*edit*issue*) guard block-blind-label-flip ;; esac
case $t in *gk-request*|*needs-gatekeeper*|*gatekeeper-action*) guard block-gk-request-without-selfservice ;; esac
case $t in *ops-wait*) guard block-ops-wait-without-waiting-on ;; esac
case $t in *gh*comment*)
    guard block-handoff-without-composer
    guard block-design-by-spoof ;;
esac
case $t in *close*|*patch*|*gh*api*|*state=*|*--input*|*--method*) guard block-fork-no-merge-issue-close ;; esac
case $t in *gh*close*|*gh*patch*) guard block-close-with-open-checklist ;; esac
case $t in *gh*run*|*gh*checks*) guard block-subagent-bg-ci-poll ;; esac

case $t in *ssh*|*psql*|*mysql*|*mariadb*) guard block-destructive-remote ;; esac
case $t in *ssh*|*sudo*) guard block-manual-remote-drain ;; esac
case $t in *ssh*|*scp*|*rsync*|*sftp*) guard block-rig-ssh-polling ;; esac
case $t in *scp*|*rsync*|*sftp*) guard pre-deploy-clean-tree ;; esac
case $t in *subdev*|*100.118.174.27*|*116.203.108.177*) guard block-subdev-ssh-misuse ;; esac
case $t in *-prod*) guard block-prod-write-without-notification-budget ;; esac
case $t in *netaudio*) guard block-dante-change-outside-dcontroller ;; esac

case $t in *pkill*|*killall*|*pgrep*) guard block-broad-pkill ;; esac
case $t in *tmux*) case $t in *kill*|*pgrep*) guard block-unscoped-tmux-kill ;; esac ;; esac
case $t in
    *rgrep*) guard block-root-recursive-grep ;;
    *grep*) [[ ! ${t#*grep} =~ -[^\ ]*r|recurs ]] || guard block-root-recursive-grep ;;
esac
case $t in *gradle*|*kotlin*|*aapt*|*sdkmanager*|*avdmanager*|*emulator*|*qemu-system*|*npm*|*npx*|*yarn*|*bunx*|*eas*--local*|*jest*|*tsc*|*eslint*|*vitest*|*odoo-bin*|*docker*odoo*|*podman*odoo*)
    guard block-heavy-build-toolchain ;;
esac
case $t in *mutants*) guard block-local-mutants ;; esac
case $t in *rustup*|*pip*|*playwright*|*npm*|*yarn*|*cargo*|*uv*) guard block-project-account-local-installs ;; esac

case $t in *discuss.channel*)
    guard block-discuss-archive
    guard block-discuss-thread-name ;;
esac
py_in='<([[:space:]nt]|"[^"]*"|'"'[^']*'"')*[^][:space:]|;&<>()"'"'"']+\.py'       # `run < driver.py`, not every heredoc
case $t in
    *message_post*|*scp*.py*|*rsync*.py*|*sftp*.py*|*.py*scp*|*.py*rsync*|*.py*sftp*|*cat*.py*ssh*) guard block-odoo-message-post-without-html ;;
    *) [[ ! $t =~ $py_in ]] || guard block-odoo-message-post-without-html ;;
esac
case $t in *message_post*|*odoo_post*|*post-message*|*mail.message*) guard block-client-board-doctrine ;; esac

answers
if [ -z "$refused" ]; then       # these two count a wait and refuse the next one like it, so they see only calls that will run
    case $t in *gh*run*|*gh*checks*) guard block-ci-poll-repeat ;; esac
    case $t in *do*sleep*done*) guard block-local-poll-repeat ;; esac
    answers
fi
if [ -n "$refused" ]; then
    printf '%s' "$refused" >&2
    exit 2
fi
printf '%s' "$note"
