"""Overview of the paid AI keys (#1578): who has which, what it spends, how long the credit lasts.

One key per project and place; OpenRouter does the accounting, this only reads it with the
management key, which lies on the controller alone and cannot pay for a model request.
What a call was for is logged by the project itself.

    python3 cli_ai_keys.py                         # every key, its month, its limit, the credit left
    python3 cli_ai_keys.py spend [--days 30] [--by api_key_id,model] [--key HASH]
    python3 cli_ai_keys.py where [--ticket]        # does a key lie outside its project?
    python3 cli_ai_keys.py mint NAME --workspace W --limit USD (--secret OWNER/REPO:NAME | --to USER@HOST:FILE)
"""
import argparse
import datetime as dt
import json
import os
import shlex
import subprocess
import sys
import urllib.error
import urllib.request

API = "https://openrouter.ai/api/v1"
KEY_FILE = "~/.secrets/openrouter-management"
PUSH_KEY = "~/.secrets/airuleset_push_ed25519"
PLACES = "~/.claude/ai-keys.json"      # private: {fingerprint: {"who": project, "where": ["box:/path prefix", …]}}
PAGE = 100          # keys in one answer of OpenRouter
WARN_DAYS = 7


def router(path, body=None, method=None):
    """One request to OpenRouter's management API; the answer as Python data."""
    with open(os.path.expanduser(KEY_FILE)) as fh:
        key = fh.read().strip()
    request = urllib.request.Request(
        API + path, data=None if body is None else json.dumps(body).encode(), method=method,
        headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=30) as answer:
            return json.load(answer)
    except urllib.error.HTTPError as e:
        raise RuntimeError("OpenRouter %s: %s %s" % (path, e.code, e.read(300).decode("utf-8", "replace"))) from e


def workspaces(ask):
    """Name → id. A key belongs to one workspace and is listed only there."""
    return {w["name"]: w["id"] for w in ask("/workspaces")["data"]}


def keys(ask):
    """All keys of all workspaces, disabled ones too."""
    out = []
    for name, wid in workspaces(ask).items():
        page, start = None, 0
        while page is None or len(page) == PAGE:
            page = ask("/keys?include_disabled=true&workspace_id=%s&offset=%d" % (wid, start))["data"]
            out += [dict(k, workspace=name) for k in page]
            start += len(page)
    return out


def mint(ask, name, workspace, limit, deliver):
    """Make a key with a monthly limit and hand its value to ``deliver`` alone; one that does not arrive is deleted."""
    known = workspaces(ask)
    if workspace not in known:
        raise RuntimeError("no workspace %r, there are: %s" % (workspace, ", ".join(known)))
    if any(k["name"] == name for k in keys(ask)):
        raise RuntimeError("a key named %r exists" % name)
    new = ask("/keys", {"name": name, "workspace_id": known[workspace], "limit": limit, "limit_reset": "monthly"})
    try:
        deliver(new["key"])
    except BaseException:
        ask("/keys/" + new["data"]["hash"], method="DELETE")
        raise
    return "%s: made, %.2f USD a month, fingerprint %s" % (name, limit, new["data"]["hash"][:8])


def to_secret(target):
    """Deliver into a GitHub secret, ``owner/repo:NAME``."""
    repo, _, name = target.partition(":")
    return lambda value: subprocess.run(["gh", "secret", "set", name, "-R", repo], input=value, text=True, check=True)


def to_file(target):
    """Deliver into a new file (mode 600) of another account, ``user@host:path``; an existing file stays as it is."""
    host, _, path = target.partition(":")
    command = "set -Ceu; umask 077; cat > " + (path if path.startswith("~/") else shlex.quote(path))
    ssh = ["ssh", "-i", os.path.expanduser(PUSH_KEY), "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", host, command]
    return lambda value: subprocess.run(ssh, input=value + "\n", text=True, check=True)


def credit(ask):
    """(bought, left) in USD."""
    d = ask("/credits")["data"]
    return d["total_credits"], d["total_credits"] - d["total_usage"]


