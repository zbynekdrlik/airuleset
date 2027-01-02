"""#1395: `airuleset.py session-shrink` keeps a long session on /compact.

A transcript (``~/.claude/projects/<dir>/<id>.jsonl``) is append-only from a
normal interactive session: ``/compact`` keeps the CONVERSATION small, but the
FILE keeps every record (942 MB on the controller, 23.11.2026), and every
``claude -c`` streams all of it again.

Claude Code 2.1.330 already has its own on-disk compactor
(``performCompactTranscript``). It uses a per-type keep policy, copies rows
appended during the rewrite, aborts when the source changes under it, and
renames atomically. It runs in a NON-interactive session with
``CLAUDE_CODE_TRANSCRIPT_LOCAL_GC=1`` when a ``/compact`` completes
(``requestCompact``). It skips a file under 5 MiB or a low-yield rewrite. Proven
on a scratch session: 7 890 993 -> 135 681 bytes, with the same resume answer.
So this command does not rewrite anything itself. It is a thin wrapper.

Owner 23.11.2026: only sessions of at least 100 MiB are shrunk (the default
floor, ``DEFAULT_MIN_MIB``; ``--min-mib`` may lower it with an explicit value,
never below Claude Code's own 5 MiB), and the footer ``shrink <N>M`` shows from
the same 100 MiB.

1. Refuse when:
   * the file is not a regular file owned by the caller (run it AS the owner);
   * the session is live: an open fd, a ``~/.claude/sessions`` record of a live
     pid (EPERM = alive), a running claude (native or npm) naming the id, or
     an mtime within ``--min-idle-min``;
   * no recorded cwd sanitizes to the ``projects/<dir>`` name (a cwd over 200
     characters is refused with that reason: Claude Code shortens such names);
   * a ``<file>.shrink-*.failed.gz`` from an earlier failed run exists.
2. Back the file up to ``<file>.shrink-<UTC ts>.gz``. That name is not
   ``*.jsonl``/``*.jsonl.gz``, so no session list or sweep takes it for a
   session. The backup is written to a random dot-temp opened 0600, fsynced,
   renamed, and given the original's ns atime/mtime.
3. Check liveness AGAIN (the backup took time), then run an ISOLATED
   ``claude --resume <id> -p`` that gets ``/compact`` on its stream-json input,
   kept open until the rewrite is in place: hooks disabled
   (``--settings {"disableAllHooks":true}``), ``--strict-mcp-config`` with an
   empty MCP config, ``--tools ""``, ``--model claude-sonnet-5-5``, and an env
   with every ``CLAUDE*`` variable dropped except ``CLAUDE_CONFIG_DIR`` (only
   the GC switch added). It runs
   in the recorded cwd whose sanitized form IS the ``projects/<dir>`` name, so
   it resumes this session and no other. The /compact is one model call.
4. Verify: a compact boundary with a uuid the file did not have before, a
   smaller file, and every session-metadata type the file had (except Claude
   Code's reclaimable request/file-history rows). On any failure after the
   run the backup is renamed ``<file>.shrink-<ts>.failed.gz`` (the only clean
   copy: never pruned, and it blocks the next run until a person looks), and a
   file the run changed is put back from it.
5. Clean this session's native temps (``<file>.compact.tmp.*``) that predate
   the run or that its own child left, and keep only its newest backup.

Dry-run is the default. ``--apply`` runs it. Only the caller's OWN sessions:
``--account X`` refuses unless it runs as X. Streaming reads only (the #1224
lesson).
"""
import argparse
import contextlib
import fcntl
import getpass
import gzip
import json
import os
import re
import secrets
import shlex
import signal
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from cli_session_live import session_pids
from cli_session_live import pid_alive as _pid_alive  # noqa: F401  (re-export)
from cli_stop_steps import steps, waiting

MIB = 1024 * 1024
NATIVE_MIN_BYTES = 5 * MIB           # Claude Code's own floor (d6a = 5242880)
DEFAULT_MIN_MIB = 100                # owner 23.11.2026: shrink only from 100 MiB
DEFAULT_OVER_MIB = DEFAULT_MIN_MIB
_LONG_DIR = 200                      # Claude Code shortens a longer projects dir name
DEFAULT_MIN_IDLE_MIN = 10
NATIVE_TIMEOUT_S = 1800
COMPACT_ANSWER_S = 600               # /compact is one model call; 90 s on a 2 GB file
REWRITE_START_S = 120                # the rewrite follows the new boundary within seconds
START_MIN_BYTES = DEFAULT_MIN_MIB * MIB
REGROWN_BYTES = 50 * MIB             # what a file has to gain before it is tried again
START_TIMEOUT_S = 600                # both runs of Claude; 2.8 GB took 4 minutes (24.12.2026)
SETTLE_S = 5                         # and what its processes get to vanish after a kill
END_S = 60                           # what the compactor gets to end once its input is closed
PACK_BYTES = 4 * MIB
BUSY_RC = 3                          # the launcher must not open the conversation now
HEAD_BYTES = 64 * 1024
GOAL_NOTE = ".shrink-goal"           # <file>.shrink-goal: the goal while the file is rewritten
GC_ENV = "CLAUDE_CODE_TRANSCRIPT_LOCAL_GC"
COMPACT_MODEL = "claude-sonnet-5-5"
ISOLATION_ARGS = ["--settings", '{"disableAllHooks":true}', "--strict-mcp-config",
                  "--mcp-config", '{"mcpServers":{}}', "--tools", "", "--model", COMPACT_MODEL]
