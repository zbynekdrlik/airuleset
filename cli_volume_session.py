"""#1393 — Claude Code session data on the box's data volume.

The gk root disk filled with LIVE session data the disk-guard may not touch:
each session's scratch (`/tmp/claude-<uid>`) and `~/.claude/projects`. A box
that declares a `volume` in `cli_fleet.REMOTE_HOSTS` (#999) gets both off root:

  * scratch: the managed launcher exports `CLAUDE_CODE_TMPDIR=<mount>/tmp-<user>`
    (Claude Code then uses `<that>/claude-<uid>`), decided at EVERY launch: only
    when the volume is mounted and the dir is a real, own, writable directory.
    Claude Code 2.1.332 ABORTS when it cannot create its temp dir (probe on
    #1393), so a value fixed at install time (settings.json `env`) would stop
    every new session after the volume went missing. `install` creates the dir
    (0700, the account's) with `sudo -n`, only on a mounted volume;
  * every scratch reader walks `claude_scratch_roots()` (legacy /tmp, the
    volume, `$CLAUDE_CODE_TMPDIR`), so the volume scratch ages out like /tmp;
  * `~/.claude/projects` is a `relocate` entry; a `~/` relocation proceeds only
    while no `claude` process of the account runs (`render_generic_relocation`),
    and only through the explicit `airuleset.py volume --apply`.

Stdlib leaf: `cli_disk_guard_root` is imported lazily, never the facade.
"""

import os
import pwd
import shlex
import stat
import subprocess
import sys
from pathlib import Path

LEGACY_TMP = "/tmp"
_RESOLVE = object()


def account_name():
    """The invoking UNIX account (pw_name from the uid, the #839 source)."""
    return pwd.getpwuid(os.getuid()).pw_name


def _box_decl():
    """This box's `volume` declaration, or None (never raises)."""
    try:
        from cli_disk_guard_root import _local_volume_decl
        return _local_volume_decl()
    except Exception as e:  # noqa: BLE001 — a reader must never break its caller
        print("  volume session: declaration read failed (%r)" % e, file=sys.stderr)
        return None


def volume_tmpdir(decl, user):
    """`<mount>/tmp-<user>`: the ONE formula for the account's scratch dir on
    the data volume (launcher, install step and roots helper all use it)."""
    mount = (decl or {}).get("mount") or ""
    if not mount.strip("/") or not user:
        return None
    return mount.rstrip("/") + "/tmp-" + user


def claude_scratch_roots(uid=None, decl=_RESOLVE, user=None, environ=None,
                         tmp_dir=LEGACY_TMP):
    """Every per-uid Claude Code scratch root this account may have: the legacy
    `/tmp/claude-<uid>` (sessions started before the move, or off-launcher),
    `<volume tmpdir>/claude-<uid>`, and `$CLAUDE_CODE_TMPDIR/claude-<uid>`
    when set to an absolute path. Deduped by realpath, legacy first. A root
    that does not exist is the reader's no-op (each reader re-checks name,
    owner and symlink per root)."""
    uid = os.getuid() if uid is None else uid
    name = "claude-%d" % uid
    if decl is _RESOLVE:
        decl = _box_decl()
    bases = [tmp_dir]
    vt = volume_tmpdir(decl, user or (account_name() if decl else None))
    if vt:
        bases.append(vt)
    ct = (os.environ if environ is None else environ).get("CLAUDE_CODE_TMPDIR", "")
    if ct and os.path.isabs(ct):
        bases.append(ct)
    out, seen = [], set()
    for b in bases:
        p = Path(b) / name
        key = os.path.realpath(str(p))
        if key not in seen:
            seen.add(key)
            out.append(p)
    return out


def scratch_roots(tmp_dir=None, uid=None, roots=None):
    """The roots a scratch reader walks: `roots` when injected; exactly
    `<tmp_dir>/claude-<uid>` when a caller passes `tmp_dir` (the seam every
    reader already had); else every root of this account."""
    if roots is not None:
        return [Path(r) for r in roots]
    if tmp_dir is not None:
        return [Path(tmp_dir) / ("claude-%d" % (os.getuid() if uid is None else uid))]
    return claude_scratch_roots(uid=uid)


def own_scratch_roots(tmp_dir=None, uid=None, roots=None):
    """`scratch_roots` narrowed to what a reader may walk: named `claude-<uid>`,
    a real directory (never through a symlink), owned by `uid`. A missing root
    is simply absent."""
    uid = os.getuid() if uid is None else uid
    out = []
    for r in scratch_roots(tmp_dir, uid, roots):
        try:
            st = os.lstat(r)
        except OSError:
            continue
        if r.name == "claude-%d" % uid and stat.S_ISDIR(st.st_mode) and st.st_uid == uid:
            out.append(r)
    return out