def spend(ask, by, days, now, only=None):
    """Rows of spend and requests grouped by ``by`` over ``days`` whole days up to ``now``."""
    start = (now - dt.timedelta(days=days)).replace(hour=0, minute=0, second=0, microsecond=0)
    body = {"metrics": ["total_usage", "request_count"], "dimensions": [d for d in by if d != "date"],
            "order_by": {"field": "total_usage", "direction": "desc"}, "limit": 5000,
            "time_range": {"start": start.strftime("%Y-%m-%dT%H:%M:%SZ"), "end": now.strftime("%Y-%m-%dT%H:%M:%SZ")}}
    if "date" in by:
        body["granularity"] = "day"
    if only:
        body["filters"] = [{"field": "api_key_id", "operator": "eq", "value": only}]
    data = ask("/analytics/query", body)["data"]
    if data["metadata"].get("truncated"):
        raise RuntimeError("OpenRouter's answer is truncated, the sum would be too small: ask for fewer days")
    return [dict(r, total_usage=float(r["total_usage"] or 0), request_count=int(r["request_count"] or 0)) for r in data["data"]]


def warning(left, last_week):
    """What to tell the owner about the credit, or None while it lasts ``WARN_DAYS`` at the week's rate."""
    if left <= 0:
        return "the OpenRouter credit is empty, every AI function that uses it has stopped"
    if last_week <= 0 or left / (last_week / 7) >= WARN_DAYS:
        return None
    days = int(left / (last_week / 7))
    return "the OpenRouter credit (%.2f USD) lasts %s" % (left, "less than a day" if days < 1 else "about %d day%s" % (days, "s"[:days > 1]))


# Runs as root on a box and prints "<first 8 hex digits of the key's SHA-256> <file>" per find, never a key.
# simap1 is paused by the owner; the other names are build output, caches and conversations.
SEARCH = r'''
import hashlib, os, re, sys
KEY = re.compile(rb"sk-or-v1-[0-9a-f]{64}")
SKIP = {"simap1", "target", "node_modules", ".git", "venv", ".venv", "site-packages", ".cargo", ".rustup", "dist", "__pycache__",
        "projects", "file-history", "claude-code-transcripts", "vms", "images", "pkg", "_work", "shell-snapshots", ".cache", "datasets"}
CODE = (".rs", ".ts", ".js", ".wasm", ".png", ".jpg", ".so", ".html", ".css", ".po", ".xml", ".lock")
for root in sys.argv[1:] or ["/home", "/root", "/etc", "/opt", "/srv", "/var/lib"]:
    for folder, dirs, files in os.walk(root):
        dirs[:] = [] if folder.count("/") > 9 else [d for d in dirs if d not in SKIP]
        for name in files:
            path = os.path.join(folder, name)
            try:
                if name.endswith(CODE) or os.path.islink(path) or not os.path.isfile(path) or not 70 <= os.path.getsize(path) <= 3000000:
                    continue
                with open(path, "rb") as fh:
                    data = fh.read()
            except OSError:
                continue
            for key in sorted(set(KEY.findall(data))):
                print(hashlib.sha256(key).hexdigest()[:8], path)
'''


def search(hosts, run=subprocess.run):
    """[(box, fingerprint, file)] of the OpenRouter keys on the controller and ``hosts``; a silent box is an error."""
    gentle = "nice -n 15 ionice -c3 python3 -"
    jobs = [("controller", ["sudo", "-n"] + gentle.split())]
    for h in hosts:
        jobs.append((h["name"], ["ssh", "-i", os.path.expanduser(h["identity"]), "-o", "BatchMode=yes", "-o", "ConnectTimeout=15",
                                 "%s@%s" % (h.get("admin_user", "root"), h["host"]), ("sudo -n " if h.get("sudo") else "") + gentle]))
    found = []
    for box, argv in jobs[1:] + jobs[:1]:
        r = run(argv, input=SEARCH, capture_output=True, text=True, timeout=1800)
        if r.returncode != 0:
            raise RuntimeError("%s was not searched: rc=%s %s" % (box, r.returncode, (r.stderr or "")[-200:]))
        found += [(box, *line.split(" ", 1)) for line in r.stdout.splitlines()]
    return found


