"""#1389 review round 2 — confine the account-side rsync sender with Landlock.

Phase 2 of fleetbackup's forced command runs rrsync AS the account, so the
account's own rights bound what it reads. rrsync only checks the argv; the
rsync protocol still carries the client's filter rules, and a per-directory
merge rule (``: ../.credentials.json``) makes the sender open a file outside the
tree and, on rsync 3.2.7, echo an unparsable line of it back ("Unknown filter
rule"). So the sender is confined in the kernel before it starts: Landlock
allows opening files only beneath the ONE tree it serves (opened ``O_NOFOLLOW``
here, so a tree swapped for a symlink afterwards reaches nothing) plus the
system dirs the interpreter and rsync load from, listing directories, and no
write anywhere. The
restriction survives ``exec`` and cannot be lifted (``no_new_privs``).

Fails CLOSED: no Landlock (an old kernel, an LSM list without it) refuses the
pull. Stdlib only; installed verbatim by ``cli_resource_guards.guard_files()``
and run as ``python3 -I -S <file> <tree> -- <command…>``.
"""
import ctypes
import os
import struct
import sys

# include/uapi/linux/landlock.h; the syscall numbers are the same on every arch
_CREATE_RULESET, _ADD_RULE, _RESTRICT_SELF = 444, 445, 446
_RULE_PATH_BENEATH = 1
_PR_SET_NO_NEW_PRIVS = 38
_EXECUTE, _READ_FILE, _READ_DIR = 1 << 0, 1 << 2, 1 << 3
# every filesystem right the kernel's ABI knows is HANDLED (so denied unless a
# rule grants it): ABI 1 = bits 0-12, 2 adds REFER, 3 TRUNCATE, 5 IOCTL_DEV
_ABI_FS_BITS = {1: 13, 2: 14, 3: 15, 4: 15}
# read-only system dirs: the interpreter, rsync and their libraries (/lib is a
# link into /usr), and /etc (ld.so.cache, nsswitch, passwd for -o/-g names).
# Directory LISTING is allowed everywhere the account may list: Ubuntu's rrsync
# 3.2.8 opens "/" to probe /proc/self/fd and refuses to run without it, and a
# Landlock rule cannot grant "/" alone. Listing yields names only: no file
# outside the tree and these dirs can be opened.
SYSTEM_DIRS = (("/usr", _EXECUTE | _READ_FILE | _READ_DIR), ("/etc", _READ_FILE | _READ_DIR),
               ("/", _READ_DIR))


class Refused(Exception):
    pass


def _libc():
    libc = ctypes.CDLL(None, use_errno=True)
    libc.syscall.restype = ctypes.c_long
    return libc


def _call(libc, *args):
    r = libc.syscall(*[ctypes.c_long(a) if isinstance(a, int) else a for a in args])
    if r < 0:
        raise Refused(os.strerror(ctypes.get_errno()))
    return r


def handled_rights(abi):
    return (1 << _ABI_FS_BITS.get(abi, 16)) - 1


def confine(tree, system_dirs=SYSTEM_DIRS):
    """Restrict this process (and everything it execs) to reading beneath
    ``tree`` and ``system_dirs``; raises Refused when that is not possible."""
    libc = _libc()
    try:
        abi = _call(libc, _CREATE_RULESET, None, 0, 1)   # LANDLOCK_CREATE_RULESET_VERSION
    except Refused as e:
        raise Refused("Landlock unavailable (%s)" % e)
    handled = handled_rights(abi)
    attr = ctypes.create_string_buffer(struct.pack("=Q", handled))
    rfd = _call(libc, _CREATE_RULESET, attr, ctypes.c_size_t(len(attr.raw)), 0)
    try:
        rules = [(tree, _READ_FILE | _READ_DIR)] + list(system_dirs)
        for path, rights in rules:
            flags = os.O_PATH | os.O_CLOEXEC | os.O_DIRECTORY
            if path == tree:
                flags |= os.O_NOFOLLOW                # the tree itself never through a symlink
            try:
                fd = os.open(path, flags)
            except OSError as e:
                if path == tree:
                    raise Refused("cannot open %r: %s" % (path, e.strerror))
                continue                              # a system dir this box does not have
            try:
                rule = ctypes.create_string_buffer(struct.pack("=Qi", rights & handled, fd))
                _call(libc, _ADD_RULE, rfd, _RULE_PATH_BENEATH, rule, 0)
            finally:
                os.close(fd)
        if libc.prctl(_PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0:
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
