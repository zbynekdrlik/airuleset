"""#1434 — the restart wrapper Job 57 (`watchdog/auto_shrink.py`) runs in a pane.

The job respawns an idle session's pane into this script, which

1. waits for the old Claude Code process to exit (`respawn-pane -k` sent it a
   SIGHUP), with SIGTERM after TERM_AFTER_S and SIGKILL after KILL_AFTER_S. The
   pid counts only while its start time matches, so a recycled pid is safe;
2. runs `cli_session_shrink.shrink` in-process with all its guards. The idle
   minimum is 0, because the old process writes rows as it exits;
3. writes the outcome to `~/.claude/auto-shrink/<sid>.json` for the next sweep;
4. execs `~/.claude/airuleset-claude-launch.sh new --resume <sid>`, whatever the
   outcome of the shrink was.

It does not resume when the old process is still alive, when another Claude Code
runs the session, or when the transcript belongs to another session. The pane
then stays at the shell the job put behind this script. Keys pressed meanwhile
neither interrupt the work nor reach the resumed session.
"""
import argparse
import contextlib
import io
import json
import os
import signal
import sys
import termios
import time

TERM_AFTER_S = 30
KILL_AFTER_S = 60
KILL_GRACE_S = 10
POLL_S = 0.1
SETTLE_S = 10             # time a passing reader of the transcript gets to finish
QUIET = (signal.SIGINT, signal.SIGQUIT, signal.SIGHUP, signal.SIGTSTP)
MIN_BYTES = None          # None = cli_session_shrink's own floor (DEFAULT_MIN_MIB)
LAUNCHER = "airuleset-claude-launch.sh"
OUTCOME_DIR = "auto-shrink"


def log(msg):
    try:
        print("airuleset auto-shrink: %s" % msg, flush=True)
    except (OSError, ValueError):
        pass                      # the pane is gone; the outcome file still tells


def proc_fields(pid, proc_dir="/proc"):
    """The fields of `<proc_dir>/<pid>/stat` from the state on, or None. The comm
    field may hold spaces and parens, so they start after the LAST `)`."""
    try:
        path = os.path.join(proc_dir, str(int(pid)), "stat")
        with open(path, encoding="utf-8", errors="replace") as fh:
            fields = fh.read().rsplit(")", 1)[-1].split()
    except (OSError, ValueError):
        return None
    return fields if len(fields) >= 20 else None


def proc_identity(pid, proc_dir="/proc"):
    """`(state, starttime)` of a process, or None."""
    fields = proc_fields(pid, proc_dir)
    return (fields[0], fields[19]) if fields else None


def same_process(pid, start, proc_dir="/proc"):
    """The process `pid` with this start time is alive (a zombie has exited)."""
    ident = proc_identity(pid, proc_dir)
    return ident is not None and ident[1] == str(start) and ident[0] not in ("Z", "X")


def _signal(pid, start, sig, proc_dir):
    """Signal the process only through a pidfd opened while its start time
    matched: a pid recycled after that point gets ESRCH, never the signal."""
    try:
        fd = os.pidfd_open(int(pid))
    except OSError as e:
        log("pid %s: no pidfd (%s), nothing to signal" % (pid, e))
        return
    try:
        if same_process(pid, start, proc_dir):
            signal.pidfd_send_signal(fd, sig)
    except OSError as e:
        log("pid %s: signal %d not sent (%s)" % (pid, sig, e))
    finally:
        os.close(fd)


def wait_old_exit(pid, start, term_after=None, kill_after=None, grace=KILL_GRACE_S,
                  proc_dir="/proc"):
    """Wait until the old process is gone; `""`, or why it is still alive."""
    term_after = TERM_AFTER_S if term_after is None else term_after
    kill_after = KILL_AFTER_S if kill_after is None else kill_after
    t0, sent = time.monotonic(), set()
    while same_process(pid, start, proc_dir):
        age = time.monotonic() - t0
        if age >= kill_after + grace:
            return "pid %s still alive %.0f s after SIGKILL" % (pid, age - kill_after)
        if age >= kill_after and "kill" not in sent:
            log("pid %s still running after %.0f s: SIGKILL" % (pid, age))
            _signal(pid, start, signal.SIGKILL, proc_dir)
            sent.add("kill")
        elif age >= term_after and "term" not in sent:
            log("pid %s still running after %.0f s: SIGTERM" % (pid, age))
            _signal(pid, start, signal.SIGTERM, proc_dir)
            sent.add("term")
        time.sleep(POLL_S)
    return ""


def settle(path, home):
    """Give a passing reader of the transcript (a sweep, a grep) SETTLE_S to
    finish; the shrink refuses a file that any process holds open."""
    import cli_session_shrink as css
    t0 = time.monotonic()
    while True:
        why = css.live_reason(path, home=home, min_idle_min=0)
        if not css.READER.match(why) or time.monotonic() - t0 >= SETTLE_S:
            return
        time.sleep(POLL_S)


def resume_blocker(path, home):
    """Why the session must not be resumed, or "": two Claude Codes on one
    session would mix their turns."""
    try:
        import cli_session_shrink as css
        return css.claude_reason(path, home=home)
    except Exception as e:        # noqa: BLE001 -- cannot tell = do not resume
        return "cannot tell whether it runs (%s: %s)" % (type(e).__name__, e)


