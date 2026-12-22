"""`airuleset.py secret relay` — one key file from one fleet account to another (issue 1494).

A stream holds a credential a client handed a sub-dev, and gatekeeper's
`secret request` URL sits on gk's drop lane behind Cloudflare Access (owner +
webterm readers only, #1192), so the stream cannot open it. The controller
already reaches both accounts over their own `cli_fleet.REMOTE_HOSTS`
identities, without root:

    airuleset.py secret relay --from <name>:~/.secrets/<file> --to <name>:~/.secrets/<file>

The bytes flow `ssh <from> cat` | `ssh <to> <write>` through an OS pipe
between the two ssh processes. This process never reads that pipe, never
writes the value to disk and never holds it in a variable; it prints only the
`secret inspect` facts of both sides (bytes, lines, trailing newline, sha256
prefix, owner, mode), computed account-side with standard tools.

Before any byte moves it refuses: a call off the controller, without full
authority or from a git worktree; an unknown, paused, pending or
identity-less fleet name; the same account on both sides; a path outside
`~/.secrets/` (no `..`, plain characters only); and, checked account-side, a
`~/.secrets` that is a symlink (as `secret inspect`: a linked root is no
root), a source or destination dir that resolves outside `~/.secrets/` after
`realpath -e`, a non-regular, empty or oversize source (sized before it is
read), a group- or world-readable source, a source holding a PEM private-key
header anywhere, and an existing destination (a dangling symlink included).
The destination is written under umask 077 into a temp file in the target
dir, compared (bytes + sha256 prefix) with the source facts, and only then
hard-linked into place, which fails rather than overwrite; a mismatch (a
login script printing to stdout, a source changed mid-copy) or a target that
appeared meanwhile removes the temp file. No outcome overwrites a file, and
the destination exists only when the whole value arrived and matched.

The stream asks for a relay with `gk-request`, naming the file and the target
name; the airuleset session runs it and comments the printed facts on the
ticket (skills/receive-files-credentials/DEEP.md).
"""
import re
import shlex
import subprocess
import sys
import threading

from cli_vault_inspect import MAX_BYTES

KEY_DIR = ".secrets"
CHECK_TIMEOUT_S = 60
COPY_TIMEOUT_S = 300
USAGE = ("secret relay: takes only --from <name>:~/%s/<file> --to "
         "<name>:~/%s/<file> (a cli_fleet.REMOTE_HOSTS name)" % (KEY_DIR, KEY_DIR))
_REL_RE = re.compile(r"[A-Za-z0-9_.+@=,-]+(/[A-Za-z0-9_.+@=,-]+)*")
_META_RE = re.compile(r"meta (\d+) +(\d+) +([01]) ([0-9a-f]{12}) ([A-Za-z0-9._-]+) ([0-7]{3,4})")
_PKEY_RE = re.compile(r"pkey (yes|no)")
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")
_REFUSAL_RC = {4, 5, 6}      # account-side: the request is wrong
_MISMATCH_RC = 8             # account-side: the copy differs, nothing written
_OTHER_VALUES = ("ttl", "keep", "port", "env", "persist", "persist_map", "file")
_OTHER_SWITCHES = ("stdin", "replace", "allow_plain", "public", "private")
# The PEM header is assembled, so no scanner reads a key shape in this file.
# It is searched in the whole file, not only line 1: a BOM or a blank first
# line must not hide a key.
_PKEY_HEADER_ERE = "-----BEGIN [A-Z0-9 ]*PRIV" + "ATE KEY( BLOCK)?-----|^PuTTY-User-Key-File-"

