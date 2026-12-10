"""#1461 line 5: `stop-check-status-marker.sh` Check A ("describes a background
state") misread a finished `## ✅ Work Complete` report that DESCRIBES a feature
or a past run ("the drain runs in the background", "the push ran in the
background"): 36 blocks, 3 of 4 sampled false. A completion report is exempt
from Check A; every other message keeps it."""
import json
import os
import subprocess
import uuid
from pathlib import Path

HOOK = Path(__file__).resolve().parent.parent / "hooks" / "stop-check-status-marker.sh"

REPORT = (
    "## ✅ Work Complete\n\n"
    "**Úloha:** disk guard na dev2.\n\n"
    "**Riešenie:** rung teraz beží v pozadí; the drain runs in the background every poll.\n\n"
    "✅ Overené: plan 1/1 · review 0 🔴 0 🟡 0 🔵 · Výstup: 27.7 G freed · playbook: none\n\n"
    "✅ DONE: dev2 drain fixed"
)


def _run(msg):
    sid = "test-sm1461-" + uuid.uuid4().hex
    marker = "/tmp/airuleset-status-marker-block-" + sid
    try:
        r = subprocess.run(["bash", str(HOOK)], text=True, capture_output=True,
                           input=json.dumps({"last_assistant_message": msg, "session_id": sid}))
    finally:
        if os.path.exists(marker):
            os.remove(marker)
    return r


def test_completion_report_describing_background_passes():
    r = _run(REPORT)
    assert r.returncode == 0 and r.stdout.strip() == "", r.stdout


def test_plain_done_with_background_still_blocks():
    r = _run("Kicked off the build, still running in the background.\n\n✅ DONE: build started.")
    assert r.returncode == 0 and '"block"' in r.stdout, r.stdout


def test_report_heading_must_start_a_line():
    msg = "Will write the ## ✅ Work Complete later; build running in the background.\n\n✅ DONE: x"
    r = _run(msg)
    assert '"block"' in r.stdout, r.stdout
