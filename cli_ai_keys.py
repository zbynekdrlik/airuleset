"""Overview of the paid AI keys (#1578): who has which, what it spends, how long the credit lasts.

One key per project and place; OpenRouter does the accounting, this only reads it with the
management key, which lies on the controller alone and cannot pay for a model request.
What a call was for is logged by the project itself.

    python3 cli_ai_keys.py                         # every key, its month, its limit, the credit left
    python3 cli_ai_keys.py spend [--days 30] [--by api_key_id,model] [--key NAME]
"""
import argparse
import datetime as dt
import json
import os
import sys
import urllib.error
import urllib.request

API = "https://openrouter.ai/api/v1"
KEY_FILE = "~/.secrets/openrouter-management"
PAGE = 100          # keys in one answer of OpenRouter
WARN_DAYS = 7


def router(path, body=None):
    """One request to OpenRouter's management API; the answer as Python data."""
    with open(os.path.expanduser(KEY_FILE)) as fh:
        key = fh.read().strip()
    request = urllib.request.Request(
        API + path, data=None if body is None else json.dumps(body).encode(),
        headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=30) as answer:
            return json.load(answer)
    except urllib.error.HTTPError as e:
        raise RuntimeError("OpenRouter %s: %s %s" % (path, e.code, e.read(300).decode("utf-8", "replace"))) from e


def keys(ask):
    """All keys of the account, disabled ones too."""
    out = []
    while True:
        page = ask("/keys?include_disabled=true&offset=%d" % len(out))["data"]
        out += page
        if len(page) < PAGE:
            return out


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
    return "the OpenRouter credit (%.2f USD) lasts about %d days" % (left, left / (last_week / 7))


def overview(ask):
    all_keys = sorted(keys(ask), key=lambda k: -k["usage"])
    bought, left = credit(ask)
    lines = ["%-28s %8s %8s  %s" % ("key", "ever", "month", "limit")]
    for k in all_keys:
        limit = "no limit" if k.get("limit") is None else "%.2f %s" % (k["limit"], k.get("limit_reset") or "in all")
        lines.append("%-28s %8.2f %8.2f  %s%s" % (k["name"], k["usage"], k.get("usage_monthly") or 0, limit, "  off" if k.get("disabled") else ""))
    lines.append("spent by deleted keys or the chat: %.2f USD" % (bought - left - sum(k["usage"] for k in all_keys)))
    lines.append("credit left: %.2f of %.2f USD" % (left, bought))
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd")
    sp = sub.add_parser("spend")
    sp.add_argument("--days", type=int, default=30)
    sp.add_argument("--by", default="api_key_id,model")
    sp.add_argument("--key", help="only this key (its hash)")
    a = ap.parse_args(argv)
    if a.cmd != "spend":
        print(overview(router))
        return 0
    by = a.by.split(",")
    rows = spend(router, by, a.days, dt.datetime.now(dt.timezone.utc), a.key)
    for r in rows:
        print("%9.4f %6d  %s" % (r["total_usage"], r["request_count"], "  ".join(str(r.get(d)) for d in by)))
    print("%9.4f %6d  together" % (sum(r["total_usage"] for r in rows), sum(r["request_count"] for r in rows)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