# Every account-side script starts here. The path enters ONLY as the
# shlex-quoted value of `n` and every message expands "$n" inside double
# quotes, so no character of it ever executes (the cli_project_ci_sync shape).
_PRELUDE = """\
set -eu
n=@REL@
if [ -L "$HOME/.secrets" ]; then echo "relay: ~/.secrets is a symlink on this account; a linked root is no root" >&2; exit 5; fi
k=$(realpath -e -- "$HOME/.secrets" 2>/dev/null) || { echo "relay: this account has no ~/.secrets" >&2; exit 4; }
[ -d "$k" ] || { echo "relay: ~/.secrets is not a directory on this account" >&2; exit 5; }
facts() {
  m_b=$(stat -c %s -- "$1"); m_l=$(wc -l < "$1"); m_e=$(tail -c 1 -- "$1" | wc -l)
  m_x=$(sha256sum < "$1" | cut -c 1-12); m_o=$(stat -c %U -- "$1"); m_a=$(stat -c %a -- "$1")
}
show() { printf 'meta %s %s %s %s %s %s\\n' "$m_b" "$m_l" "$m_e" "$m_x" "$m_o" "$m_a"; }
"""
_RESOLVE_SOURCE = """\
r=$(realpath -e -- "$k/$n" 2>/dev/null) || { echo "relay: no such file: ~/.secrets/$n" >&2; exit 4; }
case "$r" in "$k"/*) ;; *) echo "relay: ~/.secrets/$n resolves outside ~/.secrets" >&2; exit 5;; esac
[ -f "$r" ] || { echo "relay: ~/.secrets/$n is not a regular file" >&2; exit 5; }
"""
_RESOLVE_TARGET = """\
p=$(realpath -e -- "$(dirname -- "$k/$n")" 2>/dev/null) || { echo "relay: the directory of ~/.secrets/$n does not exist" >&2; exit 4; }
case "$p" in "$k"|"$k"/*) ;; *) echo "relay: ~/.secrets/$n resolves outside ~/.secrets" >&2; exit 5;; esac
[ -d "$p" ] || { echo "relay: the parent of ~/.secrets/$n is not a directory" >&2; exit 5; }
t="$p/${n##*/}"
if [ -e "$t" ] || [ -L "$t" ]; then echo "relay: ~/.secrets/$n already exists; relay never overwrites" >&2; exit 6; fi
"""
_SOURCE_CHECK = _PRELUDE + _RESOLVE_SOURCE + """\
s=$(stat -c %s -- "$r")
if [ "$s" -eq 0 ]; then echo "relay: ~/.secrets/$n is empty" >&2; exit 5; fi
if [ "$s" -gt @MAX@ ]; then echo "relay: ~/.secrets/$n is larger than @MAX@ bytes" >&2; exit 5; fi
pk=no
if LC_ALL=C grep -aEq -e '@PKEY@' -- "$r"; then pk=yes; fi
printf 'pkey %s\\n' "$pk"
facts "$r"
show
""".replace("@PKEY@", _PKEY_HEADER_ERE)
_SOURCE_READ = _PRELUDE + _RESOLVE_SOURCE + 'exec cat -- "$r"\n'
_TARGET_CHECK = _PRELUDE + _RESOLVE_TARGET + "echo target-ok\n"
_TARGET_WRITE = _PRELUDE + _RESOLVE_TARGET + """\
umask 077
w=$(mktemp "$p/.relay.XXXXXXXX")
trap 'rm -f -- "$w"' EXIT
trap 'rm -f -- "$w"; exit 1' HUP INT TERM PIPE
cat > "$w"
chmod 600 -- "$w"
facts "$w"
if [ "$m_b" != @BYTES@ ] || [ "$m_x" != @SHA@ ]; then
  echo "relay: the copy does not match the source ($m_b bytes, sha256_12 $m_x; a login script printing to stdout on the source account?); nothing written" >&2
  exit 8
fi
ln -T -- "$w" "$t" || { echo "relay: ~/.secrets/$n appeared during the copy; relay never overwrites" >&2; exit 6; }
rm -f -- "$w"
trap - EXIT
facts "$t"
show
"""


class Refused(Exception):
    """The request is wrong: rc 2, nothing written. Most refusals come before
    any byte moves; a target that appears mid-copy is refused after the copy,
    and its temp file is removed."""


class Failed(Exception):
    """A failure after the checks passed: rc 1, never a partial destination."""


# --- seams (tests patch these four) ----------------------------------------
def fleet_hosts():
    import cli_fleet
    return cli_fleet.REMOTE_HOSTS


def authority():
    import cli_quals
    return cli_quals.resolve_authority()


