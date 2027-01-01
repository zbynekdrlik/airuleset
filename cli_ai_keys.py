"""Overview of the paid AI keys (#1578): who has which, what it spends, how long the credit lasts, where the keys lie.

One key per project and place; OpenRouter does the accounting, this only reads it with the
management key, which lies on the controller alone and cannot pay for a model request.
What a call was for is logged by the project itself. Soniox counts per project of its own (the owner made them:
the two churches, slovnormal, his own things) and not per key: there each request carries whose it is in
``client_reference_id`` ("presenter snv study-audio"). The key of the organization reads the balance and makes keys.

    python3 cli_ai_keys.py                         # every OpenRouter key, its month, its limit, the credit left; Soniox by project and tag
    python3 cli_ai_keys.py spend [--days 30] [--by api_key_id,model]
    python3 cli_ai_keys.py where [--ticket]        # does a key of any AI service lie outside its project?
    python3 cli_ai_keys.py mint NAME (--workspace W --limit USD | --soniox PROJECT --can stt_rt:write,files:write)
                                     (--secret OWNER/REPO:NAME | --to USER@HOST:FILE | --to here:FILE) [--line NAME] [--replace]

``cli_ai_costs.py`` makes the owner's page of it.
"""
import argparse
import datetime as dt
import functools
import hashlib
import http.client
import json
import os
import re
import shlex
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

API = "https://openrouter.ai/api/v1"
KEY_FILE = "~/.secrets/openrouter-management"
PUSH_KEY = "~/.secrets/airuleset_push_ed25519"
SONIOX = "https://api.soniox.com/v1"
SONIOX_ORG_FILE = "~/.secrets/soniox-organization"
SONIOX_READ = "~/.secrets/soniox-usage.json"      # {id of a Soniox project: a key that reads its usage and can spend nothing}
PLACES = "~/.claude/ai-keys.json"      # private: {fingerprint: {"who": project, "where": ["box:/path prefix", …]}}
FOUND = "~/.claude/ai-keys-found.json"       # the finds of the last weekly search
FLOOR = 2.0       # USD
PAGE = 100          # keys in one answer of OpenRouter


def _bearer(key):
    if not re.fullmatch(r"[!-~]+", key):       # http.client would put the whole header into its error
        raise RuntimeError("the management key file is damaged, its content is not one word")
    return "Bearer " + key


