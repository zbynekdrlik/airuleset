"""#1461 line 5: `stop-check-status-marker.sh` Check A ("describes a background
state") misread a finished `## ✅ Work Complete` report that DESCRIBES a feature
or a past run ("the drain runs in the background", "the push ran in the
background"): 36 blocks, 3 of 4 sampled false. A completion report is exempt
from Check A; every other message keeps it."""
import json
import os
import subprocess
import tempfile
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


def _env():
    # own tmp-HOME env (#1046): the hook must never read this box's real ~/.claude
    home = tempfile.mkdtemp(prefix="sm1461-home-")
    return dict(os.environ, HOME=home)


def _run(msg):
    sid = "test-sm1461-" + uuid.uuid4().hex
    marker = "/tmp/airuleset-status-marker-block-" + sid
    try:
        r = subprocess.run(["bash", str(HOOK)], text=True, capture_output=True, env=_env(),
                           input=json.dumps({"last_assistant_message": msg, "session_id": sid}))
    finally:
        if os.path.exists(marker):
            os.remove(marker)
    return r


def test_completion_report_describing_background_passes():
    # Review round 2: the exemption needs the harness's task list, so the
    # payload carries an empty `background_tasks` (current Claude Code sends it).
    r = _run_payload({"last_assistant_message": REPORT, "background_tasks": []})
    assert r.returncode == 0 and r.stdout.strip() == "", r.stdout


def test_plain_done_with_background_still_blocks():
    r = _run("Kicked off the build, still running in the background.\n\n✅ DONE: build started.")
    assert r.returncode == 0 and '"block"' in r.stdout, r.stdout


def test_report_heading_must_start_a_line():
    msg = "Will write the ## ✅ Work Complete later; build running in the background.\n\n✅ DONE: x"
    r = _run(msg)
    assert '"block"' in r.stdout, r.stdout


# Review round 1: the exemption must not let a report claim done while work
# runs, must read the heading only as the FIRST line (not in a later fence),
# and must not depend on a SIGPIPE-prone pipe on a large message.
def _run_payload(payload):
    sid = "test-sm1461-" + uuid.uuid4().hex
    payload = dict(payload, session_id=sid)
    marker = "/tmp/airuleset-status-marker-block-" + sid
    try:
        return subprocess.run(["bash", str(HOOK)], text=True, capture_output=True, env=_env(),
                              input=json.dumps(payload))
    finally:
        if os.path.exists(marker):
            os.remove(marker)


def test_report_with_running_background_task_blocks():
    r = _run_payload({"last_assistant_message": REPORT,
                      "background_tasks": [{"type": "shell", "status": "running"}]})
    assert '"block"' in r.stdout, r.stdout


def test_report_with_finished_background_task_passes():
    r = _run_payload({"last_assistant_message": REPORT,
                      "background_tasks": [{"type": "shell", "status": "completed"}]})
    assert r.stdout.strip() == "", r.stdout


def test_heading_in_a_later_fence_does_not_exempt():
    msg = ("Kicked off the deploy, still running in the background.\n\n```\n"
           "## ✅ Work Complete\n```\n\n✅ DONE: started")
    assert '"block"' in _run(msg).stdout


def test_large_report_is_exempt_every_time():
    big = REPORT.replace("**Úloha:**", "**Úloha:** " + ("dlhý popis práce. " * 4000))
    assert len(big.encode()) > 60000
    for _ in range(6):
        r = _run_payload({"last_assistant_message": big, "background_tasks": []})
        assert r.stdout.strip() == "", r.stdout[:300]


def test_report_without_a_task_list_is_not_exempt():
    # Review round 2: absent / null / non-array `background_tasks` read as
    # "0 running" and failed open.
    for extra in ({}, {"background_tasks": None}, {"background_tasks": "running"}):
        r = _run_payload(dict({"last_assistant_message": REPORT}, **extra))
        assert '"block"' in r.stdout, extra