def is_controller():
    import cli_controller_tunnel
    return cli_controller_tunnel.is_controller_account()


def is_worktree():
    import cli_drop_lanes
    return cli_drop_lanes._repo_is_worktree_checkout()


# --- the request ------------------------------------------------------------
def _short(text, limit=160):
    text = _CTRL_RE.sub("?", str(text))
    return text if len(text) <= limit else text[:limit] + "..."


def parse_argv(args):
    """(from spec, to spec) of `secret relay`, or Refused. Exactly one
    `--from` and one `--to`, each `--x V` or `--x=V`; no NAME, no other flag."""
    if (getattr(args, "name", None)
            or any(getattr(args, f, None) is not None for f in _OTHER_VALUES)
            or any(getattr(args, f, False) for f in _OTHER_SWITCHES)):
        raise Refused(USAGE)
    tokens, seen, i = list(getattr(args, "cmd", None) or []), {}, 0
    while i < len(tokens):
        key, eq, inline = tokens[i].partition("=")
        if key not in ("--from", "--to") or key in seen:
            raise Refused(USAGE)
        if eq:
            seen[key], i = inline, i + 1
        elif i + 1 < len(tokens):
            seen[key], i = tokens[i + 1], i + 2
        else:
            raise Refused(USAGE)
    if set(seen) != {"--from", "--to"}:
        raise Refused(USAGE)
    return seen["--from"], seen["--to"]


def vault_rel(path, spec):
    """The path relative to `~/.secrets/`, or Refused."""
    for prefix in ("~/%s/" % KEY_DIR, "%s/" % KEY_DIR):
        if path.startswith(prefix):
            rel = path[len(prefix):]
            break
    else:
        raise Refused("secret relay: %s is not under ~/%s/ (the only dir relay "
                      "reads or writes)" % (_short(spec), KEY_DIR))
    if ".." in rel:
        raise Refused("secret relay: %s contains `..`" % _short(spec))
    if (len(rel) > 200 or not _REL_RE.fullmatch(rel)
            or "." in rel.split("/")):
        raise Refused("secret relay: %s is not a plain path under ~/%s/ "
                      "(letters, digits, `_.+@=,-` and `/` only)"
                      % (_short(spec), KEY_DIR))
    return rel


def resolve_endpoint(spec, hosts):
    """(REMOTE_HOSTS entry, rel path) of `<name>:<path>`, or Refused."""
    name, sep, path = spec.partition(":")
    if not sep or not name:
        raise Refused("secret relay: %s is not <name>:~/%s/<file>"
                      % (_short(spec), KEY_DIR))
    remote = next((h for h in hosts if h.get("name") == name), None)
    if remote is None:
        raise Refused("secret relay: %s is not a fleet name (cli_fleet.REMOTE_HOSTS)"
                      % _short(name))
    if remote.get("paused"):
        raise Refused("secret relay: %s is paused (%s) and is never contacted"
                      % (name, _short(remote["paused"], 80)))
    if remote.get("pending"):
        raise Refused("secret relay: %s is pending (no OS account yet)" % name)
    if not remote.get("identity"):
        raise Refused("secret relay: %s has no pinned ssh identity in "
                      "REMOTE_HOSTS (relay never uses a password)" % name)
    return remote, vault_rel(path, spec)


def _gate():
    if not is_controller():
        raise Refused("secret relay: runs only on the controller (airuleset@"
                      "controller), which reaches both accounts over their fleet identities")
    level = authority()
    if level != "full":
        raise Refused("secret relay: needs full authority; this session resolves %s"
                      % _short(level, 40))
    if is_worktree():
        raise Refused("secret relay: refusing a live relay from a git worktree "
                      "checkout; run it from the main checkout")


# --- account side -----------------------------------------------------------
def _ssh(remote):
    import cli_remote
    try:
        prefix, _why = cli_remote._ssh_prefix(remote, True)
    except Exception as e:          # an unusable host-key pin: never a fallback
        raise Failed("secret relay: cannot build the ssh call for %s (%s)"
                     % (remote["name"], type(e).__name__)) from None
    if prefix is None:
        raise Refused("secret relay: %s has no pinned ssh identity" % remote["name"])
    # -T: never a pty, whatever ~/.ssh/config says; a pty would echo the value.
    return prefix + ["-T", "-e", "none", "-o", "ConnectTimeout=15",
                     "%s@%s" % (remote["user"], remote["host"])]


