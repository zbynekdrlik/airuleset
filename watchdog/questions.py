"""The questions of sessions and who answered them: the prune job (`prune_answered_questions`),
the readers of a transcript's last human prompt and last real turn, and the two helpers for a
session of another unix user in a window of ours (`_foreign_user`, `_foreign_session_info`).

Names of the package are reached as `watchdog.<name>` at call time, so a test that patches
them on the package is seen here too.
"""
import json
import re
from pathlib import Path

import watchdog
from question_attribution import is_notice
from watchdog import PROJECTS_DIR


def _foreign_user(cwd):
    """Unix user owning `cwd` when it lives under ANOTHER user's /home — the
    generic sudo-hosted stream shape (a claude pane launched via `sudo su -
    <user>` inside a DIFFERENT user's tmux, so that user's own watchdog has
    no tmux server to see it from). Historical worked example: montalu ran
    this way inside newlevel's tmux on dev1 until the 2026-07-24 subdev
    migration (#33) gave it its own tmux — no live pane currently matches
    (#34). Kept generic + tested for the next shared-tmux stream that needs
    it, not deleted. None for the current user's own paths and non-home
    paths."""
    import getpass
    m = re.match(r"/home/([a-z0-9_-]+)/", str(cwd) + "/")
    if not m:
        return None
    user = m.group(1)
    try:
        return None if user == getpass.getuser() else user
    except Exception:
        return None


def _foreign_session_info(user, cwd):
    """(session_id, transcript_mtime) of the FOREIGN user's newest transcript
    for `cwd` (`sudo -n`) — binds a sudo-hosted pane to its session for jobs
    7 + 10. None on any failure (no passwordless sudo / no transcript)."""
    import subprocess
    script = (
        "import glob,os\n"
        "d=os.path.expanduser('~/.claude/projects/'+"
        "''.join('-' if c in '/._' else c for c in %r))\n"
        "fs=sorted(glob.glob(d+'/*.jsonl'),key=os.path.getmtime)\n"
        "if fs: print(os.path.basename(fs[-1])[:-6], os.path.getmtime(fs[-1]))\n"
        % str(cwd))
    try:
        p = subprocess.run(["sudo", "-n", "-u", user, "python3", "-c", script],
                           capture_output=True, text=True, timeout=10)
        parts = (p.stdout or "").split()
        if p.returncode == 0 and len(parts) == 2:
            return parts[0], float(parts[1])
        return None
    except Exception:
        return None            # fail-safe: no passwordless sudo / no transcript


def _last_human_prompt_ts(tpath, tail_bytes=2_000_000, extra_human_prefixes=(), typed=False):
    """Epoch of the newest prompt the USER wrote in the transcript tail, or None.
    Machine-typed prompts, tool results, meta entries and a /compact summary
    don't count (`_is_genuine_human_prompt`).

    `extra_human_prefixes`: entries of `_MACHINE_PROMPT_PREFIXES` that this call
    counts as human. A relayed Discord answer matters to a caller that asks "is
    the user engaged right now" (`_compact_recent_human_activity`), not to one
    that asks "was this typed here" (the default).

    `typed` (#1511): the moment the prompt was TYPED: the `enqueue` row of one
    typed during a turn; a queued prompt without that row does not count."""
    from datetime import datetime
    try:
        with open(tpath, "rb") as f:
            try:
                f.seek(-tail_bytes, 2)
            except OSError:
                f.seek(0)
            raw = f.read()
    except OSError:
        return None
    best, enqueued = None, {}
    for ln in raw.splitlines():
        try:
            e = json.loads(ln)
        except Exception:
            continue
        if typed and isinstance(e, dict) and e.get("operation") == "enqueue":
            enqueued[str(e.get("content") or "").strip()] = e.get("timestamp")
        if not _is_genuine_human_prompt(e, extra_human_prefixes):
            continue
        stamp = e.get("timestamp")
        if typed and e.get("type") == "user":
            c = e["message"]["content"]
            if isinstance(c, list):
                c = " ".join(b.get("text", "") for b in c if isinstance(b, dict) and b.get("type") == "text")
            if c.startswith((INTERRUPT_PREFIX, "<bash-")):      # Esc and `! command` answer nothing
                continue
            queued = None if e.get("promptSource") == "typed" else enqueued.pop(c.strip(), None)
            if queued is None and e.get("promptSource") == "queued":
                continue
            stamp = queued or stamp
        try:
            ep = datetime.fromisoformat(str(stamp).replace("Z", "+00:00")).timestamp()
        except Exception:
            continue
        if best is None or ep > best:
            best = ep
    return best


