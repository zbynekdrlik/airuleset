#!/usr/bin/env python3
"""How often each hook stopped Claude in the last days, counted from the transcripts (#1461).

    python3 scripts/hook_blocks.py --days 7           this account
    python3 scripts/hook_blocks.py --days 7 --fleet   every live account, from the controller

Every stop costs the session a turn. Only counts leave an account, never a line of a
transcript. `calls` is the number of tool results in the same time, to compare weeks with a
different amount of work. `stop-hook-feedback` also holds the refusals of a `/goal`."""
import argparse
import json
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
from rules_ab_experiment import count_hook_blocks_in_entries  # noqa: E402


def count(home, days, now=None):
    """`{"hooks": {name: stops}, "calls": tool results}` of one home in the last `days`."""
    now = time.time() if now is None else now
    first = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(now - days * 86400))
    hooks, calls = Counter(), 0
    for f in sorted((Path(home) / ".claude/projects").rglob("*.jsonl")):
        if f.stat().st_mtime < now - days * 86400:
            continue
        with open(f, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                stop = "hook error: [" in line or "Stop hook feedback:" in line
                if not stop and '"tool_result"' not in line:
                    continue
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(entry, dict) or str(entry.get("timestamp") or "") < first:
                    continue
                calls += entry.get("type") == "user" and '"tool_result"' in line
                if stop:
                    hooks.update(count_hook_blocks_in_entries([entry]))
    return {"hooks": dict(hooks), "calls": calls}


def live_hosts():
    import cli_fleet
    return [h for h in cli_fleet.REMOTE_HOSTS if not h.get("pending") and not h.get("paused")]


def ask(host, days):
    """The counts of one account over ssh, or `{"error": ...}`."""
    import subprocess
    from cli_burn import _remote_ssh_prefix
    cmd = "nice python3 %s/scripts/hook_blocks.py --json --days %d" % (host["repo_path"], days)
    try:
        r = subprocess.run(_remote_ssh_prefix(host) + [cmd], capture_output=True, text=True, timeout=300)
        return json.loads(r.stdout) if r.returncode == 0 else {"error": r.stderr.strip()[-160:] or "rc %d" % r.returncode}
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as e:
        return {"error": "%s: %s" % (type(e).__name__, e)}


def table(accounts, days):
    """One line per hook with the accounts it stopped most, and who did not answer."""
    good = {a: r for a, r in accounts.items() if "error" not in r}
    per_hook = {}
    for a, r in good.items():
        for hook, n in r["hooks"].items():
            per_hook.setdefault(hook, Counter())[a] = n
    total, calls = sum(sum(c.values()) for c in per_hook.values()), sum(r["calls"] for r in good.values())
    out = ["%d stops in %d days, %.1f per 1000 calls, %d accounts" % (total, days, 1000 * total / max(calls, 1), len(good))]
    for hook, c in sorted(per_hook.items(), key=lambda kv: -sum(kv[1].values())):
        out.append("%6d  %-44s %s" % (sum(c.values()), hook, ", ".join("%s %d" % x for x in c.most_common(3))))
    return "\n".join(out + ["no answer from %s: %s" % (a, r["error"]) for a, r in accounts.items() if "error" in r])


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--days", type=int, default=7)
    p.add_argument("--fleet", action="store_true", help="every live account, over ssh")
    p.add_argument("--json", action="store_true")
    a = p.parse_args()
    here = count(Path.home(), a.days)
    if not a.fleet:
        print(json.dumps(here) if a.json else table({"here": here}, a.days))
        return
    hosts = live_hosts()
    with ThreadPoolExecutor(6) as pool:
        got = dict(zip([h["name"] for h in hosts], pool.map(lambda h: ask(h, a.days), hosts)))
    got["controller"] = here
    print(json.dumps(got) if a.json else table(got, a.days))


if __name__ == "__main__":
    main()