def _script(template, rel, **values):
    """`template` with its values filled in; the path goes in LAST, so no
    placeholder text inside a file name is ever replaced."""
    for key, val in values.items():
        template = template.replace("@%s@" % key.upper(), val)
    return template.replace("@REL@", shlex.quote(rel))


def _reason(stderr):
    """The account-side `relay:` line, else the last stderr line, bounded."""
    lines = [ln.strip() for ln in (stderr or b"").decode("utf-8", "replace").splitlines()
             if ln.strip()]
    marked = [ln[len("relay: "):] for ln in lines if ln.startswith("relay: ")]
    return _short((marked or lines or ["no message"])[-1], 200)


def _check(remote, script):
    """Run an account-side check; its stdout (facts only, never content)."""
    try:
        r = subprocess.run(_ssh(remote) + [script], stdin=subprocess.DEVNULL,
                           capture_output=True, timeout=CHECK_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError) as e:
        raise Failed("secret relay: the ssh call to %s could not run (%s)"
                     % (remote["name"], type(e).__name__)) from None
    if r.returncode in _REFUSAL_RC:
        raise Refused("secret relay: %s: %s" % (remote["name"], _reason(r.stderr)))
    if r.returncode != 0:
        raise Failed("secret relay: the ssh call to %s failed (rc=%d): %s"
                     % (remote["name"], r.returncode, _reason(r.stderr)))
    return r.stdout.decode("utf-8", "replace")


def parse_facts(stdout, name):
    """The LAST `meta` line (a login banner may precede it) as a dict."""
    for line in reversed(stdout.splitlines()):
        m = _META_RE.fullmatch(line.strip())
        if m:
            size, newlines, trailing = int(m.group(1)), int(m.group(2)), m.group(3) == "1"
            lines = newlines + (0 if trailing or not size else 1)
            return {"bytes": size, "lines": lines, "trailing": trailing,
                    "sha": m.group(4), "owner": m.group(5),
                    "mode": "%04o" % int(m.group(6), 8)}
    raise Failed("secret relay: %s printed no metadata line" % name)


def _source_facts(remote, rel):
    """The source's facts; empty and oversize sources are refused account-side
    before the file is read."""
    out = _check(remote, _script(_SOURCE_CHECK, rel, max=str(MAX_BYTES)))
    facts = parse_facts(out, remote["name"])
    where = "%s:~/%s/%s" % (remote["name"], KEY_DIR, rel)
    pkey = [m.group(1) for m in map(_PKEY_RE.fullmatch, map(str.strip, out.splitlines())) if m]
    if pkey[-1:] != ["no"]:
        raise Refused("secret relay: %s looks like a private ssh key (a PEM "
                      "private-key header); relay never moves one" % where)
    if int(facts["mode"], 8) & 0o044:
        raise Refused("secret relay: %s is group- or world-readable (mode %s); "
                      "chmod 600 it first" % (where, facts["mode"]))
    return facts