COMPACT_NEEDLE = b'"compact_boundary"'
_ENTRYPOINT = re.compile(rb'"entrypoint":"([a-z-]+)"')
PROBE_PROMPT = "Reply with exactly: LOADED"
PROBE_TIMEOUT_S = 600
# rows Claude Code's own compactor legitimately reclaims (probe 23.11.2026: the
# api-request* replay rows went, every other metadata type stayed)
RECLAIMABLE_META = frozenset({"api-request", "api-request-blob", "api-request-shape",
                              "api-request-resumed", "file-history-snapshot",
                              "file-history-delta", "attribution-snapshot",
                              "call-started"})   # #1434: a tool call began; its result row makes it void
_META_HEAD = re.compile(rb'^\{"type":"([A-Za-z0-9_-]+)"')
READER = re.compile(r"^pid (\d+) holds the file open$")
_CWD = re.compile(rb'"cwd":"((?:[^"\\]|\\.)*)"')


class Refused(Exception):
    """The session must not be shrunk (or the shrink failed); says why."""


class Limited(Refused):
    """The account's usage limit stopped the run. It passes by itself, so no
    failed backup is left to block the next run."""


class _ChangedDuringProbe(Exception):
    """The session file changed while the load probe ran: someone may have
    resumed it, so restoring the backup could discard their turns."""


def session_id(path):
    base = os.path.basename(path)
    return base[:-len(".jsonl")] if base.endswith(".jsonl") else base


def census(path):
    """``(metadata types present, compact boundary uuids)``, streamed."""
    types, boundaries = set(), set()
    with open(path, "rb") as fh:
        for raw in fh:
            m = _META_HEAD.match(raw)
            if m:
                types.add(m.group(1).decode())
            elif COMPACT_NEEDLE in raw:
                try:
                    rec = json.loads(raw)
                except ValueError:
                    print("session-shrink: %s: a torn boundary-like line skipped" % path,
                          file=sys.stderr)
                    continue
                if rec.get("subtype") == "compact_boundary":
                    boundaries.add(rec.get("uuid"))
    return types, boundaries


def sanitize(path):
    """Claude Code's ``projects/<dir>`` name for a cwd."""
    return re.sub(r"[^A-Za-z0-9]", "-", path)


def _cwds(path):
    """The folders its rows name, the newest first, from the end of the whole file: after a
    long piece of work in a worktree the conversation's own folder stands far before it.
    One name in a row is given once, a torn one not at all."""
    end, last = os.path.getsize(path), None
    with open(path, "rb") as fh:
        while end > 0:
            start = max(0, end - PACK_BYTES)
            fh.seek(start)
            chunk = fh.read(end - start + HEAD_BYTES)       # a name may lie across the border
            for m in reversed([m for m in _CWD.finditer(chunk) if start + m.start() < end]):
                if m[1] == last:
                    continue
                last = m[1]
                try:
                    cwd = json.loads(b'"' + last + b'"')
                except ValueError:
                    continue
                yield cwd
            end = start


def recorded_cwd(path):
    """The newest recorded ``cwd`` whose sanitized form names this file's projects dir, or None,
    and then one whose sanitized name is over 200 characters, or None."""
    want, long = os.path.basename(os.path.dirname(os.path.abspath(path))), None
    for cwd in _cwds(path):
        name = sanitize(cwd)
        if name == want:
            return cwd, None
        if len(name) > _LONG_DIR:
            long = long or cwd
    return None, long


def _is_claude(cmdline):
    """A Claude Code process: ``claude …``, ``…/claude/versions/<v>``, or an npm
    install run by node (``node …/@anthropic-ai/claude-code/cli.js`` /
    ``node …/bin/claude``). Never a shell or a tool whose text names the id."""
    argv = cmdline.split(b"\0")
    a0 = argv[0]
    if os.path.basename(a0) == b"claude" or b"/claude/versions/" in a0:
        return True
    if os.path.basename(a0).startswith(b"node") and len(argv) > 1:
        a1 = argv[1]
        return b"@anthropic-ai/claude-code" in a1 or os.path.basename(a1) == b"claude"
    return False


def live_reason(path, home=None, proc_dir="/proc", now=None, min_idle_min=DEFAULT_MIN_IDLE_MIN):
    """Why ``path`` is (or may be) in live use by another process, or ``""``. Undeterminable = live. A Claude Code is named before a mere reader."""
    real = os.path.realpath(path)
    sid = session_id(path)
    now = time.time() if now is None else now
    try:
        age = now - os.stat(path).st_mtime
    except OSError as e:
        return "cannot stat (%s)" % e
    if age < min_idle_min * 60:
        return "modified %.0f s ago (< %g min idle)" % (age, min_idle_min)
    try:
        running = session_pids(home or os.path.expanduser("~"), sid, proc_dir)
    except OSError as e:
        return "cannot read the session records (%s)" % e
    if running:
        return "running claude pid %s has this session id" % running[0]
    try:
        pids = [p for p in os.listdir(proc_dir) if p.isdigit()]
    except OSError as e:
        return "cannot list %s (%s)" % (proc_dir, e)
    reader = ""
    for pid in pids:
        if pid == str(os.getpid()):
            continue
        try:
            with open(os.path.join(proc_dir, pid, "cmdline"), "rb") as fh:
                cmd = fh.read()
        except OSError:
            cmd = b""
        claude = _is_claude(cmd)
        if claude and sid.encode() in cmd:
            return "claude pid %s names this session id on its command line" % pid
        fd_dir = os.path.join(proc_dir, pid, "fd")
        try:
            fds = os.listdir(fd_dir)
        except OSError:
            continue
        for fd in fds:
            try:
                held = os.readlink(os.path.join(fd_dir, fd)) == real
            except OSError:
                continue
            if held and claude:
                return "claude pid %s holds the file open" % pid
            if held:
                reader = reader or "pid %s holds the file open" % pid
    return reader


