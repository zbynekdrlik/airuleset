"""cli_close_released.py — close owed C rows on a stream box (#1428).

C = the fix is on main AND live on every declared instance (#1141 ruling 2:
owed, counted in `--count`). On odoo-erp the delivering stream closes such a
ticket itself with an evidence comment (#756). Nothing did, so stream loops
idled in `stream-wait` while C grew (david3 C 25, owner 3.12.2026).

`close-released [--apply]` lists the C bucket (`slice-quals --list-owed`, the
same `cli_ticket_route` route `--count` uses), builds the evidence from the
ticket-facts cache (each configured instance's PROD and main version), asks
the existing close guard (`hooks/block-fork-no-merge-issue-close.sh`, run on
the would-be command) and only then closes. No readable evidence or a guard
refusal = no close, reported. `stream-wait` calls it before its idle gate.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent
GUARD = REPO / "hooks" / "block-fork-no-merge-issue-close.sh"
MAX_PER_RUN = 10              # bounds one stream-wait launch (review 🟡4)
REFUSAL_TTL_S = 24 * 3600     # a guard refusal is not re-asked for a day
FACTS_MAX_AGE_S = 3600        # evidence must be as fresh as the C decision's facts
_OPEN_BOX = re.compile(r"^[ \t>]*[-*] \[ \]")   # a task line, also inside a > quote
_FENCE_OPEN = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_COMMENT = re.compile(r"<!--.*?-->", re.S)   # issue-template hints
_EPIC = re.compile(r"\s*epic\b", re.I)


def parse_owed(text):
    """`[(number, title)]` from `slice-quals --list-owed` output."""
    out = []
    for line in (text or "").splitlines():
        num, _sep, title = line.partition("\t")
        if num.strip().isdecimal():
            out.append((int(num), title.strip()))
    return out


def evidence(facts, now=None):
    """The evidence sentence from a ticket-facts cache dict (the shape
    `cli_ticket_facts.refresh` writes: `deploy.decl.instances`), or None when
    the facts are stale or no configured instance has a readable PROD version
    (no proof = no close)."""
    now = time.time() if now is None else now
    if not isinstance(facts, dict):
        return None
    deploy = facts.get("deploy")
    decl = deploy.get("decl") if isinstance(deploy, dict) else None
    for stamp in (facts.get("ts"), (deploy or {}).get("ts") if isinstance(deploy, dict) else None):
        if not isinstance(stamp, (int, float)) or not -60 <= now - stamp <= FACTS_MAX_AGE_S:
            return None
    rows = [i for i in (decl or {}).get("instances") or []
            if isinstance(i, dict) and i.get("configured", True)]
    if not rows or not all(i.get("prod_version") for i in rows):
        return None
    parts = ["%s: PROD %s (main %s)" % (i.get("instance") or i.get("name") or "?", i["prod_version"],
                                         i.get("main_version") or "?") for i in rows]
    return ("Released and live — closed by the stream box (airuleset #1428, odoo-erp #756): "
            "the fix is on main and every declared instance runs a release that contains it. "
            + "; ".join(parts) + ".")


def _has_open_box(body):
    """An open `- [ ]` line outside HTML comments and fenced code blocks."""
    return any(True for _ in open_box_lines(body))


def open_box_lines(body):
    """Each open `- [ ]` line outside HTML comments and fenced code blocks
    (CommonMark fences: ``` or ~~~, closed by the same char, at least as long,
    no info string; a backtick opener with a backtick in its info string is
    inline code, not a fence). The #1435 rot worksheet reads the same lines."""
    fence = None
    for line in _COMMENT.sub("", body).splitlines():
        if fence:
            stripped = line.strip()
            if stripped and set(stripped) == {fence[0]} and len(stripped) >= len(fence):
                fence = None
            continue
        m = _FENCE_OPEN.match(line)
        if m and not (m.group(1)[0] == "`" and "`" in m.group(2)):
            fence = m.group(1)
            continue
        if _OPEN_BOX.match(line):
            yield line


def keep_reason(title, body):
    """Why an owed row must stay open despite C, or None (review 🔴3): an epic
    reads C after its first slice ships, and an open checklist line is work."""
    if _EPIC.match(title or ""):
        return "epic"
    if _has_open_box(body or ""):
        return "open checklist line"
    return None


def _default_gh(argv):
    return subprocess.run(["gh", *argv], capture_output=True, text=True, timeout=60)


def _default_guard(command):
    """Exit code of the close guard for `command`; only 0 allows. The hook
    exits 0 when jq is missing (fail-open for a PreToolUse hook), so a box
    without jq or gh refuses here (review 🔴2)."""
    if not (shutil.which("jq") and shutil.which("gh")):
        return 2
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})
    try:
        r = subprocess.run(["bash", str(GUARD)], input=payload, capture_output=True,
                           text=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return 2
    return r.returncode


def _default_issue(number, slug):
    r = _default_gh(["issue", "view", str(number), "-R", slug, "--json", "title,body"])
    if r.returncode != 0:
        return None
    try:
        d = json.loads(r.stdout)
    except ValueError:
        return None
    return d.get("title") or "", d.get("body") or ""


def close_owed(owed, facts, slug, *, apply=False, gh_fn=None, guard_fn=None,
               issue_fn=None, state=None, now=None):
    """Close each `(number, title)` in `owed`, at most MAX_PER_RUN per call.
    `state` maps a refused number to its refusal time (not re-asked for a day).
    Returns `{"closed", "refused", "failed", "would", "no_evidence", "kept",
    "closeout", "skipped"}` number lists; `closeout` = live fix with open
    checklist lines, the stream's own close-out work."""
    now = time.time() if now is None else now
    gh_fn = gh_fn or _default_gh
    guard_fn = guard_fn or _default_guard
    issue_fn = issue_fn or (lambda n: _default_issue(n, slug))
    state = {} if state is None else state
    out = {k: [] for k in ("closed", "refused", "failed", "would", "no_evidence",
                           "kept", "closeout", "skipped")}
    body = evidence(facts, now)
    for number, _title in owed:
        if body is None or not slug:
            out["no_evidence"].append(number)
            continue
        if now - state.get(str(number), -REFUSAL_TTL_S - 1) < REFUSAL_TTL_S:
            out["skipped"].append(number)
            continue
        if not apply:
            out["would"].append(number)
            continue
        if len(out["closed"]) >= MAX_PER_RUN:
            out["skipped"].append(number)
            continue
        meta = issue_fn(number)
        why = "unreadable" if meta is None else keep_reason(*meta)
        if why == "open checklist line":   # live fix, unticked close-out steps: stream work
            out["closeout"].append(number)
            continue
        if why:
            out["kept"].append(number)
            continue
        if guard_fn("gh issue close %d -R %s -c \"evidence\"" % (number, slug)) != 0:
            out["refused"].append(number)
            state[str(number)] = now
            continue
        r = gh_fn(["issue", "close", str(number), "-R", slug, "-c", body])
        (out["closed"] if r.returncode == 0 else out["failed"]).append(number)
    return out


def owed_rows(root):
    """The C rows this box owes, via `--list-owed`: `core-quals` on a
    full-authority box (gk, #1435: the slice listing is empty there),
    `slice-quals` on a stream box."""
    cli = [sys.executable, str(REPO / "airuleset.py")]
    try:
        auth = subprocess.run(cli + ["authority"], cwd=root, capture_output=True,
                              text=True, timeout=60)
        level = (auth.stdout or "").strip() if auth.returncode == 0 else ""
        if not level:   # never guess the listing: a wrong one owes the wrong rows
            print("close-released: authority unreadable (rc %s), nothing owed"
                  % auth.returncode, file=sys.stderr)
            return []
        quals = "core-quals" if level == "full" else "slice-quals"
        r = subprocess.run(cli + [quals, "--list-owed"], cwd=root, capture_output=True,
                           text=True, timeout=180)
    except (OSError, subprocess.SubprocessError) as exc:
        print("close-released: owed listing failed: %s" % type(exc).__name__, file=sys.stderr)
        return []
    return parse_owed(r.stdout) if r.returncode == 0 else []


def _facts(root):
    import cli_ticket_facts
    try:
        data = json.loads(cli_ticket_facts.cache_path(root).read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _slug(root):
    from gates import ghread
    return ghread.canonical_slug(root)


def _state_path(root):
    import statusbar
    return Path.home() / ".claude" / "close-released" / ("%s.json" % statusbar.cwd_key(root))


def _load_state(path):
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save_state(path, state):
    try:   # airuleset:script-ok best-effort: a lost state only re-asks the guard
        path.parent.mkdir(parents=True, exist_ok=True)
        import tempfile   # a unique tmp: stream-wait and Job 56 may both save (#1435)
        fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
        try:
            with os.fdopen(fd, "w") as fh:
                fh.write(json.dumps(state))
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
    except OSError:
        pass


def run_for(root, apply):
    """List + close for the repo at `root` -> (result dict, report lines)."""
    owed = owed_rows(root)
    if not owed:
        return {}, []
    path = _state_path(root)
    state = _load_state(path)
    res = close_owed(owed, _facts(root), _slug(root), apply=apply, state=state)
    if apply:
        _save_state(path, state)
    titles = dict(owed)
    lines = []
    for key, verb in (("closed", "closed"), ("would", "would close"),
                      ("refused", "close guard refused (not re-asked for 24 h)"),
                      ("failed", "gh close failed"),
                      ("no_evidence", "kept (no fresh PROD evidence)"),
                      ("kept", "kept (epic, or the ticket could not be read)"),
                      ("closeout", "CLOSE-OUT OWED: the fix is live but checklist lines are open "
                                   "— do or verify each, tick it with evidence, then close"),
                      ("skipped", "left for the next run")):
        for n in res.get(key, []):
            lines.append("#%d %s — %s" % (n, verb, titles.get(n, "")))
    return res, lines


def cmd_close_released(args):
    import airuleset
    root = airuleset._repo_root() or os.getcwd()
    if getattr(args, "rot", False) is True:   # #1435: the rot worksheet, read-only
        import cli_ticket_rot
        print("\n".join(cli_ticket_rot.worksheet(
            root, _slug(root), lambda a: _default_gh(a).stdout)))
        return 0
    if getattr(args, "skips", False) is not True:
        _res, lines = run_for(root, apply=getattr(args, "apply", False) is True)
        print("\n".join(lines) if lines else "close-released: no owed (C) rows")
    back = __import__("cli_deferred_return").run(_slug(root), apply=getattr(args, "apply", False) is True)   # #1427
    print("\n".join(back) or "deferred-return: nothing due")
    return int(any(ln.startswith("deferred-return:") or "FAILED" in ln or "not read" in ln for ln in back))


def register_parser(sub):
    p = sub.add_parser(
        "close-released",
        help="#1428: close this stream box's owed C rows (fix on main and live) "
             "with an evidence comment, after the close guard; dry run unless --apply")
    p.add_argument("--apply", action="store_true", help="really close (default: list)")
    p.add_argument("--skips", action="store_true",
                   help="#1522: close nothing, only give back the skipped tickets whose date came or that have no word of the owner")
    p.add_argument("--rot", action="store_true",
                   help="#1435: list the ROT rows (live fix, open lines idle > 2 days) "
                        "with every open line and its disposition hint; read-only")
