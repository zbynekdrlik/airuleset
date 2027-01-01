"""airuleset webterm: how often each control of the phone's page is used (#1659).

The page sends the names of the controls it counted (`POST /phone-use`), never a text
or a project; the day's sums are kept beside the page, `phone-use.json`:
`{"2027-01-02": {"send": 12, "voice-send": 3, …}}`. Read it before the page is changed
again: the bar of twelve keys it replaced was built without one number.
"""
import json
import os
import re
import time
from pathlib import Path

PHONE_USE_FILE = "phone-use.json"
MAX_PHONE_USE_BODY = 4 * 1024
MAX_NAMES = 60                          # a day's; the page has about thirty
MAX_COUNT = 10000                       # of one name in one bundle
KEEP_DAYS = 120
_NAME_RE = re.compile(r"[a-z][a-z-]{0,23}")


def parse(body):
    """The counts of one bundle, or None when it is anything else."""
    try:
        data = json.loads(body)
    except ValueError:
        return None
    if not isinstance(data, dict) or not 0 < len(data) <= MAX_NAMES:
        return None
    for name, n in data.items():
        if not _NAME_RE.fullmatch(name) or type(n) is not int or not 0 < n <= MAX_COUNT:
            return None
    return data


def read(dash_dir):
    """`{day: {name: count}}`; an absent or broken file reads as empty."""
    try:
        data = json.loads((Path(dash_dir) / PHONE_USE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def add(dash_dir, counts, day=None):
    """Add one bundle to the day's sums. Raises OSError when it cannot be written."""
    days, day = read(dash_dir), day or time.strftime("%Y-%m-%d")
    sums = days.setdefault(day, {})
    for name, n in counts.items():
        if name in sums or len(sums) < MAX_NAMES:
            sums[name] = sums.get(name, 0) + n
    days = {d: days[d] for d in sorted(days)[-KEEP_DAYS:]}
    path = Path(dash_dir) / PHONE_USE_FILE
    tmp = path.with_name(".%s.%d.tmp" % (PHONE_USE_FILE, os.getpid()))
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(days, fh, sort_keys=True)
    os.replace(str(tmp), str(path))
