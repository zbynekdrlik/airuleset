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
import re
import shlex
import stat
import subprocess
import sys
from pathlib import Path

LEGACY_TMP = "/tmp"
_RESOLVE = object()
_SAFE_PATH = re.compile(r"[A-Za-z0-9._/+-]+")   # nothing a shell would re-read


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
    path = mount.rstrip("/") + "/tmp-" + user
    return path if _SAFE_PATH.fullmatch(path) and os.path.isabs(path) else None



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
    if tmp_dir:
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
    Runs before the mode `case`, so every mode gets it, `plain` too (a disk
    placement, not a behaviour change). Each check sits in an `if` condition, so
    a missing `mountpoint` reads as "not mounted" and never trips `set -e`. A
    preset value naming another dir (the owner's choice) is kept; one naming
    THIS dir (inherited from a parent session) is re-checked and unset when the
    volume is gone, or the new session would abort."""
    if decl is _RESOLVE:
        decl = _box_decl()
    d = volume_tmpdir(decl, user or (account_name() if decl else None))
    if not d:
        return ""
    q, m = d, shlex.quote(decl["mount"])   # d is _SAFE_PATH: no quoting needed
    return (
        "# #1393: session scratch on the data volume, decided at EVERY launch: a\n"
        "# mounted volume, a real own writable dir and claude-$UID in it absent or\n"
        "# own+writable, else /tmp (Claude Code aborts when it cannot use its temp dir).\n"
        'if [ "${CLAUDE_CODE_TMPDIR:-%s}" = %s ] || [ "${CLAUDE_CODE_TMPDIR:-}" = %s/ ]; then\n'
        '  _cu=%s/claude-$UID\n'
        "  if mountpoint -q %s 2>/dev/null && [ -d %s ] && [ ! -L %s ] && [ -O %s ] && [ -w %s ] \\\n"
        '      && [ -x %s ] && { { [ ! -e "$_cu" ] && [ ! -L "$_cu" ]; } || { [ -d "$_cu" ] '
        '&& [ ! -L "$_cu" ] && [ -O "$_cu" ] && [ -w "$_cu" ] && [ -x "$_cu" ]; }; }; then\n'
        "    export CLAUDE_CODE_TMPDIR=%s\n"
        "  else\n"
        "    unset CLAUDE_CODE_TMPDIR\n"
        "  fi\n"
        "fi\n"
        '# a relocated ~/.claude/projects dangles while the volume is gone: say so\n'
        'if [ -L "$HOME/.claude/projects" ] && [ ! -e "$HOME/.claude/projects" ]; then\n'
        '  echo "airuleset: ~/.claude/projects points at a missing dir (is %s mounted?) '
        '- transcripts cannot be written" >&2 || true\n'
        "fi" % (q, q, q, q, m, q, q, q, q, q, q, decl["mount"]))


def _own_dir(path):
    """True = a real dir of this uid, None = absent, False = anything else
    (a symlink, a file, another owner, an unreadable path)."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return None
    except OSError:
        return False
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


def volume_install_step():
    """install's volume lines: the #1393 tmpdir step (may run `sudo -n install
    -d`), then the PURE #999 `cli_disk_guard_root.volume_install_status`."""
    from cli_disk_guard_root import volume_install_status as status
    tmp_line = ensure_volume_tmpdir()
    return status() if tmp_line is None else "%s\n  %s" % (tmp_line, status())


def render_runner_relocation(a, orig, target):
    """The runners of `/home/gh-runner`, one at a time, each stopped only for its own copy."""
    a("# relocate self-hosted runners — ONE AT A TIME (never all down)")
    a("mkdir -p '%s'" % target)
    # recovery trap: if a runner is stopped and the copy/start then
    # fails, restart that runner so it is never left down.
    a("_stopped_unit=''")
    a("trap 'if [ -n \"${_stopped_unit:-}\" ]; then echo \"volume: runner relocation FAILED mid-flight — restarting $_stopped_unit to protect running work\"; systemctl start \"$_stopped_unit\" 2>/dev/null || true; fi' EXIT")
    a("for _rd in '%s'/actions-runner*/; do" % orig)
    a("  [ -e \"$_rd\" ] || continue")
    a("  _rd=\"${_rd%/}\"")
    a("  _rbase=$(basename \"$_rd\")")
    a("  case \"$_rbase\" in *.relocated-*) continue;; esac")
    a("  _rtarget='%s'/\"$_rbase\"" % target)
    a("  if [ -L \"$_rd\" ] && [ -d \"$_rtarget\" ]; then")
    a("    echo \"volume: runner $_rbase already relocated — skip\"; continue")
    a("  fi")
    # #1393: a bind mount from the volume IS the relocated state; and stopping
    # a runner in the middle of a job cuts that check.
    a("  _mp=0; mountpoint -q \"$_rd\" || _mp=$?")
    a("  case \"$_mp\" in")
    a("    0) echo \"volume: runner $_rbase already relocated by a mount — skip\"; continue ;;")
    a("    1|32) ;;")
    a("    *) echo \"volume: runner $_rbase relocation SKIPPED — mountpoint did not answer (rc $_mp)\"; continue ;;")
    a("  esac")
    a("  _pg=0; pgrep -f \"^$_rd/bin[^/ ]*/Runner[.]Worker\" >/dev/null 2>&1 || _pg=$?")
    a("  if [ \"$_pg\" != 1 ]; then")
    a("    echo \"volume: runner $_rbase relocation SKIPPED — it works on a job (pgrep rc $_pg); run again later\"; continue")
    a("  fi")
    a("  _unit=''")
    a("  [ -f \"$_rd/.service\" ] && _unit=$(cat \"$_rd/.service\")")
    a("  if [ -n \"$_unit\" ]; then systemctl stop \"$_unit\" || true; _stopped_unit=\"$_unit\"; fi")
    a("  rsync -aHAX \"$_rd/\" \"$_rtarget/\"")
    a("  mv \"$_rd\" \"$_rd.relocated-$_vol_date\"")
    a("  ln -s \"$_rtarget\" \"$_rd\"")
    a("  if [ -n \"$_unit\" ]; then")
    a("    systemctl start \"$_unit\"")
    a("    if ! systemctl is-active --quiet \"$_unit\"; then")
    a("      echo \"volume: runner $_rbase FAILED is-active after start — aborting\"; exit 1")
    a("    fi")
    a("  fi")
    a("  _stopped_unit=''")   # this runner is safely back up
    a("  echo \"volume: runner $_rbase relocated -> $_rtarget\"")
    a("done")
    a("trap - EXIT")


def render_generic_relocation(a, orig, target, base, guard_user=None):
    """The generic `relocate` branch appended via `a`: rsync, mv aside, symlink.
    Unguarded (an absolute entry) it is the #999 shape unchanged. `guard_user`
    (a `~/` entry: the account's own data, e.g. `~/.claude/projects`) adds:
      * refusals before any copy: a path needing shell quotes, a symlinked
        target, a target another uid owns, and a non-empty target that is not
        this script's own partial copy (`<target>.airuleset-relocating` holds
        the original's path), because the copies run `rsync --delete`;
      * the live-use guard: `pgrep -u <user> -x claude` must exit 1 (no
        session) before the copy, after it, and after a `--delete` catch-up
        copy right before the move; rc 0 or any error = SKIPPED / ABORTED,
        original untouched, exit 0 (a transcript appended during the copy
        would be lost, one appended after the mv would land in the aside copy);
      * the marker turns into `moved:<orig>` before the mv, so a run that died
        between the mv and the link is ABORTED on every re-run (never mirrored
        over by a re-created dir, never read as `absent — skip`);
      * `ln -sT`, so a dir recreated between the mv and the link fails loudly;
      * a line naming the moved-aside original and its size: it is still on
        the source disk until the owner deletes it.
    Residual: the marker names the original, not the copy's content, so a
    target emptied and refilled by hand after an ABORTED run is mirrored over."""
    if guard_user and not (_SAFE_PATH.fullmatch(orig) and _SAFE_PATH.fullmatch(target)):
        a("echo 'volume: %s relocation REFUSED — path needs shell quoting'" % base)
        return
    a("# relocate %s" % base)
    a("if [ -L '%s' ] && [ -d '%s' ]; then" % (orig, target))
    a("  echo 'volume: %s already relocated — skip'" % base)
    if not guard_user:
        a("elif [ -e '%s' ]; then" % orig)
        a("  mkdir -p '%s'" % target)
        a("  rsync -aHAX '%s/' '%s/'" % (orig, target))
        a("  mv '%s' '%s.relocated-'\"$_vol_date\"" % (orig, orig))
        a("  ln -s '%s' '%s'" % (target, orig))
        a("  echo 'volume: %s relocated -> %s'" % (base, target))
        a("else")
        a("  echo 'volume: %s absent — skip'" % base)
        a("fi")
        return
    pg = "_pg=0; pgrep -u %s -x claude >/dev/null 2>&1 || _pg=$?" % shlex.quote(guard_user)
    copy = "rsync -aHAX --delete '%s/' '%s/'" % (orig, target)
    mark = target + ".airuleset-relocating"   # this script's own partial copy, by origin
    a("elif [ \"$(cat '%s' 2>/dev/null)\" = 'moved:%s' ]; then" % (mark, orig))
    a("  echo 'volume: %s relocation ABORTED — an earlier run stopped between the move and "
      "the link: original at %s.relocated-*, copy at %s; finish by hand, then rm %s'"
      % (base, orig, target, mark))
    a("elif [ ! -e '%s' ]; then" % orig)
    a("  echo 'volume: %s absent — skip'" % base)
    a("elif [ -L '%s' ] || [ -L '%s' ]; then" % (target, mark))
    a("  echo 'volume: %s relocation REFUSED — %s or its marker is a symlink'" % (base, target))
    a("elif [ -e '%s' ] && [ \"$(stat -c %%u '%s')\" != \"$(stat -c %%u '%s')\" ]; then"
      % (target, target, orig))
    a("  echo 'volume: %s relocation REFUSED — %s exists and belongs to another account'"
      % (base, target))
    a("elif [ -e '%s' ] && [ -n \"$(find '%s' -mindepth 1 -maxdepth 1 -print -quit 2>/dev/null "
      "|| echo unreadable)\" ] && [ \"$(cat '%s' 2>/dev/null)\" != '%s' ]; then"
      % (target, target, mark, orig))
    a("  echo 'volume: %s relocation REFUSED — %s holds data that is not a copy of %s'"
      % (base, target, orig))
    a("else")
    a("  " + pg)
    a('  if [ "$_pg" != 1 ]; then')
    a("    echo \"volume: %s relocation SKIPPED — a claude session of %s is running "
      "or undeterminable (pgrep rc $_pg); run again with every session exited\""
      % (base, guard_user))
    a("  else")
    a("    printf '%%s' '%s' > '%s'" % (orig, mark))
    a("    mkdir -p '%s'" % target)
    a("    " + copy)
    a("    " + pg)
    a('    if [ "$_pg" = 1 ]; then ' + copy + "; " + pg + "; fi")
    a("    chmod 0700 '%s'  # it loses the 0700 ~/.claude parent on the volume" % target)
    a('    if [ "$_pg" != 1 ]; then')
    a("      echo \"volume: %s relocation ABORTED — a claude session of %s started "
      "during the copy (pgrep rc $_pg); original kept\"" % (base, guard_user))
    a("    else")
    a("      printf 'moved:%%s' '%s' > '%s'" % (orig, mark))
    a("      mv '%s' '%s.relocated-'\"$_vol_date\"" % (orig, orig))
    a("      ln -sT '%s' '%s'" % (target, orig))
    a("      rm -f '%s'" % mark)
    a("      echo 'volume: %s relocated -> %s'" % (base, target))
    a("      echo \"volume: %s original kept at %s.relocated-$_vol_date ($(du -sh -- "
      "'%s.relocated-'\"$_vol_date\" 2>/dev/null | cut -f1)) — still on the source "
      "disk: delete it after checking the relocated copy\"" % (base, orig, orig))
    a("    fi")
    a("  fi")
    a("fi")


def summarize_apply(r, mount):
    """`provision_volume`'s result line from the finished `sudo -n bash -c`
    run: every script line is printed (it used to be swallowed), and an apply
    whose script skipped, aborted or refused a step is INCOMPLETE, never
    `applied`, so `volume --apply` exits non-zero (#1393)."""
    lines = (getattr(r, "stdout", "") or "").splitlines()
    for ln in lines:
        print("    " + ln)
    if getattr(r, "returncode", 1) != 0:
        return "volume: FAILED (rc=%s: %s)" % (
            getattr(r, "returncode", "?"), (getattr(r, "stderr", "") or "").strip()[:200])
    held = [ln for ln in lines if re.search(r"\brelocation (SKIPPED|ABORTED|REFUSED)\b", ln)]
    if held:
        return "volume: INCOMPLETE (%s): %d step(s) not done, see the lines above" % (
            mount, len(held))
    return "volume: applied (%s)" % mount
