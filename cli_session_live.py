"""Which processes hold a Claude Code session (`cli_session_shrink`, #1395/#1434)."""
import json
import os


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


def session_pids(home, sid, proc_dir="/proc"):
    """The live processes whose session record names `sid` or cannot be read. A record with a start time counts only for that process: the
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
        if same_process(pid, start, proc_dir) if start else pid_alive(pid):
            found.append(pid)
    return found
