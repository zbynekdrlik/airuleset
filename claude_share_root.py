#!/usr/bin/python3 -I
"""One download of Claude Code per box, shared by its accounts (#1534). Runs as root, from a timer.

Every account has its own native install and updates itself, so 24 accounts of one box downloaded
the same 131 MB at once and filled the internet line. Claude's updater downloads nothing when
`~/.local/share/claude/versions/<new>` is already there, so this program fetches a version once,
at a limited speed, and links it into the accounts. Copies they already hold become links too.

Root works here inside folders that other people own, therefore:
* a folder is opened step by step, never through a symlink, and only when it belongs to the account;
* only names like `1.2.3` are read or written, and a file whose size differs (half written) stays;
* a file enters the store only with the size and the SHA-256 of the release's manifest;
* what accounts put into their folders costs a pass a few requests at most, and the new version
  comes first, so no account can hold up the others.

`cli_claude_share.py` installs it. Standard library only, plus `curl` and `zstd`.
"""
import collections
import datetime
import fcntl
import hashlib
import json
import os
import platform
import pwd
import re
import shutil
import stat
import subprocess
import sys
import time

BASE_URL = "https://downloads.claude.ai/claude-code-releases"
STORE = "/home/.airuleset/claude-versions"      # under /home: a hard link cannot leave its file system
STATUS = "/run/airuleset/claude-share.json"
VERSIONS = (".local", "share", "claude", "versions")
USED = (".claude/history.jsonl", ".claude/sessions")      # change with every prompt, with every start
RATE_BYTES = 5_000_000        # 40 Mbit/s of the church's 100, which also carry the live stream
ACTIVE_S = 2 * 86400          # only a running Claude cleans up old versions, so an idle account gets no new one
MAX_VERSIONS = 6              # nor one that does not clean up (`claude -p` never does)
MAX_OLD = 4                   # old versions taken into the store per pass
OLD_AGAIN_S = 86400           # an old version that no account really has is tried again after a day,
NEW_AGAIN_S = 1800            # a download that failed or was wrong after half an hour
EMPTY_S = 600                 # Claude's updater creates an empty file first; older than this, it was cut off
MIN_FREE = 2 * 1024 ** 3
TRIED_ACCOUNTS = 3
_VERSION_RE = re.compile(r"\d{1,4}\.\d{1,4}\.\d{1,6}")
_DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


class Problem(Exception):
    """Said in the journal and in the status file; the accounts go on updating themselves.
    ``passing``: the network or the disk, not the version: tried again at the next pass."""

    def __init__(self, text, passing=False):
        super().__init__(text)
        self.passing = passing


def _number(version):
    return tuple(int(n) for n in version.split("."))


def _curl(url, *options):
    r = subprocess.run(["curl", "-fsS", *options, url], capture_output=True)
    if r.returncode:
        raise Problem("curl %s: %s" % (url, r.stderr.decode("utf-8", "replace").strip()[:200] or r.returncode),
                      passing=r.returncode != 22)          # 22: the server answered with an error
    return r.stdout