# #522 -- a Discord-relayed answer IS a genuine user answer (the human answered,
# just via the phone), so for the "did the user actually answer" question it
# counts as human -- mirrors `compact._COMPACT_DISCORD_ANSWER_PREFIXES` /
# `_compact_recent_human_activity`'s own `extra_human_prefixes` choice. This is
# the OPPOSITE of `_goal_autoarm_recent_human_activity`'s stricter "typed
# DIRECTLY at the terminal" question (which deliberately excludes them).
from machine_prompts import DISCORD_ANSWER_PREFIXES as _DISCORD_ANSWER_PREFIXES, INTERRUPT_PREFIX  # noqa: E402,E501 (#1379)


def _is_genuine_human_prompt(entry, extra_human_prefixes=_DISCORD_ANSWER_PREFIXES):
    """#522 -- per-ENTRY sibling of `_last_human_prompt_ts`'s own inner filter:
    True iff `entry` is a genuinely-HUMAN user answer (direct terminal typing OR
    a Discord relay by default), NOT a machine injection. A `/goal` re-poke, a
    bare `continue`, a `<task-notification>`, a bounce/backstop/park nudge, a
    `/goal ` echo, a Stop-hook rejection, a `/compact` continuation summary, an
    isMeta / isCompactSummary / tool_result `user` entry are all transparent
    (return False) -- the #491/#366 causal discipline that keeps a goal re-poke
    from ever reading as "the user answered". Reuses the SAME
    `watchdog._MACHINE_PROMPT_*` constants as `_last_human_prompt_ts`, so a new
    machine prefix added there applies here too (no divergent copy). NEVER raises.

    `extra_human_prefixes` names entries in `_MACHINE_PROMPT_PREFIXES` to treat
    as HUMAN for THIS call -- default the two Discord-answer prefixes (a phone
    answer breaks a repoke streak just as a typed one does), exactly the choice
    `_compact_recent_human_activity` makes."""
    if not isinstance(entry, dict) or entry.get("isMeta"):
        return False
    att = entry.get("attachment") if entry.get("type") == "attachment" else None
    if isinstance(att, dict):
        # #1410: a prompt typed while a turn runs is a queued_command
        # attachment, never a `user` record; only a human origin counts
        # (task notifications and peer messages are queued too).
        origin = att.get("origin")
        if (att.get("type") != "queued_command" or not isinstance(origin, dict)
                or origin.get("kind") != "human"):
            return False
        c = att.get("prompt")
    elif entry.get("type") != "user" or entry.get("isCompactSummary"):
        return False
    else:
        c = entry["message"].get("content") if isinstance(entry.get("message"), dict) else None
    if isinstance(c, str):
        text = c
    elif isinstance(c, list):
        if any(isinstance(b, dict) and b.get("type") == "tool_result" for b in c):
            return False
        text = " ".join(b.get("text") or "" for b in c
                        if isinstance(b, dict) and b.get("type") == "text")
    else:
        return False
    t = text.strip()
    if not t:
        return False
    machine_prefixes = (watchdog._MACHINE_PROMPT_PREFIXES if not extra_human_prefixes
                        else tuple(p for p in watchdog._MACHINE_PROMPT_PREFIXES
                                   if p not in extra_human_prefixes))
    if (t in watchdog._MACHINE_PROMPT_EXACT
            or any(t.startswith(p) for p in machine_prefixes)
            or t.startswith(watchdog._COMPACT_CONTINUATION_PREFIX)):
        return False
    return True


