"""#1523 -- what one watchdog sweep writes to the journal.

`run_once` announces every job with a `job start: <name> at <n>s` line, so that a
sweep killed by systemd (`TimeoutStartSec`) leaves the name of the job that hung
(#1041). On dev1 those were half of 35 accounts' lines, one per job per minute, and
each line dirties several pages of a journal file. Here the running job stands in
one small file of the runtime directory (memory, gone at a reboot):

- a finished sweep removes it (`close`);
- a killed one leaves it, and the next sweep writes one line with that job's name;
- a job of SLOW_S and more gets a line of its own, and so does the work before
  the first job (the pane loop).

The mark belongs to one sweep at a time: while the process that wrote it lives, a
second sweep leaves it alone. That sweep, a dry run and an account without a runtime
directory print their job starts as before.
"""
import os
import re
import time

MARK_NAME = "airuleset-watchdog-job"
SLOW_S = 5
BEFORE_JOBS = "before-the-jobs"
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

    def __init__(self, out, runtime_dir=None, dry_run=False, clock=time.monotonic):
        self._out, self._clock = out, clock
        self._job, self._since = BEFORE_JOBS, clock()
        base = runtime_dir or os.environ.get("XDG_RUNTIME_DIR")
        self._path = None
        if base and os.path.isdir(base) and not dry_run:
            self._take(os.path.join(base, MARK_NAME))

    def _take(self, path):
        """Use the mark at `path`, after naming the job a killed sweep left in it."""
        try:
            with open(path, encoding="utf-8") as f:
                pid, name, at = f.read().split()
            if int(pid) != os.getpid() and _alive(int(pid)):
                return                            # another sweep's: hands off
            self._out("previous sweep ended inside job %s (started at %ss)" % (name, at))
        except FileNotFoundError:                 # airuleset:script-ok the previous sweep ended by itself
            pass
        except (OSError, ValueError, OverflowError) as e:
            self._out("sweep journal: unreadable mark %s: %r" % (path, e))
        self._path = path
        self._remove()

    def _job_ended(self):
        took = int(self._clock() - self._since)
        if took >= SLOW_S:
            self._out("slow job: %s %ds" % (self._job, took))

    def __call__(self, line):
        m = _START_RE.match(line)
        if m is None or self._path is None:
            self._out(line)
            return
        self._job_ended()
        self._job, self._since = m.group(1), self._clock()
        try:
            with open(self._path, "w", encoding="utf-8") as f:
                f.write("%d %s %s" % (os.getpid(), m.group(1), m.group(2)))
        except OSError:                           # airuleset:script-ok the journal takes the line instead
            self._path = None
            self._out(line)

    def close(self):
        """The sweep ended by itself."""
        if self._path is not None:
            self._job_ended()
            self._remove()

    def _remove(self):
        try:
            os.unlink(self._path)
        except FileNotFoundError:                 # airuleset:script-ok no job started
            pass
        except OSError as e:
            self._out("sweep journal: cannot remove the mark: %r" % e)
            self._path = None
