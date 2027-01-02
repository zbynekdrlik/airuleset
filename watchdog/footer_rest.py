"""Job 63 (#1670): the numbers of a footer are read once more when its window came to rest.

The footer reads GitHub while it is drawn, at most every two minutes, and a window at rest
draws nothing. What Claude did in its last minute (a question's label set or taken off) would
stay unseen until somebody types there, and the red mark of the web terminal says what the
footer's numbers say. So they are read once after the last word, and every hour while
something waits, because somebody else may have answered on the ticket.
"""
import os
import sys

from watchdog import transcripts

KEY = "footer_rest"      # {checkout: [the last start, the last word it was for]}
REST_S = 45              # after the last word; a working Claude draws its footer itself
AGAIN_S = 120            # a new last word within this of a reading waits, as the footer does
RETRY_S = 600            # a reading that brought nothing
LOOK_S = 3600            # how old numbers with a waiting question may get
RUN_S = 300


def start(cwd):
    """Read the numbers in a unit of its own: what the watchdog starts otherwise ends with it."""
    import statusbar
    from watchdog import user_unit
    from watchdog.disk_guard_escalation import running_under_pytest
    if running_under_pytest():
        return False, "not under test"
    script = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "airuleset.py")
    return user_unit.launch("airuleset-footer-" + statusbar.cwd_key(cwd), cwd,
                            [sys.executable, script, "tickets-status", "--refresh", "--cwd", cwd], RUN_S,
                            properties=("Environment=AIRULESET_GH_POLLER=1",))


def _last_word(projects_dir, cwd, project):
    for folder in (cwd, project):
        found = transcripts.find_active_transcript(projects_dir, folder)
        if found:
            return found[1]
    return None


def run_job(now, state, panes, projects_dir, home=None, start=start, dry_run=False):
    import cli_webterm_waits as waits
    words = {}
    for _pane, cwd in panes:
        project = waits.project_of(cwd)
        word = _last_word(projects_dir, cwd, project)
        if word is not None:
            words[project] = max(word, words.get(project, 0))
    before = state.get(KEY) or {}
    tried = {p: before[p] for p in words if p in before}
    lines = []
    for project, word in sorted(words.items()):
        if now - word < REST_S:
            continue
        cache = waits.numbers(project, home)
        read = (cache or {}).get("ts")
        if not isinstance(read, (int, float)) or not cache.get("root"):
            continue                                    # no project of GitHub
        if read >= word + REST_S and not (cache.get("user_waiting") and now - read >= LOOK_S):
            continue
        at, was = tried.get(project, (0, None))
        if 0 <= now - at < (RETRY_S if was == word else AGAIN_S):
            continue
        if dry_run:
            lines.append("footer-rest: would read the numbers of %s" % project)
            continue
        ok, why = start(project)
        tried[project] = [now, word]
        lines.append("footer-rest: %s: %s" % (project, "read again" if ok else "not started (%s)" % why))
    if not dry_run:
        state[KEY] = tried
    return lines
