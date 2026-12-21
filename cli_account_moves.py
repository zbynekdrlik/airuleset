"""#1493 — known Claude logins never stop a session at the account-switch dialog.

A claudy switch changes the login under a RUNNING Claude Code session. Its
next send then stops at "This session belongs to another account" (Exit /
Change login / Copy and continue / Continue, and don't ask again) unless
`~/.claude.json` holds `approvedAccountMoves["login:<acct>:<org>>login:<acct>:<org>"]
= true` for that move (the key the "don't ask again" choice writes; no setting
or environment variable turns the check off). A resume of another login's
conversation does not ask (probed on 2.1.353).

Every install adds the missing moves among the logins this account already
knows: each (account, organization) in `knownAccounts` plus the current
`oauthAccount`. It never changes a key that is there (an owner's choice wins,
#1492) and writes only when something was missing. A login the account has
never seen is claudy's to approve at switch time (it alone knows the pair).

The write takes Claude Code's own config lock: Claude Code saves the file
under proper-lockfile's `<file>.lock` DIRECTORY (mkdir takes it, rmdir frees
it, a live holder refreshes its mtime every few seconds; seen live next to
~/.claude.json). A held lock is waited on, never taken; one older than
LOCK_DEAD_S belongs to a dead process and is cleared. A writer that ignores
the lock and changes the file between our read and our swap makes us redo
the round, so its change is kept.
"""
import contextlib
import json
import os
import sys
import tempfile
import time
from pathlib import Path

KEY = "approvedAccountMoves"
LOCK_WAIT_S = 5.0
LOCK_DEAD_S = 60.0
ROUNDS = 3


def _login(acct, org):
    """`login:<acct>:<org>`, or None for an id that could break the key."""
    if not (isinstance(acct, str) and isinstance(org, str) and acct and org):
        return None
    if any(c in s for s in (acct, org) for c in ":> \t\n"):
        return None
    return "login:%s:%s" % (acct, org)


def known_logins(cfg):
    """Every login this account knows, in a stable order."""
    out = []
    known = cfg.get("knownAccounts")
    if isinstance(known, dict):
        for acct, info in known.items():
            orgs = info.get("organizations") if isinstance(info, dict) else None
            if isinstance(orgs, dict):
                out.extend(_login(acct, org) for org in orgs)
    oa = cfg.get("oauthAccount")
    if isinstance(oa, dict):
        out.append(_login(oa.get("accountUuid"), oa.get("organizationUuid")))
    seen = []
    for lg in out:
        if lg and lg not in seen:
            seen.append(lg)
    return seen


def missing_moves(cfg):
    """{move: True} for each ordered pair of known logins with no key yet."""
    if not isinstance(cfg, dict):
        return {}
    have = cfg.get(KEY, {})
    if not isinstance(have, dict):
        return {}
    logins = known_logins(cfg)
    return {"%s>%s" % (a, b): True for a in logins for b in logins
            if a != b and "%s>%s" % (a, b) not in have}


@contextlib.contextmanager
def _config_lock(path, wait):
    """Hold Claude Code's `<path>.lock` directory; TimeoutError when it stays held."""
    lock = str(path) + ".lock"
    end = time.monotonic() + wait
    while True:
        try:
            os.mkdir(lock)
            break
        except FileExistsError:
            try:
                dead = time.time() - os.stat(lock).st_mtime > LOCK_DEAD_S
            except FileNotFoundError:
                continue
            if dead:
                try:
                    os.rmdir(lock)
                    continue
                except FileNotFoundError:
                    continue
                except OSError:
                    pass
            if time.monotonic() >= end:
                raise TimeoutError("%s stays held" % lock) from None
            time.sleep(0.05)
    try:
        yield
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.rmdir(lock)


def _atomic_write_text(path, data, before):
    """Swap `data` (bytes) in for `path` if the file is still the one stat'ed as
    `before`; False (nothing written) when it changed meanwhile. The new file
    gets the old mode, and the old owner when run as root."""
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, before.st_mode & 0o7777)
        if os.geteuid() == 0:
            os.chown(tmp, before.st_uid, before.st_gid)
        now = os.stat(path)
        if (now.st_ino, now.st_mtime_ns, now.st_size) != (before.st_ino, before.st_mtime_ns, before.st_size):
            os.unlink(tmp)
            return False
        os.replace(tmp, path)
        return True
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)
        raise


def _encode(data):
    """Literal UTF-8 like Claude Code writes (#1048); `\\u` escapes when the file
    holds a lone surrogate (a cut emoji), which UTF-8 cannot encode."""
    try:
        return (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    except UnicodeEncodeError:
        return (json.dumps(data, indent=2) + "\n").encode("ascii")


def reconcile_account_moves(path=None, wait=LOCK_WAIT_S):
    """Add the missing moves to `path` (default `~/.claude.json`; a symlink is
    written through to its target).

    Returns the number added (0 = nothing to do, no write), or None when the
    file is unreadable / not a JSON object (left untouched). TimeoutError when
    Claude Code's lock stays held; OSError on the write. The caller reports."""
    path = Path(os.path.realpath(path if path else Path.home() / ".claude.json"))
    if not path.exists():
        return 0
    with _config_lock(path, wait):
        for _ in range(ROUNDS):
            try:
                before = path.stat()
                data = json.loads(path.read_bytes().decode("utf-8"))
            except FileNotFoundError:
                return 0
            except (OSError, ValueError):
                return None
            if not isinstance(data, dict):
                return None
            add = missing_moves(data)
            if not add:
                return 0
            data.setdefault(KEY, {}).update(add)
            if _atomic_write_text(path, _encode(data), before):
                return len(add)
    raise RuntimeError("the file kept changing for %d rounds" % ROUNDS)


def install_step(path=None):
    """Install step 6b-4: never raises; False (the install fails loudly) when
    the moves could not be written.

    Under pytest the default path (the real ~/.claude.json) is skipped: install
    tests run cmd_install with only CLAUDE_DIR patched (#1196 pattern)."""
    if path is None and os.environ.get("PYTEST_CURRENT_TEST"):
        return True
    try:
        n = reconcile_account_moves(path)
    except Exception as e:  # noqa: BLE001 — a backstop must never break the install
        # ASCII only (push installs over ssh, often without LANG), and never
        # repr(e): a UnicodeEncodeError carries the whole serialized config.
        print("    WARN: account-move approvals not written (%s: %s)"
              % (type(e).__name__, ascii(str(e))[:120]), file=sys.stderr)
        return False
    if n is None:
        print("    WARN: account-move approvals skipped: ~/.claude.json unreadable",
              file=sys.stderr)
        return False
    if n:
        print("    account-move approvals: %d added (#1493)" % n)
    return True
