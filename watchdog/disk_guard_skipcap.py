"""Bounded SKIP lines per drain rung (#1497) — a pure leaf.

``execute_drain`` used to print one ``SKIP`` line for every skipped row. At
critical level each account's watchdog runs the drain every 60 s poll, and a
/tmp holding thousands of foreign or young entries turned that into tens of
thousands of lines a minute on dev1 (syslog ~11 MB/min, the 2 GB journal held
under 3 hours). A rung now prints:

* its first ``SKIP_LINES_PER_RUNG`` rows;
* every planner error row (path ``-``: a failed scan, a discovery error), up
  to ``MAX_LINES_PER_RUNG`` lines in all;
* the first row of each reason not yet shown, up to ``MAX_REASON_LINES``;
* ONE ``SKIP-MORE`` line that counts the rest by reason and carries their
  summed bytes.

The status list the escalation reads (``drain_skipped_rungs``) still records
every row.
"""
import re

SKIP_LINES_PER_RUNG = 5
MAX_REASON_LINES = 10
MAX_LINES_PER_RUNG = 25
_TOP_REASONS = 3


def _reason_key(reason):
    """Digits normalised, so 'too recent (0.3d < 7.0d)' rows share one key."""
    return re.sub(r"\d+(?:\.\d+)?", "N", str(reason or "?"))[:80]


class RungSkips:
    """Counts one rung's skipped rows; ``keep`` says whether a row still gets
    its own line."""

    def __init__(self):
        self.shown = 0
        self.seen = set()
        self.hidden = 0
        self.hidden_bytes = 0
        self.reasons = {}

    def keep(self, path, reason, nbytes=0):
        key = _reason_key(reason)
        new_reason = key not in self.seen
        self.seen.add(key)
        if (self.shown < SKIP_LINES_PER_RUNG
                or (path == "-" and self.shown < MAX_LINES_PER_RUNG)
                or (new_reason and self.shown < MAX_REASON_LINES)):
            self.shown += 1
            return True
        self.hidden += 1
        self.hidden_bytes += nbytes if isinstance(nbytes, int) else 0
        self.reasons[key] = self.reasons.get(key, 0) + 1
        return False

    def summary(self):
        """None, or the text that stands for the rows that got no line."""
        if self.hidden <= 0:
            return None
        top = sorted(self.reasons.items(), key=lambda kv: (-kv[1], kv[0]))[:_TOP_REASONS]
        return "%d more skipped (%s)" % (self.hidden, "; ".join("%s x%d" % kv for kv in top))
