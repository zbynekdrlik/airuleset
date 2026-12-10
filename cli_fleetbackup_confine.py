"""#1389 review round 2 — confine the account-side rsync sender with Landlock.

Phase 2 of fleetbackup's forced command runs rrsync AS the account, so the
account's own rights bound what it reads. rrsync only checks the argv; the
rsync protocol still carries the client's filter rules, and a per-directory
merge rule (``: ../.credentials.json``) makes the sender open a file outside the
tree and, on rsync 3.2.7, echo an unparsable line of it back ("Unknown filter
rule"). So the sender is confined in the kernel before it starts: Landlock
allows opening files only beneath the ONE tree it serves (opened ``O_NOFOLLOW``
here, so a tree swapped for a symlink afterwards reaches nothing) plus /usr and
a few world-readable /etc files the interpreter and rsync load, listing
directories, no write anywhere and (ABI 4+) no TCP. Unix sockets and signals
are not covered on kernel 6.8, and the last path components above the tree
(``.claude``) are checked by the wrapper, not here: a race there only reaches
what the account itself may read. The restriction survives ``exec`` and cannot
be lifted (``no_new_privs``).

Fails CLOSED: no Landlock (an old kernel, an LSM list without it) refuses the
pull. Stdlib only; installed verbatim by ``cli_resource_guards.guard_files()``
and run as ``python3 -I -S <file> <tree> -- <command…>``.
"""
import ctypes
import glob
import os
import struct
import sys

# include/uapi/linux/landlock.h; the syscall numbers are the same on every arch
_CREATE_RULESET, _ADD_RULE, _RESTRICT_SELF = 444, 445, 446
_RULE_PATH_BENEATH = 1
_PR_SET_NO_NEW_PRIVS = 38
_EXECUTE, _READ_FILE, _READ_DIR = 1 << 0, 1 << 2, 1 << 3
# every filesystem right the kernel's ABI knows is HANDLED (so denied unless a
# rule grants it): ABI 1 = bits 0-12, 2 adds REFER, 3 TRUNCATE, 5 IOCTL_DEV. An
# ABI newer than this table is treated as 5: a filesystem right added later
# stays unhandled (allowed) until the table learns it.
_ABI_FS_BITS = {1: 13, 2: 14, 3: 15, 4: 15}
# ABI 4+: TCP bind and connect are handled and never granted (the sender only
# talks over its stdin/stdout). Unix sockets and signals stay reachable on 6.8.
_NET_BIND_TCP, _NET_CONNECT_TCP = 1 << 0, 1 << 1
# What the sender may open besides its tree: the interpreter, rsync and their
# libraries (/lib is a link into /usr) and the few world-readable /etc files
# they load. Never /etc as a whole: a merge rule would read any /etc file the
# account's groups may read (e.g. /etc/ssl/private for ssl-cert). Directory
# LISTING is allowed everywhere the account may list: Ubuntu's rrsync 3.2.8
# opens "/" to probe /proc/self/fd and refuses to run without it, and a Landlock
# rule cannot grant "/" alone. Listing yields names, never contents.
SYSTEM_RULES = (("/usr", _EXECUTE | _READ_FILE | _READ_DIR), ("/", _READ_DIR),
                ("/etc/ld.so.cache", _READ_FILE), ("/etc/passwd", _READ_FILE),
                ("/etc/group", _READ_FILE), ("/etc/nsswitch.conf", _READ_FILE),
                ("/etc/localtime", _READ_FILE), ("/etc/python3*", _READ_FILE | _READ_DIR))


class Refused(Exception):
    def __init__(self, message, err=0):
        super().__init__(message)
        self.errno = err


def _libc():
    libc = ctypes.CDLL(None, use_errno=True)
    libc.syscall.restype = ctypes.c_long
    libc.prctl.restype = ctypes.c_int
    return libc


def _call(libc, *args):
    r = libc.syscall(*[ctypes.c_long(a) if isinstance(a, int) else a for a in args])
    if r < 0:
        err = ctypes.get_errno()
        raise Refused(os.strerror(err), err)
    return r


def handled_rights(abi):
    return (1 << _ABI_FS_BITS.get(abi, 16)) - 1


def ruleset_attr(abi, fs_rights=None):
    """The ``landlock_ruleset_attr`` bytes for ``abi`` (exactly its size, no
    trailing NUL): handled fs rights, plus TCP bind/connect from ABI 4 on."""
    fs = handled_rights(abi) if fs_rights is None else fs_rights
    if abi >= 4:
        return struct.pack("=QQ", fs, _NET_BIND_TCP | _NET_CONNECT_TCP)
    return struct.pack("=Q", fs)


def _create(libc, raw):
    buf = (ctypes.c_char * len(raw)).from_buffer_copy(raw)
    return _call(libc, _CREATE_RULESET, buf, ctypes.c_size_t(len(raw)), 0)


def abi_version(libc=None):
    libc = libc or _libc()
    try:
        return _call(libc, _CREATE_RULESET, None, 0, 1)   # LANDLOCK_CREATE_RULESET_VERSION
    except Refused as e:
        raise Refused("Landlock unavailable (%s)" % e, e.errno)


def confine(tree, system_rules=SYSTEM_RULES):
    """Restrict this process (and everything it execs) to opening files beneath
    ``tree`` and ``system_rules``; raises Refused when that is not possible."""
    libc = _libc()
    abi = abi_version(libc)
    handled = handled_rights(abi)
    rfd = _create(libc, ruleset_attr(abi))
    try:
        rules = [(tree, _READ_FILE | _READ_DIR)]
        for pattern, rights in system_rules:
            rules += [(path, rights) for path in sorted(glob.glob(pattern))]
        for path, rights in rules:
            flags = os.O_PATH | os.O_CLOEXEC
            if path == tree:
                flags |= os.O_NOFOLLOW | os.O_DIRECTORY   # the tree never through a symlink
            try:
                fd = os.open(path, flags)
            except OSError as e:
                if path == tree:
                    raise Refused("cannot open %r: %s" % (path, e.strerror), e.errno)
                continue                                  # gone since the glob: nothing to grant
            try:
                if not os.path.isdir("/proc/self/fd/%d" % fd):
                    rights &= _READ_FILE | _EXECUTE       # file rules carry file rights only
                rule = struct.pack("=Qi", rights & handled, fd)
                buf = (ctypes.c_char * len(rule)).from_buffer_copy(rule)
                _call(libc, _ADD_RULE, rfd, _RULE_PATH_BENEATH, buf, 0)
            finally:
                os.close(fd)
        zero = ctypes.c_ulong(0)
        if libc.prctl(ctypes.c_int(_PR_SET_NO_NEW_PRIVS), ctypes.c_ulong(1), zero, zero, zero) != 0:
            raise Refused("prctl(PR_SET_NO_NEW_PRIVS): %s" % os.strerror(ctypes.get_errno()))
        _call(libc, _RESTRICT_SELF, rfd, 0)
    finally:
        os.close(rfd)


def main(argv):
    if len(argv) < 4 or argv[2] != "--":
        sys.stderr.write("usage: %s <tree> -- <command...>\n" % argv[0])
        return 64
    try:
        confine(argv[1])
    except Refused as e:
        sys.stderr.write("fleetbackup: refused (cannot confine the sender: %s)\n" % e)
        return 1
    os.execv(argv[3], argv[3:])
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
