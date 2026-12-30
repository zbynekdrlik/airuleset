# `agy` in a window (#1631): sourced by ~/.bashrc and by every line of ours that starts it (`cli_agy.LINE`).
# Ended by the owner it returns 0. Any other code is a crash: `watchdog/agy_window.py` reads the note and opens the session
# again, and what agy drew below the cursor goes away, because it hides that the shell is free.
# airuleset:script-ok sourced into the person's own shell, a `set -e` would close their window
function agy {
    # with one of these set agy looks for its sign-in elsewhere, and every window of ours is reached over ssh
    env -u SSH_CONNECTION -u SSH_CLIENT -u SSH_TTY "$HOME/.local/bin/agy" "$@" && return
    local code=$?
    if [ -n "${TMUX_PANE:-}" ] && [ -t 1 ]; then
        echo "$code" > "$HOME/.gemini/state/airuleset/crash-$TMUX_PANE"
        printf '\r\n\033[J'
    fi
    return "$code"
}