def run_shrink(path, home, claude_bin, min_bytes=None, shrink_fn=None):
    """The shrink's outcome as a dict: `result` = shrunk / untouched / refused /
    restored / error. Never raises."""
    kw = {"home": home, "claude_bin": claude_bin, "min_idle_min": 0,
          "goal_cap": sys.maxsize}              # no hurry here: read the whole file for a goal
    if min_bytes is not None:
        kw["min_bytes"] = min_bytes
    notes = io.StringIO()         # the tool's notes must not fail on a closed pane
    try:
        import cli_session_shrink as css
        settle(path, home)
        with contextlib.redirect_stderr(notes):
            r = (shrink_fn or css.shrink)(path, **kw)
    except Exception as e:                      # noqa: BLE001 -- an outcome, never a crash
        why = str(e)
        if type(e).__name__ != "Refused":
            return {"result": "error", "why": "%s: %s" % (type(e).__name__, why)}
        return {"result": "restored" if "the original is restored" in why else "refused",
                "why": why}
    finally:
        for line in notes.getvalue().splitlines():
            log(line)
    if r.get("action") == "skip":
        return {"result": "untouched", "why": r.get("reason", ""), "before": r.get("before")}
    return {"result": "shrunk", "before": r.get("before"), "after": r.get("after"),
            "backup": r.get("backup")}


def outcome_path(home, sid):
    return os.path.join(home, ".claude", OUTCOME_DIR, sid + ".json")


def write_outcome(home, sid, data):
    """Atomically write the outcome (dir 0700, file 0600); returns its path."""
    path = outcome_path(home, sid)
    d = os.path.dirname(path)
    os.makedirs(d, mode=0o700, exist_ok=True)
    os.chmod(d, 0o700)
    tmp = "%s.tmp.%d" % (path, os.getpid())
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        json.dump(dict(data, sid=sid, ts=time.time()), fh)
    os.replace(tmp, path)
    return path


def claude_bin(home):
    """`~/.local/bin/claude` when installed there, else `claude` on PATH."""
    b = os.path.join(home, ".local", "bin", "claude")
    return b if os.access(b, os.X_OK) else "claude"


def launch_argv(home, sid):
    return [os.path.join(home, ".claude", LAUNCHER), "new", "--resume", sid]


def describe(out):
    if out["result"] == "shrunk":
        return "shrunk %s -> %s bytes" % (out.get("before"), out.get("after"))
    return "%s (%s)" % (out["result"], out.get("why", ""))


def flush_typeahead(stream):
    """Drop what was typed into the pane before the session is back."""
    try:
        termios.tcflush(stream, termios.TCIFLUSH)
    except (termios.error, OSError, ValueError, TypeError):
        pass                      # not a terminal


def restart(a, home):
    """Steps 1 to 3; the command that resumes the session, or None."""
    log("restarting session %s through the transcript shrink; it comes back by itself" % a.sid)
    alive = wait_old_exit(a.pid, a.proc_start)
    try:
        size = os.path.getsize(a.transcript)
    except OSError:
        size = None
    if alive:
        out = {"result": "error", "why": alive, "resume": "the old process is still running"}
    elif os.path.basename(a.transcript) != a.sid + ".jsonl":
        out = {"result": "error", "why": "%s is not the transcript of %s" % (a.transcript, a.sid),
               "resume": "wrong transcript"}
    else:
        log("old process gone; shrinking %s" % a.transcript)
        out = run_shrink(a.transcript, home, claude_bin(home), min_bytes=MIN_BYTES)
        out["resume"] = resume_blocker(a.transcript, home)
    out["size"] = size
    try:
        write_outcome(home, a.sid, out)
    except OSError as e:
        log("cannot write the outcome file: %s" % e)
    log(describe(out))
    cmd = launch_argv(home, a.sid)
    if not out["resume"]:
        log("resuming: %s" % " ".join(cmd))
        return cmd
    log("not resuming: %s. To start the session by hand: %s" % (out["resume"], " ".join(cmd)))
    return None


def main(argv=None, exec_fn=os.execv, home=None):
    ap = argparse.ArgumentParser(prog="cli_session_restart.py",
                                 description=__doc__.splitlines()[0])
    ap.add_argument("--sid", required=True)
    ap.add_argument("--pid", required=True, type=int)
    ap.add_argument("--proc-start", dest="proc_start", required=True)
    ap.add_argument("--transcript", required=True)
    a = ap.parse_args(argv)
    before = {s: signal.signal(s, signal.SIG_IGN) for s in QUIET}
    try:
        cmd = restart(a, home or os.path.expanduser("~"))
    finally:
        flush_typeahead(sys.stdin)
        for s, handler in before.items():     # the resumed session gets them as they were
            signal.signal(s, signal.SIG_DFL if handler is None else handler)
    if not cmd:
        return 1
    try:
        exec_fn(cmd[0], cmd)
    except OSError as e:
        log("cannot start %s: %s" % (cmd[0], e))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
