"""#1451: a nightly ``git gc`` must not make every worktree of a repo look busy.

david3@subdev (9.12.2026): every ``~/cycles-wt/*`` worktree of odoo-erp had its
admin ``logs/HEAD`` rewritten at 03:13 by a repo-wide gc / reflog expire, while
its newest reflog ENTRY was ~270 h old. The recency gate read the file's mtime,
so 1391 log lines said "too recent (< 24h idle)" and nothing was reclaimed.
Recency now reads the newest reflog entry's own timestamp. Real git, no network.
"""
import os
import subprocess
import time

import pytest

import cli_worktree_common as cwc
from cli_lane_live_gate import LiveLaneGate
from watchdog import disk_guard_worktrees as dgw

DAY = 86400


def _git(cwd, *args, when=None):
    env = dict(os.environ)
    if when is not None:
        stamp = "%d +0000" % when
        env.update(GIT_COMMITTER_DATE=stamp, GIT_AUTHOR_DATE=stamp)
    r = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t",
                        "-c", "init.defaultBranch=main", *args],
                       cwd=str(cwd), capture_output=True, text=True, env=env)
    assert r.returncode == 0, (args, r.stderr)
    return r.stdout.strip()


def _admin(repo, wt):
    return repo / ".git" / "worktrees" / wt.name


def _age_all(repo, wt, when):
    """Every recency signal sits at ``when``: admin files and the tree."""
    for p in [wt] + list(wt.iterdir()):
        os.utime(p, (when, when), follow_symlinks=False)
    for rel in ("HEAD", "index", "logs/HEAD", "ORIG_HEAD"):
        p = _admin(repo, wt) / rel
        if p.exists():
            os.utime(p, (when, when))


@pytest.fixture
def box(tmp_path):
    old = int(time.time()) - 10 * DAY
    home = tmp_path / "home"
    (home / "devel").mkdir(parents=True)
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "-q", "--bare", str(origin))
    _git(home / "devel", "init", "-q", "x")
    repo = home / "devel" / "x"
    (repo / "README").write_text("x")
    _git(repo, "add", "README")
    _git(repo, "commit", "-q", "-m", "init", when=old)
    _git(repo, "remote", "add", "origin", str(origin))
    _git(repo, "push", "-q", "origin", "main")
    cyc = home / "cycles-wt"
    cyc.mkdir()
    wts = {}
    for name, push in (("10746-red", True), ("dirty", True), ("unpushed", False)):
        path = cyc / name
        _git(repo, "worktree", "add", "-q", str(path), "-b", "t-" + name, when=old)
        (path / (name + ".txt")).write_text(name)
        _git(path, "add", name + ".txt", when=old)
        _git(path, "commit", "-q", "-m", name, when=old)
        if push:
            _git(path, "push", "-q", "origin", "t-" + name)
        wts[name] = path
    (wts["dirty"] / "notes.md").write_text("uncommitted\n")
    _git(repo, "fetch", "-q", "origin")
    for path in wts.values():
        _age_all(repo, path, old)
        # the nightly gc: logs/HEAD rewritten NOW, its newest entry still old
        os.utime(_admin(repo, path) / "logs" / "HEAD", None)
    return {"home": home, "repo": repo, "wts": wts}


def test_a_gc_rewritten_reflog_reads_by_its_newest_entry(box):
    wt = box["wts"]["10746-red"]
    age = cwc._worktree_recency_age_s(str(box["repo"]), str(wt), time.time())
    assert age is not None and age > 9 * DAY, age


def test_a_new_reflog_entry_still_reads_recent(box):
    wt = box["wts"]["10746-red"]
    _git(wt, "checkout", "-q", "-b", "fresh")
    for p in [wt] + list(wt.iterdir()):
        os.utime(p, (time.time() - 10 * DAY,) * 2, follow_symlinks=False)
    for rel in ("HEAD", "index"):
        os.utime(_admin(box["repo"], wt) / rel, (time.time() - 10 * DAY,) * 2)
    age = cwc._worktree_recency_age_s(str(box["repo"]), str(wt), time.time())
    assert age < 3600, age


def test_an_unparseable_reflog_falls_back_to_its_mtime(box):
    wt = box["wts"]["10746-red"]
    (_admin(box["repo"], wt) / "logs" / "HEAD").write_text("garbage without a stamp\n")
    age = cwc._worktree_recency_age_s(str(box["repo"]), str(wt), time.time())
    assert age < 3600, age


def test_the_lane_source_plans_the_idle_lane_and_keeps_dirty_and_unpushed(box):
    now = time.time()
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr("cli_live_snapshot.batch_checker", lambda **kw: (lambda p: False))
        rows = dgw.discover_stale_agent_worktrees(
            home=str(box["home"]), now=now, live_gate=LiveLaneGate(ids=set(), now=now))
    lanes = {os.path.basename(r["path"]): r for r in rows if r.get("cls") == "lane-worktree"}
    assert lanes["10746-red"]["kind"] == "worktree-remove", lanes["10746-red"]
    assert lanes["dirty"]["kind"] == "skip" and "dirty" in lanes["dirty"]["reason"]
    assert lanes["unpushed"]["kind"] == "skip"
    assert "origin" in lanes["unpushed"]["reason"] or "ref" in lanes["unpushed"]["reason"]
