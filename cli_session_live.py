"""Which processes hold a Claude Code session, and a signal that reaches only the
process it was meant for (`cli_session_shrink`, #1395/#1434)."""
import json
import os
import signal
import sys


def _log(msg):
    print("session-shrink: %s" % msg, file=sys.stderr, flush=True)


def proc_fields(pid, proc_dir="/proc"):
    """The fields of `<proc_dir>/<pid>/stat` from the state on, or None. The comm
    field may hold spaces and parens, so they start after the LAST `)`."""
    try:
        path = os.path.join(proc_dir, str(int(pid)), "stat")
        with open(path, encoding="utf-8", errors="replace") as fh:
            fields = fh.read().rsplit(")", 1)[-1].split()
    except (OSError, ValueError, TypeError):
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


def pid_alive(pid, kill=os.kill):
    try:
        kill(int(pid), 0)
    except PermissionError:
        return True                     # exists, another uid
    except (OSError, ValueError, TypeError):
        return False
    return True


def session_pids(home, sid, but=0, proc_dir="/proc"):
    """The live processes other than `but` whose session record names `sid` or
    cannot be read. A record with a start time counts only for that process: the
    pid a crashed session left behind soon belongs to something else."""
    d = os.path.join(home, ".claude", "sessions")
    try:
        names = os.listdir(d)
    except FileNotFoundError:
        return []
    found = []
    for name in names:
        stem, ext = os.path.splitext(name)
        if ext != ".json":
            continue
        try:
            with open(os.path.join(d, name), encoding="utf-8") as fh:
                rec = json.load(fh)
        except (OSError, ValueError):
            rec = {"sessionId": sid, "pid": stem}
        if not isinstance(rec, dict) or rec.get("sessionId") != sid:
            continue
        pid, start = rec.get("pid"), rec.get("procStart")
        if str(pid) != str(but) and (same_process(pid, start, proc_dir) if start
                                     else pid_alive(pid)):
            found.append(pid)
    return found


def _signal(pid, start, sig, proc_dir):
    """Signal the process only through a pidfd opened while its start time
    matched: a pid recycled after that point gets ESRCH, never the signal."""
    try:
        fd = os.pidfd_open(int(pid))
    except OSError as e:
        _log("pid %s: no pidfd (%s), nothing to signal" % (pid, e))
        return
    try:
        if same_process(pid, start, proc_dir):
            signal.pidfd_send_signal(fd, sig)
    except OSError as e:
        _log("pid %s: signal %d not sent (%s)" % (pid, sig, e))
    finally:
        os.close(fd)
