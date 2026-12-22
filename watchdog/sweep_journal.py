"""#1523 -- what one watchdog sweep writes to the journal.

`run_once` announces every job with a `job start: <name> at <n>s` line, so that a
sweep killed by systemd (`TimeoutStartSec`) leaves the name of the job that hung
(#1041). On dev1 those were half of 35 accounts' lines, one per job per minute, and
each line dirties several pages of a journal file. Here the running job stands in
one small file per sweep in the runtime directory (memory, gone at a reboot):

- a finished sweep removes its file (`close`);
- a killed one leaves it, and the next sweep writes one line with that job's name;
- a job of SLOW_S and more gets a line of its own, and so does the work before
  the first job (the pane loop).

The file carries the process id and its start time, so two sweeps at once keep
apart and a reused id is not taken for the old sweep. A dry run and an account
without a runtime directory print their job starts as before.
"""
import glob
import os
import re
import time

MARK_NAME = "airuleset-watchdog-job"
SLOW_S = 5
BEFORE_JOBS = "before-the-jobs"
_START_RE = re.compile(r"^job start: (\S+) at (-?\d+)s$")


def _started(pid):
    """When process `pid` started, in the kernel's ticks, or None when it is gone."""
    try:
        with open("/proc/%s/stat" % pid, encoding="utf-8", errors="replace") as f:
            return f.read().rpartition(")")[2].split()[19]
    except (OSError, IndexError):
        return None


class SweepJournal:
    """The `log_fn` of one sweep; `out` prints a line to the journal."""

    def __init__(self, out, runtime_dir=None, dry_run=False, clock=time.monotonic):
        self._out, self._clock = out, clock
        self._job, self._since = BEFORE_JOBS, clock()
        base = runtime_dir or os.environ.get("XDG_RUNTIME_DIR")
        self._path = None
        if base and os.path.isdir(base) and not dry_run:
            stem = os.path.join(base, MARK_NAME)
            for path in sorted(glob.glob(glob.escape(stem) + ".*")):
                self._read_old(path)
            self._path = "%s.%d" % (stem, os.getpid())
            self._mark(BEFORE_JOBS, "0")

    def _read_old(self, path):
        """Name the job a killed sweep left at `path`; a living sweep's file stays."""
        try:
            with open(path, encoding="utf-8") as f:
                started, name, at = f.read().split()
            if started == _started(path.rpartition(".")[2]):
                return
            self._out("previous sweep ended inside job %s (started at %ss)" % (name, at))
        except (OSError, ValueError) as e:
            self._out("sweep journal: unreadable mark %s: %r" % (path, e))
        self._remove(path)

    def _mark(self, name, at):
        """Whether the running job now stands in the file."""
        try:
            with open(self._path, "w", encoding="utf-8") as f:
                f.write("%s %s %s" % (_started(os.getpid()), name, at))
        except OSError as e:
            self._out("sweep journal: cannot write the mark: %r" % e)
            self._path = None
        return self._path is not None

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
        if not self._mark(m.group(1), m.group(2)):
            self._out(line)

    def close(self):
        """The sweep ended by itself."""
        if self._path is not None:
            self._job_ended()
            self._remove(self._path)

    def _remove(self, path):
        try:
            os.unlink(path)
        except FileNotFoundError:                 # airuleset:script-ok another sweep removed it first
            pass
        except OSError as e:
            self._out("sweep journal: cannot remove the mark: %r" % e)
