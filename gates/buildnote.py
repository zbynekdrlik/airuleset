"""gates.buildnote -- after a Cargo command on a nearly full disk: tell the session which build
folders its account holds (#1506). Entry for hooks/nudge-old-builds.sh.

Only the project knows which of its copies (worktrees, reviews, scratch) it still needs, so the
disk guard's clean-up by rule has to wait a day or more. Who fills the disk is compiling, and that is
the moment to ask. The sizes come from the disk guard's hourly pass (``target-cap.json``).
"""
import json
import os
import sys
import time

FULL_PCT = 85                # as in watchdog/disk_guard_target_cap.py (a test compares them)
MIN_TOTAL = 10 << 30
MIN_FOLDER = 1 << 30
ROWS = 8
AGAIN_S = 3 * 3600
AMONG_WORK = "; it lies among the work products: only this build folder may go, nothing beside it"


def disk(path):
    """(percent used as ``df`` counts it, GB free)"""
    test = os.environ.get("AIRULESET_TEST_DISK")
    if test:
        return tuple(int(n) for n in test.split())
    v = os.statvfs(path)
    used = v.f_blocks - v.f_bfree
    return -(-used * 100 // (used + v.f_bavail or 1)), v.f_bavail * v.f_frsize >> 30


def project(path):
    """What names the project a folder belongs to: the origin of its repository (a second clone has the same),
    else the repository's folder; None outside of one. Reads files only, no git."""
    while not os.path.lexists(os.path.join(path, ".git")):
        if os.path.dirname(path) == path:
            return None
        path = os.path.dirname(path)
    git = os.path.join(path, ".git")
    try:
        if os.path.isfile(git):                             # a worktree or a submodule
            with open(git, encoding="utf-8") as f:
                git = os.path.join(path, f.read().split("gitdir:", 1)[1].strip()).split("/worktrees/")[0]
        with open(os.path.join(git, "config"), encoding="utf-8") as f:
            origin = f.read().split('[remote "origin"]', 1)[1].split("url =", 1)[1].split("\n", 1)[0].strip()
    except (OSError, ValueError, IndexError):
        return os.path.realpath(git)
    if origin.startswith(("/", "file://")):                 # a clone of the folder beside it
        return project(origin.removeprefix("file://")) if os.path.isdir(origin.removeprefix("file://")) else origin
    return "/".join(origin.removesuffix(".git").replace(":", "/").split("/")[-2:]).lower()


def last_build(target):
    """The newest time of the folders Cargo writes into, two levels down."""
    newest = os.stat(target).st_mtime
    for folder in (target, *[e.path for e in os.scandir(target) if e.is_dir(follow_symlinks=False)]):
        newest = max([newest] + [e.stat().st_mtime for e in os.scandir(folder) if e.is_dir(follow_symlinks=False)])
    return newest


def builds(home, mine):
    """[(bytes, folder, time of the last build, in a repository)] of the project ``mine`` and of folders in no
    repository, the largest first; [] without a measurement."""
    try:
        with open(os.path.join(home, ".claude", "disk-guard", "target-cap.json"), encoding="utf-8") as f:
            targets = json.load(f)["targets"].items()
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return []
    out = []
    for path, rec in targets:
        size = rec.get("bytes") if isinstance(rec, dict) else None
        if not isinstance(size, (int, float)) or size < MIN_FOLDER or not os.path.isdir(path):
            continue
        owner = project(os.path.dirname(path))
        if owner in (mine, None):
            seen = [rec["built"]] if isinstance(rec.get("built"), (int, float)) else []
            try:
                seen.append(last_build(path))
            except OSError:                                 # a build changes it right now, or it is not readable
                pass                                        # airuleset:script-ok what the disk guard saw is left
            out.append((size, path, max(seen, default=None), owner is not None))
    return sorted(out, key=lambda b: -b[0])


def among_work(home, path):
    """It lies in the owner's data (#1380), also when that folder is a link."""
    path = os.path.realpath(path)
    return any(path.startswith(os.path.realpath(os.path.join(home, d)) + os.sep) for d in (".claude/work-products", "uploads"))


def note(home, now, cwd):
    """The text for Claude, or None. At most one in AGAIN_S for the account."""
    percent, free = disk(home)
    if percent <= FULL_PCT:
        return None
    stamp = os.path.join(home, ".claude", "disk-guard", "build-note")
    if os.path.exists(stamp) and now - os.stat(stamp).st_mtime < AGAIN_S:
        return None
    found = builds(home, project(cwd))
    total = sum(size for size, _, _, known in found if known)
    if sum(size for size, *_ in found) < MIN_TOTAL:
        return None
    with open(stamp, "w", encoding="utf-8"):
        os.utime(stamp, (now, now))
    rows = ["- %d GB %s (last build %s%s%s)" % (size >> 30, path.replace(home, "~", 1),
                                                "unknown" if last is None else "%d h ago" % ((now - last) // 3600),
                                                "" if known else ", in no repository",
                                                AMONG_WORK if among_work(home, path) else "")
            for size, path, last, known in found[:ROWS]]
    if len(found) > ROWS:
        rows.append("- and %d smaller ones" % (len(found) - ROWS))
    return ("The disk of this computer is %d %% full, %d GB free, and all projects on it share it. The build "
            "folders of your project hold %d GB:\n%s\nPlease delete now those that the work in hand does not "
            "need: worktrees already merged, finished reviews and test copies, old target folders. What you or "
            "another agent of this session still builds in stays, and so does a folder you do not know. A subagent "
            "deletes only its own and names the others in its report." % (percent, free, total >> 30, "\n".join(rows)))


def main():
    payload = json.load(sys.stdin)
    if "cargo" not in str((payload.get("tool_input") or {}).get("command")):
        return
    text = note(os.path.expanduser("~"), time.time(), payload.get("cwd") or os.getcwd())
    if text:
        json.dump({"hookSpecificOutput": {"hookEventName": payload.get("hook_event_name") or "PostToolUse",
                                          "additionalContext": text}}, sys.stdout)


if __name__ == "__main__":
    main()
