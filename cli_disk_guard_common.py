"""Shared renderers of the disk-guard ROOT drains (#895 drain, #1456 rung).

A zero-import leaf: the journal line every root drain script logs through,
and the oneshot service / persistent timer unit shapes. Both
`cli_disk_guard_root` (the #895 drain) and `cli_disk_guard_tmp_scratch` (the
#1456 /tmp scratch rung) render through it, so neither depends on the other.
"""

# The #895 drain's journal line: the caller sets ``log``; each entry is one
# UTC-stamped line appended to it.
JOURNAL_FN = '_log() { echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) $*" >> "$log"; }\n'


def render_oneshot_service(header, description, script, extra=(), interpreter="/bin/bash", after=""):
    """A managed oneshot unit running ``<interpreter> <script>``; ``after``: a target it waits for."""
    wait = "After=%s\nWants=%s\n" % (after, after) if after else ""
    return ("".join("# %s\n" % h for h in header)
            + "[Unit]\nDescription=%s\n%s\n[Service]\nType=oneshot\n" % (description, wait)
            + "".join(line + "\n" for line in extra)
            + "ExecStart=%s %s\n" % (interpreter, script))


def render_timer(header, description, schedule, unit):
    """A managed persistent timer triggering ``unit``."""
    return ("".join("# %s\n" % h for h in header)
            + "[Unit]\nDescription=%s\n\n[Timer]\n" % description
            + "".join(line + "\n" for line in schedule)
            + "Persistent=true\nUnit=%s\n\n[Install]\nWantedBy=timers.target\n" % unit)
