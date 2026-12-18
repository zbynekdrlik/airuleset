"""Bounded SKIP lines per drain rung (#1497) — a pure leaf.

``execute_drain`` used to print one ``SKIP`` line for every skipped row. At
critical level each account's watchdog runs the drain every 60 s poll, and a
/tmp holding thousands of foreign or young entries turned that into tens of
thousands of lines a minute on dev1 (syslog ~11 MB/min, the 2 GB journal held
under 3 hours). A rung now prints its first ``SKIP_LINES_PER_RUNG`` rows and
ONE ``SKIP-MORE`` line that counts the rest by reason. The status list the
escalation reads (``drain_skipped_rungs``) still records every row.
"""
import re

SKIP_LINES_PER_RUNG = 5
_TOP_REASONS = 3


class RungSkips:
    """Counts one rung's skipped rows; ``keep`` says whether a row still gets
    its own line."""

    def __init__(self):
        self.n = 0
        self.reasons = {}

    def keep(self, reason):
        self.n += 1
        if self.n <= SKIP_LINES_PER_RUNG:
            return True
        key = re.sub(r"\d+(?:\.\d+)?", "N", str(reason or "?"))[:80]
        self.reasons[key] = self.reasons.get(key, 0) + 1
        return False

    def summary(self):
        """None, or the text that stands for the rows that got no line."""
        more = self.n - SKIP_LINES_PER_RUNG
        if more <= 0:
            return None
        top = sorted(self.reasons.items(), key=lambda kv: (-kv[1], kv[0]))[:_TOP_REASONS]
        return "%d more skipped (%s)" % (more, "; ".join("%s x%d" % kv for kv in top))