def claude_reason(path, home=None, proc_dir="/proc"):
    """#1434: `live_reason` for Claude Code only. A process that merely has the
    file open (a grep, a pager) harms neither a restore nor a resume."""
    why = live_reason(path, home=home, proc_dir=proc_dir, min_idle_min=0)
    return "" if READER.match(why) else why


def goal_active(path):
    """#1434: the text of the session's active `/goal`, else None ("" = active, text
    unknown). The native compactor drops every goal row (measured on 2.1.353), and
    Claude Code restores a goal on resume only from them."""
    from watchdog.goal_scan import seed_goal_marker
    mark = seed_goal_marker(path, cap_bytes=sys.maxsize)[1]
    if not (isinstance(mark, dict) and mark.get("state") == "set"):
        return None
    return str(mark.get("payload") or "").strip()


def is_limit(text):
    from watchdog.decide import is_account_dispatch_block
    return is_account_dispatch_block(text)


def fit(path, euid=None):
    """Refuse a file that cannot be shrunk whoever has it open; returns ``(stat, cwd)``. The
    watchdog asks it before it ends a window (`watchdog/overgrown`)."""
    if os.path.islink(path):
        raise Refused("%s: a symlink, never followed" % path)
    st = os.stat(path)
    if not os.path.isfile(path):
        raise Refused("%s: not a regular file" % path)
    euid = os.geteuid() if euid is None else euid
    if st.st_uid != euid:
        raise Refused("%s: owner uid %d is not you (uid %d): run it as the owner"
                      % (path, st.st_uid, euid))
    failed = [n for n in _siblings(path, ".shrink-") if n.endswith(".failed.gz")]
    if failed:
        raise Refused("%s: an earlier failed backup %s exists; look at it (it is the clean "
                      "copy) and move it away before another run" % (path, failed[0]))
    cwd, long = recorded_cwd(path)
    if long:
        raise Refused("%s: its cwd %r is over %d characters once sanitized; Claude Code "
                      "shortens such projects dir names and session-shrink cannot prove "
                      "which cwd resumes it" % (path, long, _LONG_DIR))
    if not cwd:
        raise Refused("%s: no recorded cwd matches its projects dir %s; claude --resume "
                      "would open another project" % (path, os.path.basename(
                          os.path.dirname(os.path.abspath(path)))))
    if not os.path.isdir(cwd):
        raise Refused("%s: its recorded cwd %r is gone; claude --resume needs it" % (path, cwd))
    return st, cwd


def check(path, home=None, euid=None, min_idle_min=DEFAULT_MIN_IDLE_MIN, proc_dir="/proc",
          drop_goal=False):
    """Refuse an unsafe target; returns ``(stat, cwd)``."""
    st, cwd = fit(path, euid)
    if not drop_goal and goal_active(path) is not None:
        raise Refused("%s: its newest /goal record is ACTIVE; Claude Code's compactor keeps no "
                      "goal record, so the shrunk session would resume with no goal — end or "
                      "clear the goal first, or pass --drop-goal" % path)
    why = live_reason(path, home=home, proc_dir=proc_dir, min_idle_min=min_idle_min)
    if why:
        raise Refused("%s: in live use: %s" % (path, why))
    return st, cwd


def backup(path, st, now=None):
    """Gzip copy beside the file: random 0600 dot-temp -> fsync -> rename;
    the original's ns atime/mtime. Returns the backup path."""
    ts = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(now if now is not None else time.time()))
    final = "%s.shrink-%s.gz" % (path, ts)
    if os.path.exists(final):
        raise Refused("%s: backup %s already exists" % (path, final))
    d = os.path.dirname(path) or "."
    mine = ".%s.shrink-" % os.path.basename(path)
    for left in os.listdir(d):                # a run that was killed; `alone` keeps a second one out
        if left.startswith((mine, ".%s.restore-" % os.path.basename(path))) and left.endswith(".tmp"):
            os.unlink(os.path.join(d, left))
    tmp = os.path.join(d, "%s%s.tmp" % (mine, secrets.token_hex(6)))
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        # gzip members made on all cores: one core needed five minutes for 2.8 GB
        cores = os.cpu_count() or 1
        with os.fdopen(fd, "wb") as raw, waiting():
            copied = 0
            with ThreadPoolExecutor(cores) as pool, open(path, "rb") as src:
                while True:
                    chunks = [c for c in (src.read(PACK_BYTES) for _ in range(cores)) if c]
                    if not chunks:
                        break
                    for packed in pool.map(lambda c: gzip.compress(c, 1), chunks):
                        raw.write(packed)
                    copied += sum(map(len, chunks))
            raw.flush()
            os.fsync(raw.fileno())
        if copied < st.st_size:
            raise Refused("%s: shorter than its stat while backing up" % path)
        os.utime(tmp, ns=(st.st_atime_ns, st.st_mtime_ns))
        os.rename(tmp, final)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
    return final


def _answer(raw):
    """``(compacted, error, text)`` from a stream-json output so far; ``text`` is its
    newest result, or its plain tail when it has none."""
    compacted, result = False, None
    for line in raw.splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict):
            compacted = compacted or rec.get("subtype") == "compact_boundary"
            result = rec if rec.get("type") == "result" else result
    if result is None:
        return compacted, False, raw.strip()[-400:]
    text = str(result.get("result") or "")[-400:]
    return compacted, bool(result.get("is_error") or text and not compacted), text


