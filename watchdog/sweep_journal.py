"""#1523 -- what one watchdog sweep writes to the journal.

`run_once` announces every job with a `job start: <name> at <n>s` line, so that a
sweep killed by systemd (`TimeoutStartSec`) leaves the name of the job that hung
(#1041). On dev1 those were half of 35 accounts' lines, one per job per minute, and
each line dirties several pages of a journal file. Here the running job stands in
one small file of the runtime directory (memory, gone at a reboot):

- a finished sweep removes it (`close`);
- a killed one leaves it, and the next sweep writes one line with that job's name;
- a job of SLOW_S and more gets a line of its own.

Without a usable runtime directory the lines go to the journal as before.
"""
import os
import re

MARK_NAME = "airuleset-watchdog-job"
SLOW_S = 5
_START_RE = re.compile(r"^job start: (\S+) at (-?\d+)s$")


def _alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


class SweepJournal:
    """The `log_fn` of one sweep; `out` prints a line to the journal."""

    def __init__(self, out, runtime_dir=None):
        self._out = out
        base = runtime_dir or os.environ.get("XDG_RUNTIME_DIR")
        self._path = os.path.join(base, MARK_NAME) if base and os.path.isdir(base) else None
        self._job = None                          # (name, second it started at)
        self._report_killed()

    def _report_killed(self):
        if self._path is None:
            return
        try:
            with open(self._path, encoding="utf-8") as f:
                pid, name, at = f.read().split()
        except (OSError, ValueError):             # airuleset:script-ok no mark, or half a one: nothing to report
            return
        if int(pid) == os.getpid() or not _alive(int(pid)):
            self._out("previous sweep ended inside job %s (started at %ss)" % (name, at))
            self.close()

    def __call__(self, line):
        m = _START_RE.match(line)
        if m is None or self._path is None:
            self._out(line)
            return
        name, at = m.group(1), int(m.group(2))
        if self._job is not None and at - self._job[1] >= SLOW_S:
            self._out("slow job: %s %ds" % (self._job[0], at - self._job[1]))
        self._job = (name, at)
        try:
            with open(self._path, "w", encoding="utf-8") as f:
                f.write("%d %s %d" % (os.getpid(), name, at))
        except OSError:                           # airuleset:script-ok the journal takes the line instead
            self._path = None
            self._out(line)

    def close(self):
        """The sweep ended by itself."""
        if self._path is not None:
            try:
                os.unlink(self._path)
            except FileNotFoundError:             # airuleset:script-ok no job started
                pass
