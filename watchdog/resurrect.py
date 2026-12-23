"""Bare-shell pane predicates, read by three jobs: `_SHELL_COMMANDS` by the owner-stop exit scan,
`pane_is_bare_idle` by the credential-dead relaunch (it never touches a pane at a bare shell) and by
`start_again` (it types only there). The action that typed `claude --continue` into a dead stream's
bare shell is gone (issue 1257): such a pane is a session the owner left. Leaf module: no
`import watchdog`, never raises.
"""
import re

_SHELL_COMMANDS = frozenset(("bash", "zsh", "sh", "fish", "dash", "ash", "ksh"))
# Bare shell-prompt terminators. GLYPH terminators (`❯➜»`) end a bare prompt and
# essentially never a line of program output. ASCII terminators (`$#%`) DO end
# output ("... 45%", a `$price`), so they count only when the char before them
# is NOT a digit. A line that begins with `user@host:` tells more: it is bare when
# nothing follows the folder's `$` (eft5000's ends with a digit; `$ echo $` is typed).
# `>` (bash PS2 / a `read`-style prompt) is deliberately excluded.
_PROMPT_GLYPH_TERMINATORS = "❯➜»"
_PROMPT_ASCII_TERMINATORS = "$#%"
_USER_HOST_RX = re.compile(r"(?:\([\w.-]+\) )?[\w.-]+@[\w.-]+:([^$#%]*[$#])?")


def pane_is_bare_idle(pane, run):
    """True iff `pane`'s capture shows a shell at a BARE IDLE prompt — the last
    non-blank line ends at a shell prompt with NOTHING typed after it (a typed
    stale command, a running process's output or a `read` prompt is not bare).
    Fail-safe: run==None / no pane / a failed or empty capture / no
    recognizable prompt terminator ALL read NOT-bare. Never raises."""
    if run is None or not pane:
        return False
    try:
        cap = run(["tmux", "capture-pane", "-t", str(pane), "-p"]) or ""
    except Exception:
        return False
    lines = [ln.rstrip() for ln in cap.splitlines() if ln.strip()]
    if not lines:
        return False
    # rstrip so the check is robust to tmux stripping (or keeping) the prompt's
    # trailing space: a bare prompt ENDS at its terminator, typed text does not.
    last = lines[-1]
    t = last[-1]
    if t in _PROMPT_GLYPH_TERMINATORS:
        return True
    if t in _PROMPT_ASCII_TERMINATORS:
        prompt = _USER_HOST_RX.match(last)
        return prompt.end() == len(last) if prompt else len(last) == 1 or not last[-2].isdigit()
    return False
