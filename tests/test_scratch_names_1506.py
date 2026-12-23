"""#1506: Claude Code names a session's scratch folder `claude-<uid>/s/<12 digits>` now.
The guard knew only the name with the UUID: an ended session's folder stayed, a live
session's old files stayed, and `s/` as a whole counted as one entry that goes after
seven quiet days, live sessions included.
"""
import json
import os
import time
from pathlib import Path

import pytest

import cli_scratch_names as names
import cli_scratch_sweep as cs
from watchdog.disk_guard_runner import discover_session_scratch

DAY = 86400.0
LIVE = "f219f0e3-5555-6666-7777-888888888888"
ENDED = "74e50984-1111-2222-3333-444444444444"
UID = os.getuid()


class Box:
    """One account: a home with transcripts and session records, a /tmp and a /proc."""

    def __init__(self, root):
        self.now = time.time()
        self.home, self.tmp, self.proc = root / "home", root / "tmp", root / "proc"
        self.key = "-home-x-devel-app"
        for d in (self.home / ".claude/projects" / self.key, self.home / ".claude/sessions", self.tmp, self.proc / "42"):
            d.mkdir(parents=True)
        self.short = self.tmp / ("claude-%d" % UID) / "s"

    def session(self, uuid, live=False, days=30, suffix=".jsonl"):
        t = self.home / ".claude/projects" / self.key / (uuid + suffix)
        t.write_text("{}\n")
        os.utime(t, (self.now - days * DAY,) * 2)
        if live:
            (self.home / ".claude/sessions/42.json").write_text(json.dumps({"sessionId": uuid, "pid": 42, "cwd": "/home/x/devel/app"}))
        return self.folder(names.short_name(uuid), days)

    def folder(self, name, days=30):
        d = self.short / name
        self.file(d / "scratchpad/old/build.bin", days)
        return d

    def file(self, path, days):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x" * 5000)
        os.utime(path, (self.now - days * DAY,) * 2)
        return path

    def sweep(self):
        return {r["path"]: r for r in cs.discover_claude_scratch_candidates(
            tmp_dir=self.tmp, uid=UID, now=self.now, proc_dir=str(self.proc), home=str(self.home))}

    def ended(self):
        return {r["path"]: r["kind"] for r in discover_session_scratch(
            tmp_dir=str(self.tmp), uid=UID, now=self.now, proc_dir=str(self.proc), home=str(self.home))}

    def refused(self, path):
        return cs.scratch_session_live_recheck(str(path), home=str(self.home), now=self.now, proc_dir=str(self.proc))


@pytest.fixture
def box(tmp_path):
    return Box(tmp_path)


def test_the_short_name_is_the_one_claude_code_uses():
    """A pair read on dev1, 23.12.2026."""
    assert names.short_name("90bc51f3-acd5-4a3b-bdef-5ad6364d6e1d") == "891401047820"


def test_the_folder_of_short_names_is_never_one_entry(box):
    live = box.session(LIVE, live=True)
    ended = box.session(ENDED)
    rows = box.sweep()
    assert str(box.short) not in rows
    assert rows[str(live)]["live"] is True and "kept" in rows[str(live)]["reason"]
    assert rows[str(ended)]["reason"] is None
    assert (rows[str(ended)]["uuid"], rows[str(ended)]["cwd_key"]) == (ENDED, box.key)


def test_old_files_of_a_live_session_age_and_new_ones_stay(box):
    live = box.session(LIVE, live=True)
    new = box.file(live / "scratchpad/new/a.txt", 0.1).parent
    kids = {c["path"]: c["reason"] for c in box.sweep()[str(live)]["stale_children"]}
    assert kids[str(live / "scratchpad/old")] is None
    assert str(new) not in kids


def test_the_folder_of_an_ended_session_goes_a_live_one_stays(box):
    live, ended = box.session(LIVE, live=True), box.session(ENDED)
    assert box.ended() == {str(live): "skip", str(ended): "delete"}


def test_a_compressed_transcript_still_names_its_session(box):
    ended = box.session(ENDED, suffix=".jsonl.gz")
    assert box.sweep()[str(ended)]["reason"] is None


def test_a_session_without_a_transcript_yet_is_known_by_its_record(box):
    live = box.session(LIVE, live=True)
    (box.home / ".claude/projects" / box.key / (LIVE + ".jsonl")).unlink()
    assert box.sweep()[str(live)]["live"] is True
    assert box.ended()[str(live)] == "skip"
    assert box.refused(live)


