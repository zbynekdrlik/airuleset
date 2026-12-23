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


def test_an_open_file_in_the_short_folder_keeps_the_long_one(box):
    pad = box.session(ENDED) / "scratchpad/old/build.bin"
    long = box.file(box.short.parent / box.key / ENDED / "tasks/a.output", 30).parent.parent
    (box.proc / "42/fd").mkdir()
    (box.proc / "42/fd/3").symlink_to(pad)
    assert box.sweep()[str(long)]["live"] is True
    assert box.refused(long)


@pytest.mark.parametrize("fresh", ["transcript", "the other folder"])
def test_the_newest_trace_of_a_session_is_its_age(box, fresh):
    """Somebody closes a session whose scratchpad was last written eight days ago: half an hour later
    the sweep took the folder, because it looked at nothing else."""
    short = box.session(ENDED, days=8 if fresh != "transcript" else 0.02)
    os.utime(short / "scratchpad/old/build.bin", (box.now - 8 * DAY,) * 2)
    long = box.file(box.short.parent / box.key / ENDED / "tasks/a.output", 0.02 if fresh != "transcript" else 8)
    for folder in (short, long.parent.parent):
        row = box.sweep()[str(folder)]
        assert row["live"] is False and "too recent" in row["reason"], folder


def test_a_transcript_in_another_project_folder_counts_for_the_long_name_too(box):
    long = box.file(box.short.parent / "-home-x-old" / ENDED / "scratchpad/a", 30).parent.parent
    box.session(ENDED, days=0.02)
    os.utime(long, (box.now - 30 * DAY,) * 2)
    assert box.ended()[str(long)] == "skip"
    assert "too recent" in box.sweep()[str(long)]["reason"]


def test_an_empty_folder_nobody_knows_goes_after_a_week(box):
    """Claude Code leaves one behind at every start; each cost a look at every process and transcript."""
    box.session(ENDED)
    old, young, used, link = (box.short / ("00000000000%d" % i) for i in range(2, 6))
    for d, days in ((old, 9), (young, 5), (used, 9), (link, 9)):
        (d / "scratchpad").mkdir(parents=True)
        if d == used:
            box.file(d / "scratchpad/a", 300)
        if d == link:
            (d / "scratchpad/app").symlink_to(box.home, target_is_directory=True)
        for x in (d / "scratchpad", d):
            os.utime(x, (box.now - days * DAY,) * 2)
    rows = {r["path"]: r["reason"] for r in cs.discover_claude_scratch_candidates(
        tmp_dir=box.tmp, uid=UID, now=box.now, min_age_days=0.125, proc_dir=str(box.proc), home=str(box.home))}
    assert rows[str(old)] is None and not box.refused(old)
    for d in (young, used, link):
        assert "kept" in rows[str(d)] and box.refused(d)


def test_transcripts_that_cannot_be_read_keep_the_long_name_too_and_say_why(box, monkeypatch):
    long = box.file(box.short.parent / box.key / ENDED / "scratchpad/a", 30).parent.parent
    box.session(ENDED)
    real = os.listdir

    def listdir(p="."):
        if str(p).endswith("/projects/" + box.key):
            raise PermissionError(13, "Permission denied", str(p))
        return real(p)
    monkeypatch.setattr(os, "listdir", listdir)
    reason = box.sweep()[str(long)]["reason"]
    assert "kept" in reason and "Permission denied" in reason
    assert box.ended()[str(long)] == "skip"
    assert box.refused(long)


def test_a_broken_session_record_keeps_an_empty_folder(box):
    d = box.short / "000000000002"
    d.mkdir(parents=True)
    os.utime(d, (box.now - 9 * DAY,) * 2)
    assert not box.refused(d)
    (box.home / ".claude/sessions/42.json").write_text('{"sessionId": ')
    assert box.refused(d)


