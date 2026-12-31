"""#1629: the note about an open dialog of Claude Code (a permission prompt, AskUserQuestion, a plan) in
the owner's question map. The footer counts it in ``U``.
A dialog is answered with a key, which leaves no typed prompt in the transcript, so
`questions.prune_answered_questions` never sees the answer: `prune` looks at the window. Stdlib only.
"""
import re

NOTE = "❓ **%s** — čaká na teba\n> %s"
_RX = re.compile(re.escape(NOTE.split("\n")[0]).replace("%s", ".+?"))


def record(sid, cwd, text):
    """The note of session `sid`; a question it asked itself stays, it says more."""
    from notify import load_questions, record_question
    return "suppressed:" + sid not in load_questions() and record_question(sid, cwd, text)


def is_over(sid, cwd, state, panes, seen):
    """True when this sweep saw the session's window without a dialog and its ``wait:`` episode has
    ended, or when no Claude runs in ``cwd`` any more. After ``/clear`` the window has another session
    id: the only window of the folder is that window. One that was not looked at (two Claudes in the
    folder, no time left, an empty capture, no answer from tmux) proves nothing."""
    from watchdog.pane_classify import pane_waiting_on_user
    screen = seen[sid][1] if sid in seen else None
    if sid not in seen:
        here = {pid for pid, c in panes if c == cwd}
        if not here:
            return bool(panes)
        if len(here) == 1:
            screen = next((text for pid, text in seen.values() if pid in here), None)
    return bool((screen or "").strip()) and not pane_waiting_on_user(screen) and "wait:" + sid not in state


def prune(state, panes, seen, dry_run=False):
    """Drop the notes whose dialog is over.
    ``panes`` = every (pane, folder) with a Claude, ``seen`` = session -> (pane, screen) of this sweep."""
    from notify import drop_question, load_questions
    logs = []
    for qid, rec in load_questions().items():
        if not (str(qid).startswith("suppressed:") and isinstance(rec, dict)
                and _RX.match(str(rec.get("question") or ""))):
            continue
        cwd = str(rec.get("cwd") or "")
        if not is_over(str(rec.get("session") or ""), cwd, state, panes, seen):
            continue
        if not dry_run and load_questions().get(qid) == rec:      # the session may have asked meanwhile
            drop_question(qid)
        logs.append("dialog is over — its note pruned [%s]" % cwd.rstrip("/").rsplit("/", 1)[-1])
    return logs