def _await_rewrite(p, path, before, stale, out, deadline):
    """Wait until the compactor's rewrite is in place. Returns "" or what went wrong.
    The answer comes first and the rewrite after it, minutes later for a big file."""
    compacted, last = False, time.monotonic()
    while p.poll() is None:
        now, temps = time.monotonic(), set(_siblings(path, ".compact.tmp.")) - stale
        if os.path.getsize(path) < before and not temps:
            return ""
        out.seek(0)
        was, (compacted, error, _text) = compacted, _answer(out.read().decode("utf-8", "replace"))
        if error:
            return "no compaction"
        if temps or compacted != was:
            last = now
        if now > deadline or now - last > (REWRITE_START_S if compacted else COMPACT_ANSWER_S):
            return "no rewrite in %d s" % (now - last)
        time.sleep(0.5)
    return ""


def shown_entrypoint(path):
    """``(offset, value)`` of the ``entrypoint`` that ``claude -c`` offers a conversation by:
    ``cli`` is a person's window, ``sdk-…`` a program's, None is offered too. It is the first
    one in the first 64 KB, else the last one in the last 64 KB (trials on 2.1.357,
    24. and 25.12.2026)."""
    with open(path, "rb") as fh:
        m, at = _ENTRYPOINT.search(fh.read(HEAD_BYTES)), 0
        if not m:
            at = fh.seek(max(0, os.path.getsize(path) - HEAD_BYTES))
            m = next(reversed(list(_ENTRYPOINT.finditer(fh.read(HEAD_BYTES)))), None)
    return (at + m.start(), m.group(1).decode()) if m else None


def _keep_a_window(path, first):
    """The rewrite may begin or, behind megabytes of ``data-flow-records``, end with the
    compactor's own rows, and then ``claude -c`` no longer finds the window's conversation.
    Same length, so nothing in the file moves."""
    now = shown_entrypoint(path)
    if now and now[1].startswith("sdk") and not (first and first[1].startswith("sdk")):
        old, new = (b'"entrypoint":"%s"' % v.encode() for v in (now[1], "cli"))
        st = os.stat(path)
        with open(path, "r+b") as fh:
            fh.seek(now[0])
            fh.write(new.ljust(len(old)))
        os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))     # `-c` takes the newest: this is no new turn


def native_compact(path, cwd, claude_bin="claude", env=None, timeout=NATIVE_TIMEOUT_S):
    """An isolated ``claude --resume <id> -p`` with the GC env, in ``cwd``, that gets
    ``/compact`` on its input: no hooks, no MCP, no tools, a fixed model, no ``CLAUDE*``
    env of the caller, and its own session, so a Ctrl-C in the terminal does not cut
    the rewrite short. #1434: it ends when its input ends, also in the middle of the
    rewrite, so the input stays open until the smaller file is in place."""
    e = {k: v for k, v in (os.environ if env is None else env).items()
         if not k.startswith("CLAUDE") or k == "CLAUDE_CONFIG_DIR"}
    e[GC_ENV] = "1"
    argv = [claude_bin, "--resume", session_id(path), "-p", "--input-format", "stream-json",
            "--output-format", "stream-json", "--verbose"] + ISOLATION_ARGS
    before, stale = os.path.getsize(path), set(_siblings(path, ".compact.tmp."))
    ask = json.dumps({"type": "user", "message": {"role": "user", "content": "/compact"}}) + "\n"
    with tempfile.TemporaryFile() as out:
        try:
            p = subprocess.Popen(argv, cwd=cwd, env=e, stdin=subprocess.PIPE, stdout=out,
                                 stderr=subprocess.STDOUT, start_new_session=True)
        except OSError as exc:
            return None, str(exc)
        try:
            with contextlib.suppress(BrokenPipeError):      # it is gone already; its exit code tells
                p.stdin.write(ask.encode())
                p.stdin.flush()
            with waiting():
                why = _await_rewrite(p, path, before, stale, out, time.monotonic() + timeout)
                with contextlib.suppress(BrokenPipeError):
                    p.stdin.close()
                with contextlib.suppress(subprocess.TimeoutExpired):
                    p.wait(END_S)
        finally:                                            # also on Ctrl-C: it has its own session
            if p.poll() is None:
                os.killpg(p.pid, signal.SIGKILL)
        rc = p.wait()
        out.seek(0)
        text = _answer(out.read().decode("utf-8", "replace"))[2]
    return (rc or 1, "%s: %s" % (why, text)) if why else (rc, text)


@contextlib.contextmanager
def alone(home, folder):
    """One shrink at a time in an account; a second window waits for the first. The file
    says in which projects folder it runs."""
    with open(_lock_file(home), "a") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            _say("airuleset: iné okno tohto účtu práve zmenšuje svoj súbor, čakám naň.")
            with waiting():
                fcntl.flock(fh, fcntl.LOCK_EX)
        fh.truncate(0)
        fh.write(folder)
        fh.flush()
        yield


def _lock_file(home):
    return os.path.join(home or os.path.expanduser("~"), ".claude", "airuleset-session-shrink.lock")


def _say(text):
    with contextlib.suppress(OSError):          # the terminal may be closed; the work goes on
        print(text, file=sys.stderr, flush=True)


def shrink(path, home=None, **kw):
    """Run the native compactor on one idle session. Returns a result dict."""
    with steps(), alone(home, os.path.dirname(os.path.abspath(path))):
        used_up = os.path.exists(path + GOAL_NOTE) and not owed_goal(path)
        res = _shrink(path, home=home, **kw)
        if used_up and res["action"] != "skip":      # the rewrite dropped the row that says so
            _keep_a_window(path, (0, "cli"))
            os.unlink(path + GOAL_NOTE)
        return res