def _request(service, url, key_file, path, body, method):
    """One request with a management key; the answer as Python data."""
    with open(os.path.expanduser(key_file), encoding="utf-8", errors="replace") as fh:
        key = fh.read().strip()
    request = urllib.request.Request(
        url + path, data=None if body is None else json.dumps(body).encode(), method=method,
        headers={"Authorization": _bearer(key), "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=15) as answer:
            text = answer.read()
            return json.loads(text) if text else {}
    except urllib.error.HTTPError as e:
        raise RuntimeError("%s %s: %s %s" % (service, path, e.code, e.read(300).decode("utf-8", "replace"))) from e


def router(path, body=None, method=None):
    return _request("OpenRouter", API, KEY_FILE, path, body, method)


def soniox_org(path, body=None, method=None):
    return _request("Soniox", SONIOX + "/organization", SONIOX_ORG_FILE, path, body, method)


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
    """Make a key with a monthly limit, hand its value to ``deliver`` alone, return its fingerprint.
    One that does not arrive is deleted."""
    known = workspaces(ask)
    if workspace not in known:
        raise RuntimeError("no workspace %r, there are: %s" % (workspace, ", ".join(known)))
    if any(k["name"] == name for k in keys(ask)):
        raise RuntimeError("a key named %r exists" % name)
    new = ask("/keys", {"name": name, "workspace_id": known[workspace], "limit": limit, "limit_reset": "monthly"})
    return _hand_over(ask, new["key"], deliver, "/keys/" + new["data"]["hash"], name, new["data"]["hash"][:8], "openrouter.ai")


def mint_soniox(ask, name, project, can, deliver):
    """The same in a project of Soniox, where the project has the limit and ``can`` says what the key may do."""
    known = {p["name"]: p["id"] for p in ask("/projects")["projects"]}
    if project not in known:
        raise RuntimeError("no project %r, there are: %s" % (project, ", ".join(known)))
    path = "/projects/%s/api-keys" % known[project]
    if any(k["name"] == name for k in ask(path)["api_keys"]):
        raise RuntimeError("a key named %r exists" % name)
    new = ask(path, {"name": name, "permissions": can})
    return _hand_over(ask, new["key"], deliver, "%s/%s" % (path, new["id"]), name, hashlib.sha256(new["key"].encode()).hexdigest()[:8], "console.soniox.com")


def _hand_over(ask, value, deliver, path, name, fingerprint, site):
    try:
        deliver(value)
    except BaseException as e:
        try:
            ask(path, method="DELETE")
        except Exception:
            raise RuntimeError("%s (%s) did not arrive and is still active, delete it on %s" % (name, fingerprint, site)) from e
        print("%s (%s) is deleted again. When the connection broke after it was written, its place holds a dead key." % (name, fingerprint), file=sys.stderr)
        raise
    return fingerprint


def to_secret(target):
    """Deliver into a GitHub secret, ``owner/repo:NAME``."""
    repo, _, name = target.partition(":")
    return lambda value: subprocess.run(["gh", "secret", "set", name, "-R", repo], input=value, text=True, check=True)


# The value comes on stdin and must be whole: a connection that drops is an end of the input too. The text stands whole beside
# the file, also on a full disk, before the file is opened. It is written into the one that is there: owner, mode and a link stay.
WRITE = r'''set -eu; umask 077; f=%s; name=%s; size=%s; replace=%s
IFS= read -r v && [ "${#v}" = "$size" ] || { echo "the value did not arrive whole" >&2; exit 1; }
[ ! -e "$f" ] || [ -n "$replace" ] || { echo "$f exists" >&2; exit 1; }
text=$v
if [ -n "$name" ]; then
  text=$(seen=; [ ! -e "$f" ] || while IFS= read -r l || [ -n "$l" ]; do
    case "$l" in "$name="*|"export $name="*) printf "%%s\n" "${l%%%%=*}=$v"; seen=1 ;; *) printf "%%s\n" "$l" ;; esac
  done < "$f" || exit 1; [ -n "$seen" ] || printf "%%s\n" "$name=$v")
elif [ -e "$f" ] && [ "$(grep -c "" < "$f")" -gt 1 ]; then echo "$f holds more than a key" >&2; exit 1; fi
printf "%%s\n" "$text" > "$f.new" || { rm -f "$f.new"; exit 1; }
cat "$f.new" > "$f" || { echo "$f is damaged, $f.new holds the whole text" >&2; exit 1; }
rm -f "$f.new"'''


def to_file(target, run=subprocess.run, line="", replace=False):
    """Deliver into a file (a new one has mode 600) of another account, ``user@host:path``, or of this one, ``here:path``. One that
    exists stays as it is without ``replace``. With ``line`` the value goes into the line of that name of a file of settings."""
    host, _, path = target.partition(":")
    quoted = "~/" + shlex.quote(path[2:]) if path.startswith("~/") else shlex.quote(path)
    argv = ["bash", "-c"] if host == "here" else ["ssh", "-i", os.path.expanduser(PUSH_KEY), "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", host]
    return lambda value: run([*argv, WRITE % (quoted, shlex.quote(line), len(value), "1" if replace else "")], input=value + "\n", text=True, check=True)


def registered():
    """The private list of places."""
    with open(os.path.expanduser(PLACES)) as fh:
        return json.load(fh)


def _write(name, doc):
    path = os.path.expanduser(name)
    with open(os.open(path + ".new", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as fh:
        json.dump(doc, fh, indent=1)
    os.replace(path + ".new", path)


def register(fingerprint, who, target=None):
    """Write the new key, and the file it went to, into the private list of places."""
    import airuleset  # L-E: via the facade
    where = []
    if target:
        login, _, path = target.partition(":")
        user, _, host = login.partition("@") if login != "here" else (airuleset._current_user(), "", "controller")
        box = next((h["name"] for h in airuleset.DISK_GUARD_ROOT_HOSTS if h["host"] == host), host)
        where = ["%s:%s" % (box, path.replace("~/", os.path.join("/" if user == "root" else "/home", user, ""), 1))]
    _write(PLACES, {**registered(), fingerprint: {"who": who, "where": where}})


def credit(ask):
    """(bought, left) in USD."""
    d = ask("/credits")["data"]
    return d["total_credits"], d["total_credits"] - d["total_usage"]


def _midnight(days, now):
    return (now - dt.timedelta(days=days)).replace(hour=0, minute=0, second=0, microsecond=0)


def spend(ask, by, days, now, start=None):
    """Rows of spend and requests grouped by ``by`` over ``days`` whole days up to ``now``, or from ``start``. ``date`` in
    ``by`` is a day and ``month`` a month, in the row as ``date``; ``external_user`` is what the call was for (the
    request's field ``user``), and OpenRouter tells it for 31 days at once."""
    body = {"metrics": ["total_usage", "request_count"], "dimensions": [d for d in by if d not in ("date", "month")],
            "order_by": {"field": "total_usage", "direction": "desc"}, "limit": 5000,
            "time_range": {"start": (start or _midnight(days, now)).strftime("%Y-%m-%dT%H:%M:%SZ"), "end": now.strftime("%Y-%m-%dT%H:%M:%SZ")}}
    for word, step in (("date", "day"), ("month", "month")):
        if word in by:
            body["granularity"] = step
    data = ask("/analytics/query", body)["data"]
    if data["metadata"].get("truncated"):
        raise RuntimeError("OpenRouter's answer is truncated, the sum would be too small: ask for fewer days")
    return [dict(r, total_usage=float(r["total_usage"] or 0), request_count=int(r["request_count"] or 0),
                 date=next((v for k, v in r.items() if k.endswith(("__day", "__month"))), None)) for r in data["data"]]


def _span(start, now):
    return {"start_time": start.strftime("%Y-%m-%dT%H:%M:%SZ"), "end_time": now.strftime("%Y-%m-%dT%H:%M:%SZ")}


def _window(days, now):
    """The last whole ``days`` up to now, from midnight UTC, as OpenRouter's spend."""
    return _span(_midnight(days, now), now)


def soniox_credit(ask, now):
    """(left, spent in the last seven days, does it fill itself up) in USD."""
    spent = ask("/usage/summary?" + urllib.parse.urlencode(_window(6, now)))["total"]["total_cost_usd"]
    b = ask("/balance")
    refilled = b["invoice_billing_enabled"] or b["autopay_enabled"] and not (b["has_payment_error"] or b["balance_exhausted"])
    return float(b["available_balance_usd"]), float(spent), refilled


def readers(ask):
    """[(id, name, a key that reads its log)] of Soniox's projects; one is made here when the owner has added a project."""
    try:
        with open(os.path.expanduser(SONIOX_READ)) as fh:
            kept = json.load(fh)
    except FileNotFoundError:
        kept = {}
    projects = ask("/projects")["projects"]
    for p in projects:
        if p["id"] not in kept:
            path = "/projects/%s/api-keys" % p["id"]
            for k in ask(path)["api_keys"]:
                if k["name"] == "airuleset-usage":         # nobody holds its value any more, and a project has room for ten
                    ask("%s/%s" % (path, k["id"]), method="DELETE")
            new = ask(path, {"name": "airuleset-usage", "permissions": ["usage:read"]})
            _hand_over(ask, new["key"], lambda key: _write(SONIOX_READ, {**kept, p["id"]: key}), "%s/%s" % (path, new["id"]), "airuleset-usage", p["name"], "console.soniox.com")
            kept[p["id"]] = new["key"]
    return [(p["id"], p["name"], kept[p["id"]]) for p in projects]


def soniox_get(key, path, **query):
    """One question to Soniox with a project's key. It allows a few pages of the log a minute, then answers 429."""
    request = urllib.request.Request(SONIOX + path + "?" + urllib.parse.urlencode(query), headers={"Authorization": _bearer(key)})
    for left in reversed(range(8)):
        try:
            with urllib.request.urlopen(request, timeout=30) as answer:
                return json.load(answer)
        except urllib.error.HTTPError as e:
            if e.code != 429 or not left:
                raise RuntimeError("Soniox %s: %s %s" % (path, e.code, e.read(300).decode("utf-8", "replace"))) from e
            time.sleep(10)
        except (OSError, ValueError, http.client.HTTPException) as e:
            raise RuntimeError("Soniox %s: %r" % (path, e)) from e


def _kind(model):
    return re.sub(r"-v\d+$", "", model)


def soniox_log(get, start, now):
    """Every request between the two, 31 days at most and 91 back."""
    query = dict(_span(start, now), limit=1000)
    while True:
        page = get("/usage-logs", **query)
        yield from page["usage_logs"]
        if page.get("next_page_cursor") and page["next_page_cursor"] == query.get("cursor"):
            raise RuntimeError("Soniox gives the same page of its log again, the sum would be too small")
        if not page.get("next_page_cursor"):
            return
        query["cursor"] = page["next_page_cursor"]


def _tag(call):
    return (call["client_reference_id"] or "").strip() or "no tag"


def soniox(get, days, now):
    """(tag, kind, requests, USD) of the last ``days`` (30 at most), the dearest first."""
    sums = {}
    for call in soniox_log(get, _midnight(days, now), now):
        row = sums.setdefault((_tag(call), _kind(call["model"])), [0, 0.0])
        row[0] += 1
        row[1] += float(call["cost_usd"] or 0)
    return sorted(((tag, kind, n, usd) for (tag, kind), (n, usd) in sums.items()), key=lambda r: -r[3])


def soniox_gone(ask, start, now, known):
    """(project, kind, requests, USD) of deleted projects: their log is gone, what it cost is not."""
    return [(p["name"], _kind(m["model"]), m["total_num_requests"], float(m["total_cost_usd"]))
            for p in ask("/usage/summary?" + urllib.parse.urlencode(_span(start, now)))["projects"]
            if p["id"] not in known for m in p["models"] if m["total_num_requests"]]


def soniox_all(ask, days, now):
    """(project, tag, kind, requests, USD) of all projects, the dearest first."""
    projects = readers(ask)
    rows = [(name, *row) for _id, name, key in projects for row in soniox(functools.partial(soniox_get, key), days, now)]
    rows += [(name, "no tag", kind, n, usd) for name, kind, n, usd in soniox_gone(ask, _midnight(days, now), now, [i for i, _n, _k in projects])]
    return sorted(rows, key=lambda r: -r[4])


def soniox_text(rows, days):
    rows = rows + [("together", "", "", sum(r[3] for r in rows), sum(r[4] for r in rows))]
    return "\n".join(["%-18s %-32s %-10s %7s %7s" % ("Soniox", "the last %d days" % days, "kind", "calls", "USD")]
                     + ["%-18s %-32s %-10s %7d %7.2f" % r for r in rows])


def warning(left, last_week, service="OpenRouter"):
    """What to tell the owner about the credit, or None while it lasts another week like the last one.
    The last ``FLOOR`` dollars are always a warning: an empty account spends nothing and would look fine a week later."""
    if left <= 0:
        return "the %s credit is empty, every AI function that uses it has stopped" % service
    if left >= max(last_week, FLOOR):
        return None
    if left >= last_week:
        return "the %s credit is down to %.2f USD" % (service, left)
    days = int(left / (last_week / 7))
    return "the %s credit (%.2f USD) lasts %s" % (service, left, "less than a day" if days < 1 else "about %d day%s" % (days, "s"[:days > 1]))


# Runs as root on a box and prints "<first 8 hex digits of the key's SHA-256> <file>" per find, never a key.
# simap1 is paused by the owner; the other names are build output, caches, conversations, plugins and browsers.
SEARCH = r'''
import hashlib, os, re, sys
SERVICES = "OPENROUTER|ANTHROPIC|OPENAI|GEMINI|SONIOX|ASSEMBLYAI|ELEVENLABS|DEEPGRAM|GROQ|MISTRAL|DEEPSEEK|REPLICATE|RUNPOD|HUGGINGFACE"
SHAPE = re.compile(rb"sk-or-v1-[0-9a-f]{64}|sk-ant-api\d\d-[\w\-]{80,120}|sk-(?:proj|svcacct)-[\w\-]{40,200}|\bAIza[\w\-]{35}")
NAMED = re.compile(rb"(?:" + SERVICES.lower().encode() + rb")[\w\-\]\s\"':{]{0,40}(?:key|token)[\"']?\s{0,40}[=:]\s{0,40}[\"']?([\w\-.]{24,200})")
STARTS = (b"sk-or-v1-", b"sk-ant-api", b"sk-proj-", b"sk-svcacct-", b"AIza")
WORDS = SERVICES.lower().encode().split(b"|")
EXAMPLE = re.compile(rb"example|placeholder|dummy|your[_-]|xxxx|changeme", re.I)
SKIP = {"simap1", "target", "node_modules", ".git", "venv", ".venv", "site-packages", ".cargo", ".rustup", "dist", "__pycache__",
        "file-history", "claude-code-transcripts", "pkg", "_work", "shell-snapshots", ".cache", "datasets",
        "marketplaces", ".playwright-mcp", "chrome-profile"}
CODE = (".rs", ".wasm", ".png", ".jpg", ".so", ".html", ".css", ".po", ".xml", ".lock")
CONFIG = (".env", ".toml", ".json", ".yaml", ".yml", ".conf", ".ini", ".service", ".sh")
def keys(path, data):
    found = set(SHAPE.findall(data)) if any(s in data for s in STARTS) else set()       # the plain look first: ten times faster
    vault = "/.secrets/" in path
    name = os.path.basename(path)
    if vault or ".env" in path or name.endswith(CONFIG) or "." not in name[1:]:      # the last: .bashrc, /etc/environment
        low = data.lower()
        if any(s in low for s in WORDS):
            found.update(data[m.start(1):m.end(1)] for m in NAMED.finditer(low))
    if vault and re.search(SERVICES, name.upper()) and re.fullmatch(rb"[\w\-.]{24,200}", data.strip()):
        found.add(data.strip())
    return {k for k in found if len(set(k)) > 8 and re.search(rb"\d", k) and not EXAMPLE.search(k)}
def made_by_a_tool(folder, files):      # a cache or a build, whatever it is called
    if "CACHEDIR.TAG" not in files:
        return ".rustc_info.json" in files
    try:
        with open(os.path.join(folder, "CACHEDIR.TAG"), "rb") as fh:
            return fh.read(43) == b"Signature: 8a477f597d28d172789f06886806bc55"
    except OSError:
        return False
tops = sys.argv[1:] or ["/home", "/root", "/etc", "/opt", "/srv", "/var/lib"]
moved = [os.path.realpath(e.path) for top in tops if os.path.isdir(top) for e in os.scandir(top)
         if e.is_symlink() and e.is_dir() and e.name not in SKIP]
for top in tops + [m for m in moved if not any((m + "/").startswith(t + "/") for t in tops)]:
    for folder, dirs, files in os.walk(top):
        conversations = os.path.basename(folder) == ".claude"
        dirs[:] = [] if folder.count("/") > 9 or made_by_a_tool(folder, files) else [d for d in dirs if d not in SKIP and not (conversations and d == "projects")]
        for name in files:
            path = os.path.join(folder, name)
            try:
                if name.endswith(CODE) or os.path.islink(path) or not os.path.isfile(path) or not 24 <= os.path.getsize(path) <= 3000000:
                    continue
                with open(path, "rb") as fh:
                    data = fh.read()
            except OSError:
                continue
            for key in sorted(keys(path, data)):
                print(hashlib.sha256(key).hexdigest()[:8], "".join(c if c.isprintable() else "?" for c in path))
'''


def search(hosts, run=subprocess.run):
    """([(box, fingerprint, file)], ["box: why it was not searched"]) of ``hosts`` and the controller."""
    gentle = "nice -n 15 ionice -c3 python3 -"
    jobs = [(h["name"], ["ssh", "-i", os.path.expanduser(h["identity"]), "-o", "BatchMode=yes", "-o", "ConnectTimeout=15",
                         "%s@%s" % (h.get("admin_user", "root"), h["host"]), ("sudo -n " if h.get("sudo") else "") + gentle]) for h in hosts]
    jobs.append(("controller", ["sudo", "-n"] + gentle.split()))

    def one(job):
        try:
            return run(job[1], input=SEARCH, capture_output=True, text=True, errors="replace", timeout=1800)
        except (OSError, subprocess.SubprocessError) as e:
            return subprocess.CompletedProcess(job[1], type(e).__name__, "", "")
    with ThreadPoolExecutor(len(jobs)) as at_once:
        results = list(at_once.map(one, jobs))
    found, silent = [], []
    for (box, _argv), r in zip(jobs, results):
        if r.returncode != 0:
            silent.append("%s: rc=%s %s" % (box, r.returncode, (r.stderr or "")[-200:]))
            continue
        found += [(box, *line.split(" ", 1)) for line in r.stdout.splitlines()]
    return found, silent


def misplaced(found, known):
    """[(whose, fingerprint, box, file)] of the finds outside the places ``known`` allows; an unregistered key has none."""
    out = []
    for box, fingerprint, path in found:
        entry = known.get(fingerprint, {"who": "unregistered", "where": []})
        if not any((box + ":" + path).startswith(place) for place in entry["where"]):
            out.append((entry["who"], fingerprint, box, path))
    return out


def ticket(gh, title, body):
    """Keep the one open airuleset ticket ``title`` true: ``body`` is how it is now, None = nothing is wrong any more."""
    from watchdog import disk_guard_exhausted as tickets
    number, listed = tickets._open_ticket(gh, title)
    if not listed:
        raise RuntimeError("gh issue list failed for %r" % title)
    if number and body:
        did, argv = "edit", [str(number), "-R", tickets.REPO, "--body", body]
    elif number:
        did, argv = "close", [str(number), "-R", tickets.REPO, "--comment", "The last look found nothing wrong any more."]
    elif body:
        did, argv = "create", ["-R", tickets.REPO, "--title", title, "--body", body]
    else:
        return "nothing to file"
    rc, out = gh(["issue", did] + argv)
    if rc != 0:
        raise RuntimeError("gh issue %s failed: %s" % (did, out[-200:]))
    return "ticket: %s %s" % (did, number or out.strip())


def where(file_it):
    """Search all boxes and compare with the private list of places; ``file_it`` puts what is wrong on the ticket."""
    import airuleset  # L-E: via the facade
    from watchdog import disk_guard_exhausted as tickets
    title = "AI keys: a key lies outside its project"
    try:
        known = registered()
        found, silent = search(airuleset.DISK_GUARD_ROOT_HOSTS)
        off = {s.split(":")[0] for s in silent}
        if off and os.path.exists(os.path.expanduser(FOUND)):       # what lay there the last time is still to be mended
            with open(os.path.expanduser(FOUND)) as fh:
                found += [tuple(f) for f in json.load(fh) if f[0] in off]
        wrong = misplaced(found, known)
    except Exception as e:
        if not file_it:
            raise
        print("the search failed: %r" % e)      # nobody reads the journal of the weekly unit, so the ticket says it too
        print(ticket(tickets.default_gh, title, "The search failed: %s (#1578). `python3 cli_ai_keys.py where` on the controller shows it." % type(e).__name__))
        return 1
    for w in wrong:
        print("%s's key %s lies in %s:%s" % w)
    for box in silent:
        print("not searched: " + box)
    print("%d finds, %d misplaced, %d boxes not searched" % (len(found), len(wrong), len(silent)))
    if file_it:      # public: whose key and on which box; the file stays in the unit's journal
        lines = sorted({"- %s's key %s on %s" % w[:3] for w in wrong}) + ["- %s was not searched" % s.split(":")[0] for s in silent]
        head = "What the last weekly search found (#1578); this text is replaced by the next one. The files: `python3 cli_ai_keys.py where` on the controller."
        print(ticket(tickets.default_gh, title, "\n".join([head, ""] + lines) if lines else None))
        _write(FOUND, found)        # last: its age tells the watchdog when a search last reached the ticket
    return 1 if wrong or silent else 0


def overview(ask):
    all_keys = sorted(keys(ask), key=lambda k: -k["usage"])
    bought, left = credit(ask)
    lines = ["%-18s %-18s %-9s %7s %7s  %s" % ("workspace", "key", "print", "ever", "month", "limit")]
    for k in all_keys:
        limit = "no limit" if k.get("limit") is None else "%.2f %s" % (k["limit"], k.get("limit_reset") or "in all")
        lines.append("%-18s %-18s %-9s %7.2f %7.2f  %s%s" % (
            k["workspace"], k["name"], k["hash"][:8], k["usage"], k.get("usage_monthly") or 0, limit, "  off" if k.get("disabled") else ""))
    lines.append("spent by deleted keys or the chat: %.2f USD" % (bought - left - sum(k["usage"] for k in all_keys)))
    lines.append("credit left: %.2f of %.2f USD" % (left, bought))
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd")
    sp = sub.add_parser("spend")
    sp.add_argument("--days", type=int, default=30)
    sp.add_argument("--by", default="api_key_id,model", help="date is a day, external_user what the call was for")
    mt = sub.add_parser("mint")
    mt.add_argument("name")
    mt.add_argument("--workspace")
    mt.add_argument("--limit", type=float, help="USD a month")
    mt.add_argument("--soniox", metavar="PROJECT", help="a key of Soniox instead")
    mt.add_argument("--can", help="what it may do there: stt_rt:write,files:write")
    target = mt.add_mutually_exclusive_group(required=True)
    target.add_argument("--secret", help="GitHub secret, OWNER/REPO:NAME")
    target.add_argument("--to", help="file of another account, USER@HOST:FILE, or here:FILE")
    mt.add_argument("--line", default="", help="the name of the setting in that file, NAME=value")
    mt.add_argument("--replace", action="store_true", help="also when the file exists; with --line only that line of it")
    wh = sub.add_parser("where", help="search all boxes for a key outside its project")
    wh.add_argument("--ticket", action="store_true", help="put what is wrong on the airuleset ticket")
    a = ap.parse_args(argv)
    if a.cmd == "where":
        return where(a.ticket)
    if a.cmd == "mint":
        if [bool(x) for x in (a.workspace, a.limit, a.soniox, a.can)] not in ([True, True, False, False], [False, False, True, True]):
            ap.error("mint needs --workspace and --limit, or --soniox and --can")
        registered()        # first: a key that cannot be registered is not made
        deliver = to_secret(a.secret) if a.secret else to_file(a.to, line=a.line, replace=a.replace)
        fingerprint = mint_soniox(soniox_org, a.name, a.soniox, a.can.split(","), deliver) if a.soniox else mint(router, a.name, a.workspace, a.limit, deliver)
        print("%s: made, %s, fingerprint %s" % (a.name, "in " + a.soniox if a.soniox else "%.2f USD a month" % a.limit, fingerprint))
        register(fingerprint, "Soniox, " + a.name if a.soniox else a.name, a.to)
    elif a.cmd == "spend":
        by = a.by.split(",")
        rows = spend(router, by, a.days, dt.datetime.now(dt.timezone.utc))
        for r in rows:
            print("%9.4f %6d  %s" % (r["total_usage"], r["request_count"], "  ".join(str(r.get("date" if d == "month" else d)) for d in by)))
        print("%9.4f %6d  together" % (sum(r["total_usage"] for r in rows), sum(r["request_count"] for r in rows)))
    else:
        print(overview(router) + "\n")
        try:
            now = dt.datetime.now(dt.timezone.utc)
            print(soniox_text(soniox_all(soniox_org, 30, now), 30))
            print("Soniox credit left: %.2f USD, spent in the last week: %.2f" % soniox_credit(soniox_org, now)[:2])
        except (OSError, ValueError, RuntimeError) as e:        # OpenRouter's part is good without it
            print(e)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