@pytest.mark.parametrize("transcript", [True, False])
@pytest.mark.parametrize("where", ["short", "long"])
def test_a_job_that_outlived_its_session_keeps_the_folders_for_a_day(box, transcript, where):
    """The session ended yesterday, its detached job wrote the result an hour ago."""
    long = box.short.parent / box.key / ENDED
    short = box.session(ENDED, days=26 / 24)
    if not transcript:
        (box.home / ".claude/projects" / box.key / (ENDED + ".jsonl")).unlink()
        (box.home / ".claude/sessions/9.json").write_text(json.dumps({"sessionId": ENDED, "pid": 9, "cwd": "/home/x/devel/app"}))
    box.file(long / "tasks/a.output", 5)
    result = box.file((short if where == "short" else long) / "scratchpad/run/out/result.txt", 1 / 24)
    for d in [d for f in (short, long) for d in (f, *f.rglob("*")) if d.is_dir()]:
        os.utime(d, (box.now - 5 * DAY,) * 2)
    assert box.ended() == {str(short): "skip", str(long): "skip"}
    os.utime(result, (box.now - 2 * DAY,) * 2)
    assert box.ended() == {str(short): "delete", str(long): "delete"}


def test_the_data_of_an_ended_session_goes_a_live_one_keeps_it(box):
    """`~/.claude/tasks/<session>`: a check that cannot run keeps everything, so ask for the ended one."""
    from watchdog import disk_guard as dg
    box.session(LIVE, live=True), box.session(ENDED)
    for uuid in (LIVE, ENDED):
        d = box.file(box.home / ".claude/tasks" / uuid / "1.json", 400).parent
        os.utime(d, (box.now - 400 * DAY,) * 2)
    rows = {Path(r["path"]).name: r["reason"] for r in dg.discover_stale_claude_metadata(
        home=str(box.home), now=box.now, proc_dir=str(box.proc))}
    assert rows[ENDED] is None and "live session" in rows[LIVE]


def test_a_reading_that_broke_off_is_not_taken_for_complete(box, monkeypatch):
    ended = [box.session("74e50984-1111-2222-3333-44444444444%d" % i, days=0.05) for i in range(3)]
    for d in ended:
        os.utime(d / "scratchpad/old/build.bin", (box.now - 40 * DAY,) * 2)
        for x in (d / "scratchpad/old", d / "scratchpad", d):
            os.utime(x, (box.now - 40 * DAY,) * 2)
    monkeypatch.setattr(names.Sessions, "_read", lambda self, home: (_ for _ in ()).throw(MemoryError("full")))
    assert set(box.ended().values()) == {"skip"}
    assert all("full" in r["reason"] for r in box.sweep().values())


def test_the_sessions_are_read_once_per_pass(box, monkeypatch):
    for i in range(5):
        box.session("74e50984-1111-2222-3333-44444444444%d" % i)
    reads, real = [], names.Sessions._read
    monkeypatch.setattr(names.Sessions, "_read", lambda self, home: reads.append(1) or real(self, home))
    for discover in (box.sweep, box.ended):
        reads.clear()
        assert len(discover()) == 5
        assert len(reads) == 1, discover


def test_a_folder_name_the_disk_cannot_hold_does_not_end_the_pass(box):
    ended = box.session(ENDED)
    (box.home / ".claude/sessions/42.json").write_text(json.dumps({"sessionId": LIVE, "pid": 42, "cwd": "/x" * 200}))
    live = box.folder(names.short_name(LIVE))
    rows = box.sweep()
    assert rows[str(live)]["live"] is True and rows[str(ended)]["reason"] is None


def test_a_link_is_not_used_by_being_looked_at(tmp_path):
    """Reading a link's target counts as reading the link, and the walk does it on every pass."""
    now, d = time.time(), tmp_path / "bin"
    d.mkdir()
    (d / "jq").symlink_to("/usr/bin/jq")
    os.utime(d / "jq", (now, now - 30 * DAY), follow_symlinks=False)
    assert cs.scratch_use_stat(d)[2] == pytest.approx(now, abs=2)       # links alone free nothing: kept
    (d / "old.o").write_bytes(b"x")
    os.utime(d / "old.o", (now - 20 * DAY,) * 2)
    assert cs.scratch_use_stat(d)[2] == pytest.approx(now - 20 * DAY, abs=2)


def test_a_project_folder_that_is_called_s_is_not_mistaken(box):
    """Only `claude-<uid>/s` holds short names; anywhere else `s` is a plain folder."""
    d = box.short.parent / box.key / ENDED / "s" / names.short_name(LIVE)
    known = names.Sessions(str(box.home))
    assert known.of(d) is None
    assert known.of(Path(box.short.parent / box.key / ENDED)) == (box.key, ENDED)
