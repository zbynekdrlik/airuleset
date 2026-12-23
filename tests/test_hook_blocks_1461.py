"""#1461: `scripts/hook_blocks.py` counts how often each hook stopped Claude, so that a change of
the hooks can be measured against the four weeks before it (5,645 stops, 12.11.-10.12.2026)."""
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import hook_blocks as hb  # noqa: E402

NOW = 1_800_000_000.0
DAY = 86400


def _entry(days, content):
    stamp = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(NOW - days * DAY))
    return json.dumps({"type": "user", "timestamp": stamp, "message": {"role": "user", "content": content}})


def _denied(days, hook):
    text = "PreToolUse:Bash hook error: [bash ~/devel/airuleset/hooks/%s.sh]: no" % hook
    return _entry(days, [{"type": "tool_result", "is_error": True, "content": text}])


def _write(home, name, *lines):
    f = home / ".claude/projects" / name
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("\n".join(lines) + "\n")
    os.utime(f, (NOW, NOW))


def test_it_counts_the_stops_of_the_last_days_with_the_subagents(tmp_path):
    _write(tmp_path, "-p/a.jsonl", _denied(1, "block-x"), _denied(9, "block-x"),
           _entry(2, "Stop hook feedback:\n[bash ~/devel/airuleset/hooks/stop-check-y.sh]: no"),
           _entry(1, [{"type": "tool_result", "content": "PreToolUse:Bash hook error: [bash block-x.sh]: quoted"}]),
           '{"broken": "hook error: [')
    _write(tmp_path, "-p/a/subagents/agent-1.jsonl", _denied(3, "block-x"))
    got = hb.count(tmp_path, days=7, now=NOW)
    assert got == {"hooks": {"block-x": 2, "stop-check-y": 1}, "calls": 3}


def test_an_account_without_transcripts_has_none(tmp_path):
    assert hb.count(tmp_path, days=7, now=NOW) == {"hooks": {}, "calls": 0}


def test_the_table_adds_the_accounts_up_and_names_the_one_that_did_not_answer():
    text = hb.table({"a@dev1": {"hooks": {"block-x": 3, "stop-check-y": 1}, "calls": 1000},
                     "b@dev1": {"hooks": {"block-x": 1}, "calls": 1000},
                     "c@dev1": {"error": "ssh failed"}}, days=7)
    lines = text.splitlines()
    assert "5 stops" in lines[0] and "2.5 per 1000 calls" in lines[0] and "2 accounts" in lines[0]
    assert lines[1].split() == ["4", "block-x", "a@dev1", "3,", "b@dev1", "1"]
    assert "c@dev1: ssh failed" in text


def test_only_live_accounts_are_asked(monkeypatch):
    import cli_fleet
    hosts = [{"name": "a@dev1", "user": "a"}, {"name": "p@dev1", "user": "p", "pending": True},
             {"name": "q@dev1", "user": "q", "paused": "dispute"}]
    monkeypatch.setattr(cli_fleet, "REMOTE_HOSTS", hosts)
    assert [h["name"] for h in hb.live_hosts()] == ["a@dev1"]