def _last_real_turn_ts(tpath, tail_bytes=2_000_000):
    """Epoch of the newest transcript entry whose top-level `type` is
    `user` or `assistant` — a genuine conversational turn, never a
    bookkeeping write. Job 10's own idle-clock fix, watchdog issue #177:
    Claude Code appends several NON-TURN entry types to the SAME transcript
    file (`mode`, `permission-mode`, `bridge-session`, `pr-link`,
    `last-prompt`, and even a bare mtime touch with no new line at all —
    all live-observed on the incident this fixes) that bump the transcript
    FILE's own mtime with ZERO real progress. A consumer reading that raw
    mtime as "how long has this session been idle" — `prompt_wedge_check`'s
    own `now - tmtime < PWEDGE_MIN_IDLE_S` gate is exactly this — never
    accumulates toward its threshold and never fires: live-reproduced, the
    transcript's own LINE COUNT was identical across two checks minutes
    apart while the file's mtime kept moving anyway.

    Filtering to `user`/`assistant` mirrors `_last_human_prompt_ts`'s own
    top-level-content discipline (never a nested `tool_result` quoting
    ANOTHER session's transcript), but deliberately does NOT additionally
    require human-typed content: an assistant turn, a machine-typed prompt,
    or a tool_result-carrying `user` entry are all genuine session activity
    for THIS purpose (job 10 asks "has anything real happened", not "did
    the human type something" — `_last_human_prompt_ts` exists for the
    latter, a different question with a different caller). `user`/
    `assistant` is the closed, structurally-guaranteed pair every other
    turn-boundary reader in this file already keys on (`transcript_last_
    marker`, `scan_goal_markers`) — never widened to an open-ended allow-
    list of "meaningful" bookkeeping types, which would need to track every
    new entry kind CC's transcript format ever grows.

    Returns None on any read failure or an entirely-untyped tail — never
    asserts staleness from an unmeasurable read; the caller falls back to
    the raw file mtime it already has (never worse than the pre-#177
    behavior)."""
    from datetime import datetime
    try:
        with open(tpath, "rb") as f:
            try:
                f.seek(-tail_bytes, 2)
            except OSError:
                f.seek(0)
            raw = f.read()
    except OSError:
        return None
    best = None
    for ln in raw.splitlines():
        try:
            e = json.loads(ln)
        except Exception:
            continue
        if not isinstance(e, dict) or e.get("type") not in watchdog._REAL_TURN_TYPES:
            continue
        try:
            ep = datetime.fromisoformat(
                str(e.get("timestamp")).replace("Z", "+00:00")).timestamp()
        except Exception:
            continue
        if best is None or ep > best:
            best = ep
    return best


def _transcript_for_session(projects_dir, sid, cwd):
    """Path of the session's transcript, or None. The cwd-encoded dir is only
    a HINT: the ❓ hook records the session's CURRENT dir while CC keys the
    transcript dir by the LAUNCH dir (montalu ran at …/odoo but asked from
    …/odoo/odoo-slovnormal, 2026-07-22) — the session id is unique across the
    projects tree, so a miss falls back to a SID glob."""
    p = Path(projects_dir) / watchdog.encode_project_dir(cwd) / (sid + ".jsonl")
    if p.is_file():
        return p
    try:
        hits = list(Path(projects_dir).glob("*/" + sid + ".jsonl"))
    except OSError:
        return None
    if not hits:
        return None
    try:
        return max(hits, key=lambda h: h.stat().st_mtime)
    except OSError:
        return hits[0]


def prune_answered_questions(now, projects_dir=PROJECTS_DIR, dry_run=False):
    """Take a question out of the map once a person typed in the session that asked it, after it
    was asked (#1511): that is the only sign of an answer. A notice of an unattended tool has no
    conversation; who wrote it takes it back."""
    from cli_switch import typed_at
    from notify import drop_question, load_questions
    logs = []
    for key, rec in load_questions().items():
        if not isinstance(rec, dict) or is_notice(rec):
            continue
        sid, cwd = str(rec.get("session") or ""), str(rec.get("cwd") or "")
        if not sid or not cwd:
            continue
        tpath = watchdog._transcript_for_session(projects_dir, sid, cwd)
        typed = watchdog._last_human_prompt_ts(tpath, typed=True) if tpath else 0
        typed = max(typed or 0, typed_at(Path(projects_dir).parent.parent, sid, cwd, claude=tpath is None))
        if typed and typed > (rec.get("ts") or 0):
            if not dry_run:
                drop_question(key, only=rec)      # not what the session asked since
            logs.append("question answered in-session — pruned %s [%s]" % (key[-6:], watchdog.project_label(cwd)))
    return logs