def test_a_name_nobody_knows_is_kept(box):
    box.session(ENDED)
    stranger = box.folder("000000000001")
    assert "kept" in box.sweep()[str(stranger)]["reason"]
    assert box.ended()[str(stranger)] == "skip"
    assert box.refused(stranger)


def test_an_unreadable_home_keeps_everything(box, monkeypatch):
    ended = box.session(ENDED)
    real = os.listdir

    def listdir(p="."):
        if str(p).startswith(str(box.home)):
            raise PermissionError(13, "no")
        return real(p)
    monkeypatch.setattr(os, "listdir", listdir)
    assert "kept" in box.sweep()[str(ended)]["reason"]
    assert box.ended()[str(ended)] == "skip"
    assert box.refused(ended)


def test_the_check_before_a_delete_knows_the_short_name(box):
    live, ended = box.session(LIVE, live=True), box.session(ENDED)
    assert box.refused(live)
    assert not box.refused(ended)
    assert not box.refused(live / "scratchpad/old")
    assert box.refused(box.file(live / "scratchpad/new/a.txt", 0.1).parent)


def test_a_session_resumed_after_the_plan_is_kept_by_the_daily_sweep(box):
    """The sweep looked only for an open file before the delete; the guard asks the record too."""
    folders = [box.session(LIVE), box.short.parent / box.key / LIVE]
    box.file(folders[1] / "scratchpad/a.txt", 30)
    ended = box.session(ENDED)
    rows = list(box.sweep().values())
    assert {r["path"] for r in rows if r["reason"] is None} == {str(f) for f in folders + [ended]}
    box.session(LIVE, live=True)
    cs.sweep_claude_scratch(uid=UID, now=box.now, proc_dir=str(box.proc), home=str(box.home), candidates=rows,
                            force=True, log_path=box.home / "log", state_path=box.home / "state")
    assert [f.is_dir() for f in folders + [ended]] == [True, True, False]


def test_the_newest_transcript_of_a_session_decides(box, monkeypatch):
    """A copy of the session in another project folder is older, in whatever order they are listed."""
    ended = box.session(ENDED, days=0.05)
    old = box.home / ".claude/projects/-home-x-old"
    old.mkdir()
    (old / (ENDED + ".jsonl.gz")).write_text("")
    os.utime(old / (ENDED + ".jsonl.gz"), (box.now - 40 * DAY,) * 2)
    os.utime(ended, (box.now - 40 * DAY,) * 2)
    real = os.listdir
    for back in (False, True):
        monkeypatch.setattr(os, "listdir", lambda p=".", back=back: sorted(real(p), reverse=back))
        assert box.ended()[str(ended)] == "skip", back


@pytest.mark.parametrize("name", ["950513333180-2", "95051333318", "new-format"])
def test_another_name_among_the_short_ones_is_kept(box, name):
    d = box.folder(name)
    assert "kept" in box.sweep()[str(d)]["reason"]
    assert box.ended()[str(d)] == "skip"
    assert box.refused(d)


def test_the_folder_of_short_names_that_cannot_be_listed_is_kept(box, monkeypatch):
    box.session(LIVE, live=True)
    real = os.listdir

    def listdir(p="."):
        if str(p) == str(box.short):
            raise OSError(24, "Too many open files")
        return real(p)
    monkeypatch.setattr(os, "listdir", listdir)
    assert "kept" in box.sweep()[str(box.short)]["reason"]
    assert box.refused(box.short)


def test_an_open_file_in_one_folder_of_a_session_keeps_the_other(box):
    """Claude Code keeps the task output under the long name and the scratchpad under the short one."""
    short = box.session(ENDED)
    out = box.file(box.short.parent / box.key / ENDED / "tasks/a.output", 30)
    (box.proc / "42/fd").mkdir()
    (box.proc / "42/fd/3").symlink_to(out)
    assert box.sweep()[str(short)]["live"] is True
    assert box.ended()[str(short)] == "skip"
    assert box.refused(short)


def test_a_project_folder_that_is_called_s_is_not_mistaken(box):
    """Only `claude-<uid>/s` holds short names; anywhere else `s` is a plain folder."""
    d = box.short.parent / box.key / ENDED / "s" / names.short_name(LIVE)
    assert names.session_of(d, str(box.home)) is None
    assert names.session_of(Path(box.short.parent / box.key / ENDED), str(box.home)) == (box.key, ENDED)