def launcher_block(decl=_RESOLVE, user=None):
    """The managed launcher's `CLAUDE_CODE_TMPDIR` block ("" without a volume).
    Runs before the mode `case`, so every mode gets it. Each check sits in the
    `if` condition, so a missing `mountpoint` reads as "not mounted" and never
    trips `set -e`; an already set value (the owner's choice) is kept."""
    if decl is _RESOLVE:
        decl = _box_decl()
    d = volume_tmpdir(decl, user or (account_name() if decl else None))
    if not d:
        return ""
    q, m = shlex.quote(d), shlex.quote(decl["mount"])
    return (
        "# #1393: session scratch on the data volume, decided at EVERY launch: a\n"
        "# mounted volume and a real, own, writable dir, else /tmp (Claude Code\n"
        "# aborts when it cannot create its temp dir).\n"
        'if [ -z "${CLAUDE_CODE_TMPDIR:-}" ] && mountpoint -q %s 2>/dev/null \\\n'
        "    && [ -d %s ] && [ ! -L %s ] && [ -O %s ] && [ -w %s ]; then\n"
        "  export CLAUDE_CODE_TMPDIR=%s\n"
        "fi" % (m, q, q, q, q, q))


def _own_dir(path):
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return None
    return stat.S_ISDIR(st.st_mode) and st.st_uid == os.getuid()


def ensure_volume_tmpdir(decl=_RESOLVE, user=None, run=None, ismount=os.path.ismount):
    """install step: create `<mount>/tmp-<user>` (0700, the account's) with
    `sudo -n`, ONLY when the declared mount is a real mountpoint (never into
    the empty mountpoint dir on the root disk). Moves no data, non-fatal.
    Returns the status line, or None off a volume box."""
    if decl is _RESOLVE:
        decl = _box_decl()
    d = volume_tmpdir(decl, user or (account_name() if decl else None))
    if not d:
        return None
    if not ismount(decl["mount"]):
        return "volume tmpdir: %s not mounted — session scratch stays in /tmp" % decl["mount"]
    own = _own_dir(d)
    if own:
        return "volume tmpdir: %s ready (new sessions keep scratch there)" % d
    if own is False:
        return ("WARN volume tmpdir: %s exists but is not an own directory — "
                "the launcher keeps /tmp" % d)
    run = run or subprocess.run
    argv = ["sudo", "-n", "install", "-d", "-m", "0700", "-o", str(os.getuid()),
            "-g", str(os.getgid()), d]
    try:
        r = run(argv, capture_output=True, text=True, timeout=30)
        rc, err = getattr(r, "returncode", 1), (getattr(r, "stderr", "") or "").strip()
    except Exception as e:  # noqa: BLE001 — non-fatal install step
        rc, err = None, repr(e)
    if rc == 0 and _own_dir(d):
        return "volume tmpdir: %s created (new sessions keep scratch there)" % d
    return ("WARN volume tmpdir: could not create %s (rc=%s %s) — the launcher "
            "keeps /tmp" % (d, rc, err[:160]))


def volume_install_status():
    """install's volume lines: the #1393 tmpdir step, then the #999 status."""
    from cli_disk_guard_root import volume_install_status as status
    tmp_line = ensure_volume_tmpdir()
    return status() if tmp_line is None else "%s\n  %s" % (tmp_line, status())


def render_generic_relocation(a, orig, target, base, guard_user=None):
    """The generic `relocate` branch (rsync, mv aside, symlink) appended via
    `a`. `guard_user` (a `~/` entry: the account's own data) adds the live-use
    guard: proceed only when `pgrep -u <user> -x claude` exits 1 (no session),
    checked before the copy and again before the move, because a transcript
    appended during the rsync would be lost and one appended after the mv would
    land in the moved-aside copy. rc 0 (session) or any error = skip, original
    untouched, exit 0."""
    a("# relocate %s" % base)
    a("if [ -L '%s' ] && [ -d '%s' ]; then" % (orig, target))
    a("  echo 'volume: %s already relocated — skip'" % base)
    a("elif [ -e '%s' ]; then" % orig)
    ind = "  "
    if guard_user:
        pg = "pgrep -u %s -x claude >/dev/null 2>&1 || _pg=$?" % shlex.quote(guard_user)
        a("  _pg=0; " + pg)
        a('  if [ "$_pg" != 1 ]; then')
        a("    echo \"volume: %s relocation SKIPPED — a claude session of %s is "
          "running or undeterminable (pgrep rc $_pg); run again at a session-free "
          "moment\"" % (base, guard_user))
        a("  else")
        ind = "    "
    a(ind + "mkdir -p '%s'" % target)
    a(ind + "rsync -aHAX '%s/' '%s/'" % (orig, target))
    if guard_user:
        a("    _pg=0; " + pg)
        a('    if [ "$_pg" != 1 ]; then')
        a("      echo \"volume: %s relocation ABORTED — a claude session of %s "
          "started during the copy (pgrep rc $_pg); original kept\"" % (base, guard_user))
        a("    else")
        ind = "      "
    a(ind + "mv '%s' '%s.relocated-'\"$_vol_date\"" % (orig, orig))
    a(ind + "ln -s '%s' '%s'" % (target, orig))
    a(ind + "echo 'volume: %s relocated -> %s'" % (base, target))
    if guard_user:
        a("    fi")
        a("  fi")
    a("else")
    a("  echo 'volume: %s absent — skip'" % base)
    a("fi")