def _shrink(path, home=None, claude_bin="claude", env=None, euid=None,
            min_idle_min=DEFAULT_MIN_IDLE_MIN, min_bytes=DEFAULT_MIN_MIB * MIB, proc_dir="/proc",
            drop_goal=False, timeout=NATIVE_TIMEOUT_S):
    st, cwd = check(path, home=home, euid=euid, min_idle_min=min_idle_min, proc_dir=proc_dir,
                    drop_goal=drop_goal)
    res = {"path": path, "before": st.st_size, "after": st.st_size, "cwd": cwd,
           "backup": None, "action": "skip"}
    if st.st_size < min_bytes:
        res["reason"] = "under the %d-byte floor" % min_bytes
        return res
    with waiting():
        before_types, before_bounds = census(path)
    first = shown_entrypoint(path)
    res["backup"] = backup(path, st)
    why = live_reason(path, home=home, proc_dir=proc_dir, min_idle_min=0)
    if why:
        raise Refused("%s: in live use after the backup: %s; nothing ran, backup at %s"
                      % (path, why, res["backup"]))
    stale, deadline = set(_siblings(path, ".compact.tmp.")), time.monotonic() + timeout
    rc, out = 1, "stopped by hand"
    try:
        rc, out = native_compact(path, cwd, claude_bin=claude_bin, env=env, timeout=timeout)
    except KeyboardInterrupt:
        rc = 1
    _keep_a_window(path, first)             # after an error too: the original may not come back
    # the child has exited (or was killed): a temp it left is its own; with no
    # child exit code only the pre-run leftovers are ours to clean
    clean_native_temps(path, None if rc is not None else stale)
    ran = _stamp(path)
    if rc != 0:
        problem = "claude --resume -p, /compact failed (%s): %s" % (
            "exit %s" % rc if rc is not None else "did not run", out)
        if ran == (st.st_size, st.st_mtime_ns):
            if is_limit(out):
                os.unlink(res["backup"])
                raise Limited("%s: %s; the file is unchanged" % (path, problem))
            raise Refused("%s: %s; backup kept at %s" % (path, problem, _mark_failed(res["backup"])))
        _give_up(path, res["backup"], st, problem, ran, home, proc_dir)
    try:
        problem = _problem(path, home, cwd, st, before_types, before_bounds, claude_bin, env,
                           min(PROBE_TIMEOUT_S, max(60, deadline - time.monotonic())))
        after = os.path.getsize(path)
    except _ChangedDuringProbe:
        raise Refused("%s: the session file changed while the load probe ran (resumed in the "
                      "meantime?); it is not restored, so no new turn is lost; check that it "
                      "loads; backup kept at %s" % (path, _mark_failed(res["backup"])))
    except (Exception, KeyboardInterrupt) as e:     # noqa: BLE001 -- an unchecked rewrite never stays
        problem = "the check itself failed: %s: %s" % (type(e).__name__, e)
    if problem:
        _give_up(path, res["backup"], st, "after the native compactor " + problem, ran, home,
                 proc_dir)
    prune_backups(path, keep=res["backup"])
    res.update(after=after, action="shrunk")
    return res


def reminders_gone(path, home):
    """#1434: the reminders (`CronCreate`) the window held at its last Stop must stand in the rewrite, where the
    compactor puts them in a row of their own: what made them is no longer in the file. "" or what is missing."""
    from watchdog import session_status
    folder = Path(home or os.path.expanduser("~")) / ".claude" / "session-status"
    data = session_status.read_status(sid=session_id(path), base_dir=folder, on_warn=lambda _m: None).data or {}
    if not data.get("crons") or not session_status.reminders_ahead(data, time.time()):
        return ""
    kept = 0
    with open(path, "rb") as fh:
        for raw in fh:
            if b'"session_cron_carry"' in raw:
                row = json.loads(raw).get("attachment") or {}
                kept = len(row["tasks"]) if row.get("type") == "session_cron_carry" else kept
    return "" if kept >= data["crons"] else "only %d of its %d reminders are left" % (kept, data["crons"])


def _problem(path, home, cwd, st, before_types, before_bounds, claude_bin, env, timeout):
    """What is wrong with the rewrite, or ""."""
    with waiting():
        after_types, after_bounds = census(path)
        unread = unloadable(path) or reminders_gone(path, home)
    after = os.path.getsize(path)
    lost = sorted((before_types - RECLAIMABLE_META) - after_types)
    if not (after_bounds - before_bounds):
        return "no new compact boundary (the /compact did not run)"
    if after >= st.st_size:
        return "the file did not shrink (%d -> %d bytes)" % (st.st_size, after)
    if lost:
        return "kept-forever types are gone: %s" % ", ".join(lost)
    return unread or load_probe(path, cwd, claude_bin=claude_bin, env=env, timeout=timeout)


