"""#1434 — the restart wrapper Job 57 (`watchdog/auto_shrink.py`) runs in a pane.

The job respawns an idle oversized session's pane with
`bash --norc --noprofile -ic '<python3> cli_session_restart.py --sid S --pid P
--proc-start T --transcript F; exec bash -l'`. This wrapper:

1. waits for the old Claude Code process to exit (`respawn-pane -k` sent it a
   SIGHUP). The pid counts only while its start time equals `--proc-start`, so
   a recycled pid is never waited on or signalled. SIGTERM after TERM_AFTER_S,
   SIGKILL after KILL_AFTER_S, both through a pidfd opened while the start time
   still matched;
2. runs `cli_session_shrink.shrink(min_idle_min=0)` in-process, so every guard
   of the tool stays (backup, native compactor, shape check, load probe,
   restore, `.failed.gz`). Idle 0: the killed process writes its exit rows. It
   never passes `drop_goal` (the job never restarts an active goal anyway);
3. writes the outcome to `~/.claude/auto-shrink/<sid>.json` (0600), which the
   next sweep journals;
4. execs `~/.claude/airuleset-claude-launch.sh new --resume <sid>` in every
   outcome, so the session always comes back on its own id. The outer
   `exec bash -l` leaves a login shell when that session ends.

One case has no exec: an old process still alive after SIGKILL (a second
`claude --resume` on a live session is worse than a shell prompt).
"""
import argparse
import json
import os
import signal
import sys
import time

TERM_AFTER_S = 30
KILL_AFTER_S = 60
KILL_GRACE_S = 10
POLL_S = 0.1
MIN_BYTES = None          # None = cli_session_shrink's own floor (DEFAULT_MIN_MIB)
LAUNCHER = "airuleset-claude-launch.sh"
OUTCOME_DIR = "auto-shrink"


def log(msg):
    print("airuleset auto-shrink: %s" % msg, flush=True)


def proc_identity(pid, proc_dir="/proc"):
    """`(state, starttime)` from `<proc_dir>/<pid>/stat`, or None. The comm
    field may hold spaces and parens, so the fields start after the LAST `)`."""
    try:
        path = os.path.join(proc_dir, str(int(pid)), "stat")
        with open(path, encoding="utf-8", errors="replace") as fh:
            raw = fh.read()
    except (OSError, ValueError):
        return None
    fields = raw.rsplit(")", 1)[-1].split()
    return (fields[0], fields[19]) if len(fields) >= 20 else None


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


def run_shrink(path, home, claude_bin, min_bytes=None, shrink_fn=None):
    """The shrink's outcome as a dict: `result` = shrunk / untouched / refused /
    restored / error. Never raises."""
    import cli_session_shrink as css
    shrink_fn = shrink_fn or css.shrink
    kw = {"home": home, "claude_bin": claude_bin, "min_idle_min": 0}
    if min_bytes is not None:
        kw["min_bytes"] = min_bytes
    try:
        r = shrink_fn(path, **kw)
    except css.Refused as e:
        why = str(e)
        return {"result": "restored" if "the original is restored" in why else "refused",
                "why": why}
    except Exception as e:                      # noqa: BLE001 -- an outcome, never a crash
        return {"result": "error", "why": "%s: %s" % (type(e).__name__, e)}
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


def main(argv=None, exec_fn=os.execv, home=None):
    ap = argparse.ArgumentParser(prog="cli_session_restart.py",
                                 description=__doc__.splitlines()[0])
    ap.add_argument("--sid", required=True)
    ap.add_argument("--pid", required=True, type=int)
    ap.add_argument("--proc-start", dest="proc_start", required=True)
    ap.add_argument("--transcript", required=True)
    a = ap.parse_args(argv)
    home = home or os.path.expanduser("~")
    log("restarting session %s through the transcript shrink" % a.sid)
    why = wait_old_exit(a.pid, a.proc_start)
    if why:
        out = {"result": "error", "why": why}
    elif os.path.basename(a.transcript) != a.sid + ".jsonl":
        out = {"result": "error", "why": "%s is not the transcript of %s" % (a.transcript, a.sid)}
    else:
        log("old process gone; shrinking %s" % a.transcript)
        out = run_shrink(a.transcript, home, claude_bin(home), min_bytes=MIN_BYTES)
    try:
        write_outcome(home, a.sid, out)
    except OSError as e:
        log("cannot write the outcome file: %s" % e)
    log(describe(out))
    if why:
        log("not resuming: the old process is still running")
        return 1
    cmd = launch_argv(home, a.sid)
    log("resuming: %s" % " ".join(cmd))
    try:
        exec_fn(cmd[0], cmd)
    except OSError as e:
        log("cannot start %s: %s" % (cmd[0], e))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
