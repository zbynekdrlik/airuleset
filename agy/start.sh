# `agy` in a window (#1631): sourced by ~/.bashrc and by every line of ours that starts it (`cli_agy.LINE`).
# A crash (a Go program returns 2, one killed by a signal 132 to 139) leaves a note under the number of its process, by which
# `watchdog/agy_window.py` opens the session again, and what agy drew below the cursor goes away: it hides that the shell is free.
# After Ctrl-Z the function has ended, so a crash after `fg` leaves no note.
# airuleset:script-ok sourced into the person's own shell, a `set -e` would close their window
function agy {
    local state="$HOME/.gemini/state/airuleset" code pid
    mkdir -p "$state"
    # with one of the SSH variables agy looks for its sign-in elsewhere, and every window of ours is reached over ssh
    bash -c 'echo "$$" > "$0"; unset SSH_CONNECTION SSH_CLIENT SSH_TTY; exec "$HOME/.local/bin/agy" "$@"' "$state/shell-$$.jsonl" "$@" && return
    code=$?
    case $code in 2 | 13[2-9])
        read -r pid < "$state/shell-$$.jsonl" && echo "$code" > "$state/crash-$pid.jsonl"
        [ ! -t 1 ] || printf '\r\n\033[J' ;;
    esac
    return "$code"
}