def _stamp(path):
    """``(size, mtime)`` or None: what tells one state of the file from another."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    return st.st_size, st.st_mtime_ns


def _give_up(path, backup_path, st, problem, ran, home, proc_dir):
    """#1434: never leave a dead session behind. Restore the original, keep the
    backup as failed and refuse. The restore is left out when somebody works on
    the session or wrote to it after the compactor (``ran`` = the file then)."""
    now, end = _stamp(path), time.monotonic() + SETTLE_S
    why = claude_reason(path, home=home, proc_dir=proc_dir) if now else ""
    while why and time.monotonic() < end:       # the killed compactor's own processes need a moment to go
        time.sleep(0.5)
        why = claude_reason(path, home=home, proc_dir=proc_dir)
    if why or (now and now != ran):
        raise Refused("%s: %s; not restored, so no new turn is lost: %s; check that it loads; "
                      "backup kept at %s" % (path, problem, why or "somebody wrote to it since",
                                             _mark_failed(backup_path)))
    try:
        _restore(path, backup_path, st)
    except OSError as e:
        raise Refused("%s: %s; the original could NOT be restored (%s): unpack %s over it"
                      % (path, problem, e, _mark_failed(backup_path)))
    if is_limit(problem):
        os.unlink(backup_path)
        raise Limited("%s: %s; the original is restored" % (path, problem))
    raise Refused("%s: %s; the original is restored, backup kept at %s"
                  % (path, problem, _mark_failed(backup_path)))


def unloadable(path):
    """#1434: why the rewrite has a known-broken shape, else ''. CC 2.1.337's
    compactor once wrote david3's conversation rows without a ``uuid`` and
    ``-c``/``--resume`` then found no conversation. A ``data-flow-incomplete``
    row is NOT such a shape: a healthy compacted data-flow session starts with
    one and loads (live repro 5.12., CC 2.1.332 and 2.1.337)."""
    no_uuid = 0
    with open(path, "rb") as fh:
        for raw in fh:
            if b'"user"' in raw or b'"assistant"' in raw:
                try:
                    rec = json.loads(raw)
                except ValueError:
                    continue
                if rec.get("type") in ("user", "assistant") and not rec.get("uuid"):
                    no_uuid += 1
    if no_uuid:
        return "the rewrite is unloadable: %d conversation row(s) without a uuid" % no_uuid
    return ""


def load_probe(path, cwd, claude_bin="claude", env=None, timeout=PROBE_TIMEOUT_S):
    """#1434: '' when Claude Code really resumes the rewrite, else why not.

    ``--fork-session --no-session-persistence``: the owner's session gets no extra turn
    and the probe leaves no file of its own (tried on 2.1.357)."""
    e = {k: v for k, v in (os.environ if env is None else env).items()
         if not k.startswith("CLAUDE") or k == "CLAUDE_CONFIG_DIR"}
    argv = [claude_bin, "--resume", session_id(path), "--fork-session", "--no-session-persistence",
            "-p", PROBE_PROMPT, "--output-format", "json"] + ISOLATION_ARGS
    st = os.stat(path)
    try:
        with subprocess.Popen(argv, cwd=cwd, env=e, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True, start_new_session=True) as r:
            try:
                with waiting():
                    stdout, stderr = r.communicate(timeout=timeout)
            finally:                                        # a stop must not leave it running
                if r.poll() is None:
                    os.killpg(r.pid, signal.SIGKILL)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return "the rewrite is unloadable: the load probe did not run: %s" % exc
    res = {}
    for line in reversed(stdout.splitlines()):   # the result is the last JSON line
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if isinstance(obj, dict):
            res = obj
            break
    now = os.stat(path)
    if (now.st_size, now.st_mtime_ns) != (st.st_size, st.st_mtime_ns):
        raise _ChangedDuringProbe()
    told = str(res.get("result") or stderr or stdout).strip()[-300:]
    if r.returncode != 0:
        return "the rewrite is unloadable: the load probe failed (exit %s): %s" % (r.returncode, told)
    if res.get("is_error") or str(res.get("result")).split()[:1] != ["LOADED"]:   # a line of the person's own rules may follow
        return "the rewrite is unloadable: the load probe did not answer LOADED: %s" % told
    return ""


def _restore(path, backup_path, st):
    """Put the backup's bytes back at ``path``: dot-temp, fsync, ns times, rename."""
    d = os.path.dirname(path) or "."
    tmp = os.path.join(d, ".%s.restore-%s.tmp" % (os.path.basename(path), secrets.token_hex(6)))
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as out, gzip.open(backup_path, "rb") as src:
            while True:
                chunk = src.read(MIB)
                if not chunk:
                    break
                out.write(chunk)
            out.flush()
            os.fsync(out.fileno())
        os.chmod(tmp, st.st_mode & 0o7777)
        os.utime(tmp, ns=(st.st_atime_ns, st.st_mtime_ns))
        os.rename(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def _siblings(path, infix):
    d, base = os.path.split(path)
    return sorted(n for n in os.listdir(d or ".") if n.startswith(base + infix))


def _mark_failed(backup_path):
    """Rename a backup whose run failed to ``….failed.gz``: it is the only clean
    copy, so pruning must never take it."""
    failed = backup_path[:-len(".gz")] + ".failed.gz"
    os.rename(backup_path, failed)
    return failed


def clean_native_temps(path, only=None):
    """Remove this session's native ``<file>.compact.tmp.*`` temps: all of them
    once the child has exited (``only`` None), else only the names in ``only``
    (the ones that predate the run)."""
    d = os.path.dirname(path) or "."
    for n in _siblings(path, ".compact.tmp."):
        if only is not None and n not in only:
            continue
        os.unlink(os.path.join(d, n))
        _say("session-shrink: removed native temp %s" % n)


def prune_backups(path, keep):
    """Keep only the newest backup of this session (``keep``); a ``.failed.gz``
    is never pruned."""
    d = os.path.dirname(path) or "."
    for n in _siblings(path, ".shrink-"):
        full = os.path.join(d, n)
        if n.endswith(".gz") and not n.endswith(".failed.gz") and full != keep:
            os.unlink(full)
            _say("session-shrink: removed older backup %s" % n)


def candidates(home, over_bytes):
    """The caller's main session transcripts at least ``over_bytes`` big."""
    root = os.path.join(home, ".claude", "projects")
    try:
        dirs = sorted(os.listdir(root))
    except OSError:
        return []
    found = []
    for d in dirs:
        full = os.path.join(root, d)
        try:
            names = os.listdir(full)
        except OSError:
            continue
        for n in sorted(names):
            p = os.path.join(full, n)
            if n.endswith(".jsonl") and not os.path.islink(p):
                try:
                    if os.stat(p).st_size >= over_bytes:
                        found.append(p)
                except OSError:
                    continue
    return found


def _stopped(home, cwd, path):
    """The owner stopped this session (#1257). It stays as it is: the rewrite would drop
    his stop, and the goal as the first prompt would set it to work again."""
    from watchdog.owner_stop import sid_latch
    return sid_latch(os.path.join(home, ".claude", "projects"), cwd, session_id(path), {})


def _end_orphans(path):
    """A killed run's compactor or load check lives on in its own session, and would still
    put its rewrite in place. Its isolation arguments tell it from what a person runs, and
    under the lock it can be no other run of ours."""
    ours = {session_id(path).encode(), *(a.encode() for a in ISOLATION_ARGS)}
    end = time.monotonic() + SETTLE_S
    while time.monotonic() < end:
        left = False
        for pid in filter(str.isdigit, os.listdir("/proc")):
            with contextlib.suppress(OSError), open("/proc/%s/cmdline" % pid, "rb") as fh:
                if ours.issubset(fh.read().split(b"\0")):
                    os.kill(int(pid), signal.SIGKILL)
                    left = True
        if not left:
            break
        time.sleep(0.2)
    clean_native_temps(path)


def _newest_window(folder):
    """The conversation ``claude -c`` would open, after files a killed run left are put right."""
    names = os.listdir(folder)
    for n in names:
        if n.endswith(GOAL_NOTE):
            left = os.path.join(folder, n[:-len(GOAL_NOTE)])
            if os.path.exists(left):
                _end_orphans(left)
                _keep_a_window(left, (0, "cli"))
            else:
                os.unlink(left + GOAL_NOTE)
    files = [os.path.join(folder, n) for n in names if n.endswith(".jsonl")]
    return next((p for p in sorted(files, key=os.path.getmtime, reverse=True)
                 if not (shown_entrypoint(p) or (0, ""))[1].startswith("sdk")), None)


def owed_goal(path):
    """The goal kept beside a shrunk conversation until its file has a goal row again, or "": the next
    start gives it back and shrinks nothing. Without a goal row the whole file is read."""
    from watchdog.goal_scan import seed_goal_marker
    goal = Path(path + GOAL_NOTE).read_text() if os.path.exists(path + GOAL_NOTE) else ""
    return "" if goal and seed_goal_marker(path, cap_bytes=sys.maxsize)[1] is not None else goal


def _resume_args(path, home, cwd):
    """The arguments that resume a rewritten conversation, one per line: ``--resume <id>``, ``-- /goal …``. The
    note goes only when no goal is owed or the owner stopped the session: who was to get them may be gone."""
    goal = "" if _stopped(home, cwd, path) else owed_goal(path)
    if not goal:
        os.unlink(path + GOAL_NOTE)
    elif claude_reason(path, home=home):        # opened elsewhere: the next start gives it back
        return ""
    args = ["--resume", session_id(path)] + (["--", "/goal " + goal] if goal else [])
    return "".join("%s\n" % " ".join(x.split()) for x in args)


def start(cwd=None, home=None, claude_bin="claude", env=None):
    """#1434: the launcher's step before it resumes the newest conversation of a folder.

    A file over 100 MiB is shrunk first, and again when it has grown by 50 MiB since the
    last try. Returns "" (the file is as it was, with its goal; also after a failure or
    Ctrl-C) or the arguments the launcher resumes with (``_resume_args``)."""
    home, cwd = home or os.path.expanduser("~"), cwd or os.getcwd()
    folder, entered = os.path.join(home, ".claude", "projects", sanitize(cwd)), False
    try:
        with steps(), alone(home, folder):
            entered = True
            return _start(folder, cwd, home, claude_bin, env)
    except KeyboardInterrupt:
        if not entered and Path(_lock_file(home)).read_text() == folder:
            _say("airuleset: tento rozhovor práve zmenšuje iné okno. Otvorte ho znova, keď skončí.")
            sys.exit(BUSY_RC)
        return ""
    except Refused as exc:
        if ": in live use" not in str(exc):         # open in another window is nothing to report
            _say("airuleset: súbor tohto rozhovoru sa nedá zmenšiť (%s)" % str(exc).split(": ", 1)[-1][:300])
        return ""
    except OSError:
        return ""


def _start(folder, cwd, home, claude_bin, env):
    notes = os.path.join(home, ".claude", "airuleset-session-shrink.json")   # {session: size after its last try}
    path = _newest_window(folder)
    if not path:
        return ""
    size = os.path.getsize(path)
    if os.path.exists(path + GOAL_NOTE):
        args = _resume_args(path, home, cwd)
        if "/goal " in args or size < START_MIN_BYTES or os.path.exists(path + GOAL_NOTE):     # still owed
            return args
    tried = {}
    with contextlib.suppress(FileNotFoundError, ValueError), open(notes) as fh:
        tried = json.load(fh)
    floor = max(START_MIN_BYTES, tried.get(session_id(path), -REGROWN_BYTES) + REGROWN_BYTES)
    if size < floor or _stopped(home, cwd, path):
        return ""
    from watchdog.usage import used_up          # not at every start: the package takes its time
    if used_up(os.path.join(home, ".claude"), time.time()):
        raise Limited("%s: the limit of this account is used up" % path)
    check(path, home=home, min_idle_min=0, drop_goal=True)
    _say("airuleset: súbor tohto rozhovoru má %d MB, zmenšujem ho. Trvá to asi %d min, rozhovor aj "
         "cieľ ostávajú. Ctrl-C = otvoriť hneď, bez zmenšenia." % (size // MIB, 1 + size // (700 * MIB)))
    with waiting():
        goal = goal_active(path)
    if goal == "":                      # active, but its text cannot be read: it could not be given back
        _note(notes, tried, path)
        return ""
    before, beside, args, why, limit = _stamp(path), set(_siblings(path, ".shrink-")), "", "", False
    try:
        with open(path + GOAL_NOTE, "w") as fh:
            fh.write(goal or "")
        res = _shrink(path, home=home, claude_bin=claude_bin, env=env, min_idle_min=0,
                      min_bytes=floor, drop_goal=True, timeout=START_TIMEOUT_S)
        _say("airuleset: hotovo, %d → %d MB" % (res["before"] // MIB, res["after"] // MIB))
    except (OSError, Refused, KeyboardInterrupt) as exc:
        limit = isinstance(exc, Limited)                            # it ends by itself: no try to count
        why = str(exc).split(": ", 1)[-1].split("; ")[0][:200]      # what follows is about the backup
        if not why or "stopped by hand" in why or "KeyboardInterrupt" in why:
            why = "Ctrl-C"
    if _stamp(path) == before:          # it is its own clean copy
        for n in set(_siblings(path, ".shrink-")) - beside:
            os.unlink(os.path.join(folder, n))
        _say("airuleset: súbor ostáva bez zmeny, rozhovor sa otvára (%s)" % why)
    else:
        args = _resume_args(path, home, cwd)
        if why:
            _say("airuleset: zmenšenie sa nedokončilo, rozhovor sa otvára (%s)" % why)
    if not limit:
        _note(notes, tried, path)
    return args


def _note(notes, tried, path):
    """How big it was after this try: it is tried again when it has grown."""
    tried[session_id(path)] = os.path.getsize(path)
    with contextlib.suppress(OSError):
        with open(notes + ".tmp", "w") as fh:
            json.dump(tried, fh)
        os.replace(notes + ".tmp", notes)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="airuleset session-shrink",
                                 description=__doc__.splitlines()[0])
    _add_options(ap)
    return _run(ap.parse_args(argv))


def _run(a):
    if a.start:
        sys.stdout.write(start())
        return 0
    me = getpass.getuser()
    home = os.path.expanduser("~")
    if a.account and a.account != me:
        print("session-shrink: --account %s must run AS that account (you are %s): "
              "sudo -u %s -H python3 ~/devel/airuleset/airuleset.py session-shrink --account %s"
              % (a.account, me, a.account, a.account), file=sys.stderr)
        return 2
    if a.path:
        paths = [a.path]
    elif a.account or a.over is not None:
        paths = candidates(home, int((a.over if a.over is not None else DEFAULT_OVER_MIB) * MIB))
    else:
        print("session-shrink: give a <path>, --account <you> or --over <MiB>", file=sys.stderr)
        return 2
    min_bytes = int(a.min_mib * MIB)
    rc = 0
    for path in paths:
        try:
            if a.apply and not a.dry_run:
                r = shrink(path, home=home, claude_bin=a.claude_bin,
                           min_idle_min=a.min_idle_min, min_bytes=min_bytes,
                           drop_goal=a.drop_goal)
                if r["action"] == "skip":
                    print("%s: untouched (%s)" % (path, r["reason"]))
                else:
                    print("%s: shrunk %d -> %d bytes by Claude Code's compactor; backup %s"
                          % (path, r["before"], r["after"], r["backup"]))
            else:
                st, cwd = check(path, home=home, min_idle_min=a.min_idle_min,
                                drop_goal=a.drop_goal)
                if st.st_size < min_bytes:
                    print("%s: untouched (%d bytes, under the %d-byte floor)"
                          % (path, st.st_size, min_bytes))
                else:
                    print("%s: would run (cd %s && %s=1 %s --resume %s -p … <<< /compact %s): "
                          "%d bytes, backup %s.shrink-<ts>.gz first; --apply to run"
                          % (path, cwd, GC_ENV, a.claude_bin, session_id(path),
                             " ".join(shlex.quote(x) for x in ISOLATION_ARGS), st.st_size,
                             path))
        except Refused as e:
            print("session-shrink: REFUSED %s" % e, file=sys.stderr)
            rc = 1
        except OSError as e:
            print("session-shrink: %s: %s" % (path, e), file=sys.stderr)
            rc = 1
    if not paths:
        print("session-shrink: no session transcript over the size floor")
    return rc


def _add_options(p):
    p.add_argument("path", nargs="?", help="one session <id>.jsonl")
    p.add_argument("--start", action="store_true", help=argparse.SUPPRESS)   # the launcher's call
    p.add_argument("--account", help="this account's own sessions (must run as it)")
    p.add_argument("--over", type=float, default=None, metavar="MiB",
                   help="sessions at least this big (default %d with --account)" % DEFAULT_OVER_MIB)
    p.add_argument("--apply", action="store_true", help="run it (default: dry-run)")
    p.add_argument("--dry-run", dest="dry_run", action="store_true", help="never run (default)")
    p.add_argument("--min-idle-min", dest="min_idle_min", type=float,
                   default=DEFAULT_MIN_IDLE_MIN, help="refuse a file modified more recently")
    p.add_argument("--min-mib", dest="min_mib", type=_min_mib, default=DEFAULT_MIN_MIB,
                   help="size floor in MiB (default %d, never below %d)"
                   % (DEFAULT_MIN_MIB, NATIVE_MIN_BYTES // MIB))
    p.add_argument("--drop-goal", dest="drop_goal", action="store_true",
                   help="shrink even when the session's /goal is active (the goal is lost)")
    p.add_argument("--claude-bin", dest="claude_bin", default="claude", help=argparse.SUPPRESS)


def _min_mib(text):
    try:
        v = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError("not a number: %r" % text) from None
    if v < NATIVE_MIN_BYTES / MIB:
        raise argparse.ArgumentTypeError("--min-mib %s is below %d MiB (Claude Code's own "
                                         "floor)" % (text, NATIVE_MIN_BYTES // MIB))
    return v


def cmd_session_shrink(args):
    return _run(args)


def register_parser(sub):
    _add_options(sub.add_parser(
        "session-shrink", help="run Claude Code's own transcript compactor on an idle session (#1395)"))


if __name__ == "__main__":
    sys.exit(main())