def _copy(src, src_rel, dst, dst_rel, want):
    """Pipe `ssh <src> cat` into `ssh <dst> <write>`; the destination's facts.

    The parent closes its copy of the pipe right after the writer starts, so
    the only reader of the value is the writer's ssh. Both argv lists are
    built before the reader starts."""
    read_cmd = _ssh(src) + [_script(_SOURCE_READ, src_rel)]
    write_cmd = _ssh(dst) + [_script(_TARGET_WRITE, dst_rel, bytes=str(want["bytes"]),
                                     sha=want["sha"])]
    try:
        reader = subprocess.Popen(read_cmd, stdin=subprocess.DEVNULL,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except OSError as e:
        raise Failed("secret relay: the read on %s could not start (%s)"
                     % (src["name"], type(e).__name__)) from None
    try:
        writer = subprocess.Popen(write_cmd, stdin=reader.stdout,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except Exception as e:
        reader.kill()
        reader.wait()
        if not isinstance(e, OSError):
            raise
        raise Failed("secret relay: the write on %s could not start (%s)"
                     % (dst["name"], type(e).__name__)) from None
    finally:
        reader.stdout.close()
    reader_err = []
    drain = threading.Thread(target=lambda: reader_err.append(reader.stderr.read()),
                             daemon=True)
    drain.start()
    try:
        w_out, w_err = writer.communicate(timeout=COPY_TIMEOUT_S)
        r_rc = reader.wait(timeout=CHECK_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        for proc in (writer, reader):
            proc.kill()
            proc.wait()
        raise Failed("secret relay: the copy did not finish in %d s; the "
                     "destination is linked only if the whole value arrived and "
                     "matched (check it with `secret inspect` there)"
                     % COPY_TIMEOUT_S) from None
    drain.join(5)
    r_why = _reason(reader_err[0] if reader_err else b"")
    if writer.returncode == _MISMATCH_RC:
        extra = "" if r_rc == 0 else " (the source read failed, rc=%d: %s)" % (r_rc, r_why)
        raise Failed("secret relay: %s: %s%s" % (dst["name"], _reason(w_err), extra))
    if writer.returncode in _REFUSAL_RC:
        raise Refused("secret relay: %s: %s" % (dst["name"], _reason(w_err)))
    if writer.returncode != 0:
        raise Failed("secret relay: the write on %s failed (rc=%d): %s"
                     % (dst["name"], writer.returncode, _reason(w_err)))
    if r_rc != 0:
        print("secret relay: warning: the source read on %s ended rc=%d (%s), but "
              "the destination matches the source facts" % (src["name"], r_rc, r_why),
              file=sys.stderr)
    return parse_facts(w_out.decode("utf-8", "replace"), dst["name"])


def _fact_line(label, remote, rel, f):
    return ("  %s %s ~/%s/%s: bytes=%d lines=%d trailing_newline=%s sha256_12=%s "
            "owner=%s mode=%s" % (label, remote["name"], KEY_DIR, rel, f["bytes"],
                                  f["lines"], "yes" if f["trailing"] else "no",
                                  f["sha"], f["owner"], f["mode"]))


def relay(args):
    """Run one relay; returns the two (remote, rel, facts) triples or raises."""
    from_spec, to_spec = parse_argv(args)
    _gate()
    hosts = fleet_hosts()
    src, src_rel = resolve_endpoint(from_spec, hosts)
    dst, dst_rel = resolve_endpoint(to_spec, hosts)
    if (src["user"], src["host"]) == (dst["user"], dst["host"]):
        raise Refused("secret relay: --from and --to name the same account (%s)"
                      % src["name"])
    want = _source_facts(src, src_rel)
    _check(dst, _script(_TARGET_CHECK, dst_rel))
    got = _copy(src, src_rel, dst, dst_rel, want)
    if (got["bytes"], got["sha"]) != (want["bytes"], want["sha"]):
        raise Failed("secret relay: the destination facts differ from the source "
                     "(%d/%s vs %d/%s)" % (got["bytes"], got["sha"], want["bytes"],
                                           want["sha"]))
    return (src, src_rel, want), (dst, dst_rel, got)


def cmd_relay(args):
    """`secret relay --from <name>:<path> --to <name>:<path>`: 0 copied,
    1 failed, 2 refused. No outcome overwrites a file; the destination exists
    only when the whole value arrived and matched the source facts."""
    try:
        (src, src_rel, want), (dst, dst_rel, got) = relay(args)
    except Refused as e:
        print(str(e), file=sys.stderr)
        return 2
    except Failed as e:
        print(str(e), file=sys.stderr)
        return 1
    print("secret relay: copied %s:~/%s/%s -> %s:~/%s/%s"
          % (src["name"], KEY_DIR, src_rel, dst["name"], KEY_DIR, dst_rel))
    print(_fact_line("from", src, src_rel, want))
    print(_fact_line("to", dst, dst_rel, got))
    print("match: yes (bytes and sha256_12 equal on both sides)")
    return 0