def misplaced(found, known):
    """[(whose, fingerprint, box, file)] of the finds outside the places ``known`` allows; an unregistered key has none."""
    out = []
    for box, fingerprint, path in found:
        entry = known.get(fingerprint, {"who": "unknown", "where": []})
        if not any((box + ":" + path).startswith(place) for place in entry["where"]):
            out.append((entry["who"], fingerprint, box, path))
    return out


def file_once(gh, title, body, label=None):
    """Create the airuleset ticket ``title`` unless it is open already."""
    from watchdog import disk_guard_exhausted as tickets
    number, listed = tickets._open_ticket(gh, title)
    if not listed:
        raise RuntimeError("gh issue list failed, %r is not filed" % title)
    if number:
        return "#%s is open already" % number
    rc, out = gh(["issue", "create", "-R", tickets.REPO, "--title", title, "--body", body] + (["--label", label] if label else []))
    if rc != 0:
        raise RuntimeError("gh issue create failed: %s" % out[-200:])
    return "filed " + out.strip()


def where(ticket):
    """Search all boxes and compare with the private list of allowed places; ``ticket`` files what is wrong."""
    import airuleset  # L-E: via the facade
    from watchdog import disk_guard_exhausted as tickets
    with open(os.path.expanduser(PLACES)) as fh:
        wrong = misplaced(search(airuleset.DISK_GUARD_ROOT_HOSTS), json.load(fh))
    for w in wrong:
        print("%s's key %s lies in %s:%s" % w)
    print("%d misplaced" % len(wrong))
    if wrong and ticket:      # public: whose key and on which box; the file stays in the unit's journal
        lines = sorted({"- [ ] %s's key %s on %s" % w[:3] for w in wrong})
        print(file_once(tickets.default_gh, "AI keys: a key lies outside its project", "\n".join(
            ["Found by the weekly search (#1578). The files: `python3 cli_ai_keys.py where` on the controller.", ""] + lines)))
    return 1 if wrong and not ticket else 0


def overview(ask):
    all_keys = sorted(keys(ask), key=lambda k: -k["usage"])
    bought, left = credit(ask)
    lines = ["%-18s %-18s %8s %8s  %s" % ("workspace", "key", "ever", "month", "limit")]
    for k in all_keys:
        limit = "no limit" if k.get("limit") is None else "%.2f %s" % (k["limit"], k.get("limit_reset") or "in all")
        lines.append("%-18s %-18s %8.2f %8.2f  %s%s" % (
            k["workspace"], k["name"], k["usage"], k.get("usage_monthly") or 0, limit, "  off" if k.get("disabled") else ""))
    lines.append("spent by deleted keys or the chat: %.2f USD" % (bought - left - sum(k["usage"] for k in all_keys)))
    lines.append("credit left: %.2f of %.2f USD" % (left, bought))
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd")
    sp = sub.add_parser("spend")
    sp.add_argument("--days", type=int, default=30)
    sp.add_argument("--by", default="api_key_id,model", help="date is a day")
    sp.add_argument("--key", help="only this key (its hash)")
    mt = sub.add_parser("mint")
    mt.add_argument("name")
    mt.add_argument("--workspace", required=True)
    mt.add_argument("--limit", type=float, required=True, help="USD a month")
    target = mt.add_mutually_exclusive_group(required=True)
    target.add_argument("--secret", help="GitHub secret, OWNER/REPO:NAME")
    target.add_argument("--to", help="new file of another account, USER@HOST:FILE")
    wh = sub.add_parser("where", help="search all boxes for a key outside its project")
    wh.add_argument("--ticket", action="store_true", help="file what is wrong")
    a = ap.parse_args(argv)
    if a.cmd == "where":
        return where(a.ticket)
    if a.cmd == "mint":
        print(mint(router, a.name, a.workspace, a.limit, to_secret(a.secret) if a.secret else to_file(a.to)))
        return 0
    if a.cmd != "spend":
        print(overview(router))
        return 0
    by = a.by.split(",")
    rows = spend(router, by, a.days, dt.datetime.now(dt.timezone.utc), a.key)
    for r in rows:
        print("%9.4f %6d  %s" % (r["total_usage"], r["request_count"], "  ".join(str(r.get("date__day" if d == "date" else d)) for d in by)))
    print("%9.4f %6d  together" % (sum(r["total_usage"] for r in rows), sum(r["request_count"] for r in rows)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