class Box:

    def __init__(self, base_url=BASE_URL, store=STORE, status=STATUS, platform=None, min_free=MIN_FREE):
        self.base_url, self.store, self.status, self.min_free = base_url, store, status, min_free
        self.platform = platform or _platform()
        self.say = print

    # -- the release ---------------------------------------------------------------------------
    def latest(self):
        version = _curl(self.base_url + "/latest", "--max-time", "20", "--max-filesize", "1000").decode("ascii", "replace").strip()
        if not _VERSION_RE.fullmatch(version):
            raise Problem("the server names no version: %r" % version[:60])
        return version

    def manifest(self, version):
        """(size, SHA-256, time of the build or None)"""
        try:
            raw = _curl("%s/%s/manifest.json" % (self.base_url, version), "--max-time", "20", "--max-filesize", "1000000")
            whole = json.loads(raw)
            entry = whole["platforms"][self.platform]
            built = whole.get("buildDate")
            built = built and datetime.datetime.fromisoformat(built.replace("Z", "+00:00")).timestamp()
            return int(entry["size"]), str(entry["checksum"]), built
        except (ValueError, KeyError, TypeError) as ex:
            raise Problem("the manifest of %s is not usable: %r" % (version, ex)) from ex

    # -- the store -----------------------------------------------------------------------------
    def stored(self):
        return sorted((n for n in os.listdir(self.store) if _VERSION_RE.fullmatch(n)), key=_number)

    def _tidy(self):
        """After a pass that was cut off, and after a `chown -R` or `chmod -R` over a home: an account's links
        are the store's own files, so one that an account could change is given out no more."""
        for name in os.listdir(self.store):
            if name in ("part", "part.zst"):
                os.unlink(os.path.join(self.store, name))
        for version in self.stored():
            st = os.lstat(os.path.join(self.store, version))
            if not stat.S_ISREG(st.st_mode) or st.st_uid != os.geteuid() or stat.S_IMODE(st.st_mode) != 0o755:
                self._withdraw(version, "its owner or mode was changed")

    def _withdraw(self, version, why):
        """Out of the store, and `Folder.link` replaces this very file in every account that has it."""
        path = os.path.join(self.store, version)
        self.bad[version] = os.lstat(path).st_ino
        os.unlink(path)
        self.say("⚠ %s is replaced everywhere: %s" % (version, why))
        self._write_status(None)

    def _keep(self, version, chunks, size, checksum, built):
        """Write ``chunks`` into the store; True when they are the file of the manifest. It gets the time of
        its build, because Claude's clean-up goes by the age of the files."""
        part = os.path.join(self.store, "part")
        digest, written = hashlib.sha256(), 0
        try:
            with open(part, "wb") as out:
                for chunk in chunks:
                    written += len(chunk)
                    if written > size:
                        return False
                    digest.update(chunk)
                    out.write(chunk)
                out.flush()
                os.fsync(out.fileno())
            if written != size or digest.hexdigest() != checksum:
                return False
            os.chmod(part, 0o755)
            if built:
                os.utime(part, (built, built))
            os.rename(part, os.path.join(self.store, version))
            self.sums[version] = checksum
            return True
        finally:
            if os.path.lexists(part):
                os.unlink(part)

    def add(self, version, folders, download):
        """Into the store: from an account that has it, else (``download``) from the server."""
        size, checksum, built = self.manifest(version)
        if shutil.disk_usage(self.store).free < self.min_free + size:
            raise Problem("not enough free disk for %s" % version, passing=True)
        tried = 0
        for folder in folders:
            fd = folder.open(version, size)
            if fd is None:
                continue
            with os.fdopen(fd, "rb") as f:
                if self._keep(version, iter(lambda: f.read(1 << 20), b""), size, checksum, built):
                    self.say("took %s over from an account" % version)
                    return
            tried += 1
            if tried == TRIED_ACCOUNTS:
                break
        if not download:
            raise Problem("no account has the real %s" % version)
        if not shutil.which("zstd"):
            raise Problem("zstd is not installed")
        packed = os.path.join(self.store, "part.zst")
        try:
            _curl("%s/%s/%s/claude.zst" % (self.base_url, version, self.platform), "--limit-rate", str(RATE_BYTES),
                  "--max-time", "900", "--max-filesize", str(size), "-o", packed)
            with subprocess.Popen(["zstd", "-q", "-d", "-c", packed], stdout=subprocess.PIPE) as z:
                good = self._keep(version, iter(lambda: z.stdout.read(1 << 20), b""), size, checksum, built)
                z.stdout.close()
            if not good:
                raise Problem("the downloaded %s does not have the size and SHA-256 of its manifest" % version)
            self.say("downloaded %s (%d MB)" % (version, os.path.getsize(packed) // 10 ** 6))
        except Problem as ex:
            raise Problem(str(ex)) from ex                 # also after a broken line: not 131 MB every 5 minutes
        finally:
            if os.path.lexists(packed):
                os.unlink(packed)

    # -- one pass ------------------------------------------------------------------------------
    def run(self, accounts):
        for folder in (self.store, os.path.dirname(self.status)):
            os.makedirs(folder, 0o755, exist_ok=True)
        os.chmod(self.store, 0o755)
        # not the store itself: whoever can read a folder can lock it
        lock = os.open(self.status + ".lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        folders = []
        try:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                self.say("another pass is running")
                return 0
            self.errors = []
            self.later, self.bad, self.sums = self._known()
            self._tidy()
            folders += [f for f in (Folder.of(uid, home) for uid, home in accounts) if f]
            return self._pass(folders)
        finally:
            for fd in [f.fd for f in folders] + [lock]:
                os.close(fd)

    def _pass(self, folders):
        latest = None
        if any(f.active for f in folders):
            try:
                latest = self.latest()
                if latest in self.stored():
                    checksum = self.manifest(latest)[1]
                    if self.sums.setdefault(latest, checksum) != checksum:
                        self._withdraw(latest, "the server has another file under this number now")
                if latest not in self.stored():
                    self._try(latest, folders, NEW_AGAIN_S, download=True)
            except Problem as ex:
                self.errors.append(str(ex))
        held = collections.Counter(v for f in folders for v in f.versions())
        old = [v for v, n in held.items() if (n > 1 or v in self.bad) and v != latest and v not in self.later
               and v not in self.stored()]
        for version in sorted(old, key=lambda v: (v not in self.bad, -held[v], [-n for n in _number(v)]))[:MAX_OLD]:
            try:
                self._try(version, folders, OLD_AGAIN_S, download=version in self.bad)
            except Problem as ex:
                self.say("⚠ %s" % ex)
                if ex.passing:
                    break
        self._share(folders, latest)
        self._write_status(latest)
        return 1 if self.errors else 0

    def _try(self, version, folders, again_s, download):
        if version in self.later:
            raise Problem("%s failed before, tried again after a pause" % version)
        try:
            self.add(version, folders, download)
        except Problem as ex:
            if not ex.passing:
                self.later[version] = time.time() + again_s
                self._write_status(None)                   # kept also when this pass is cut off
            raise

    def _share(self, folders, latest):
        """Link what is stored; an old version that no account has any more leaves the store."""
        done, freed = collections.Counter(), 0
        store_fd = os.open(self.store, _DIR)
        try:
            for version in self.stored():
                size, bad = os.stat(version, dir_fd=store_fd).st_size, self.bad.pop(version, None)
                results = collections.Counter(
                    f.link(store_fd, version, version == latest and f.active, bad) for f in folders)
                done += results
                freed += size * results["joined"]
                if latest and version != latest and os.stat(version, dir_fd=store_fd).st_nlink == 1:
                    os.unlink(version, dir_fd=store_fd)
                    self.later[version] = time.time() + OLD_AGAIN_S      # also when no account could be linked
                    self.say("%s removed, no account has it from here any more" % version)
        finally:
            os.close(store_fd)
        if done["new"]:
            self.say("%s linked into %d accounts" % (latest, done["new"]))
        if done["joined"]:
            self.say("%d copies became links (%.1f GB)" % (done["joined"], freed / 1e9))

    # -- status --------------------------------------------------------------------------------
    def _known(self):
        """From the last pass: {version: not before}, {version: inode to replace}, {version: SHA-256}."""
        try:
            with open(self.status, encoding="utf-8") as f:
                d = json.load(f)
            return {v: t for v, t in d["later"].items() if time.time() < t}, dict(d["bad"]), dict(d["sums"])
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return {}, {}, {}

    def _write_status(self, latest):
        stored = self.stored()
        with open(self.status + ".new", "w", encoding="utf-8") as f:
            json.dump({"at": int(time.time()), "latest": latest, "stored": stored,
                       "error": "; ".join(self.errors) or None, "later": self.later, "bad": self.bad,
                       "sums": {v: s for v, s in self.sums.items() if v in stored}}, f)
        os.chmod(self.status + ".new", 0o644)
        os.replace(self.status + ".new", self.status)


class Folder:
    """The versions folder of one account, held open: later renames of its parents change nothing."""

    def __init__(self, fd, active):
        self.fd, self.active = fd, active

    @classmethod
    def of(cls, uid, home):
        """None without such a folder, or when a step on the way is a link or belongs to somebody else."""
        try:
            fd = os.open(home, _DIR)
        except OSError:
            return None
        try:
            used = max(_mtime(name, fd) for name in USED)
            for step in ("",) + VERSIONS:
                if step:
                    inner = os.open(step, _DIR, dir_fd=fd)
                    os.close(fd)
                    fd = inner
                if os.fstat(fd).st_uid != uid:
                    os.close(fd)
                    return None
        except OSError:
            os.close(fd)
            return None
        return cls(fd, time.time() - used < ACTIVE_S)

    def _regular(self, name):
        try:
            return stat.S_ISREG(os.stat(name, dir_fd=self.fd, follow_symlinks=False).st_mode)
        except OSError:
            return False

    def tidy(self):
        """A name of ours that a pass left when it was cut off."""
        for name in os.listdir(self.fd):
            if name.startswith(".airuleset-") and self._regular(name):
                os.unlink(name, dir_fd=self.fd)

    def versions(self):
        return [n for n in os.listdir(self.fd) if _VERSION_RE.fullmatch(n) and self._regular(n)]

    def open(self, version, size):
        """A descriptor of the account's own regular file of that size, else None."""
        try:
            fd = os.open(version, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=self.fd)
        except OSError:
            return None
        st = os.fstat(fd)
        if stat.S_ISREG(st.st_mode) and st.st_size == size:
            return fd
        os.close(fd)
        return None

    def link(self, store_fd, version, new, bad=None):
        """``joined``: an equal copy, or the file ``bad`` (its inode), became a link; ``new``: a version it did
        not have; else ``None``."""
        ours = os.stat(version, dir_fd=store_fd)
        try:
            theirs = os.stat(version, dir_fd=self.fd, follow_symlinks=False)
        except FileNotFoundError:
            theirs = None
        cut_off = theirs and stat.S_ISREG(theirs.st_mode) and not theirs.st_size and time.time() - theirs.st_mtime > EMPTY_S
        if theirs is None or cut_off:
            if not new or len(self.versions()) >= MAX_VERSIONS:
                return None
        elif (not stat.S_ISREG(theirs.st_mode) or theirs.st_size != ours.st_size and theirs.st_ino != bad
              or (theirs.st_dev, theirs.st_ino) == (ours.st_dev, ours.st_ino)):
            return None
        name = ".airuleset-" + version if theirs else version
        try:
            self.tidy()
            os.link(version, name, src_dir_fd=store_fd, dst_dir_fd=self.fd)
            if theirs:
                os.rename(name, version, src_dir_fd=self.fd, dst_dir_fd=self.fd)
        except OSError as ex:                         # its own updater was faster, or another file system
            print("not linked: %s: %s" % (version, ex))
            return None
        return "joined" if theirs and not cut_off else "new"


def _mtime(name, dir_fd):
    try:
        return os.stat(name, dir_fd=dir_fd).st_mtime
    except OSError:
        return 0


def _platform():
    return "linux-" + {"x86_64": "x64", "aarch64": "arm64"}[platform.machine()]


def accounts(paused=(), root="/home/"):
    """People and projects, not services: a real home under /home. ``paused``: accounts the owner put on hold."""
    return [(p.pw_uid, p.pw_dir) for p in pwd.getpwall()
            if p.pw_uid >= 1000 and p.pw_dir.startswith(root) and p.pw_name not in paused]


if __name__ == "__main__":
    sys.exit(Box().run(accounts(paused=sys.argv[1:])))
