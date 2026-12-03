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
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent
GUARD = REPO / "hooks" / "block-fork-no-merge-issue-close.sh"


def parse_owed(text):
    """`[(number, title)]` from `slice-quals --list-owed` output."""
    out = []
    for line in (text or "").splitlines():
        num, _sep, title = line.partition("\t")
        if num.strip().isdecimal():
            out.append((int(num), title.strip()))
    return out


def evidence(facts):
    """The evidence sentence from a ticket-facts cache dict, or None when no
    configured instance has a readable PROD version (no proof = no close)."""
    deploy = facts.get("deploy") if isinstance(facts, dict) else None
    rows = [i for i in (deploy or {}).get("instances") or []
            if isinstance(i, dict) and i.get("configured", True)]
    if not rows or not all(i.get("prod_version") for i in rows):
        return None
    parts = ["%s: PROD %s (main %s)" % (i.get("name") or "?", i["prod_version"],
                                         i.get("main_version") or "?") for i in rows]
    return ("Released and live — closed by the stream box (airuleset #1428, odoo-erp #756): "
            "the fix is on main and every declared instance runs a release that contains it. "
            + "; ".join(parts) + ".")


def _default_gh(argv):
    return subprocess.run(["gh", *argv], capture_output=True, text=True, timeout=60)


def _default_guard(command):
    """Exit code of the close guard for `command` (2 = refused). An unrunnable
    guard counts as a refusal: never close past an unknown authority check."""
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})
    try:
        r = subprocess.run(["bash", str(GUARD)], input=payload, capture_output=True,
                           text=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return 2
    return r.returncode


def close_owed(owed, facts, slug, *, apply=False, gh_fn=None, guard_fn=None):
    """Close each `(number, title)` in `owed`. Returns
    `{"closed", "refused", "failed", "would", "no_evidence"}` number lists."""
    gh_fn = gh_fn or _default_gh
    guard_fn = guard_fn or _default_guard
    out = {"closed": [], "refused": [], "failed": [], "would": [], "no_evidence": []}
    body = evidence(facts)
    for number, _title in owed:
        if body is None or not slug:
            out["no_evidence"].append(number)
            continue
        if not apply:
            out["would"].append(number)
            continue
        if guard_fn("gh issue close %d -R %s -c \"evidence\"" % (number, slug)) == 2:
            out["refused"].append(number)
            continue
        r = gh_fn(["issue", "close", str(number), "-R", slug, "-c", body])
        (out["closed"] if r.returncode == 0 else out["failed"]).append(number)
    return out


def owed_rows(root):
    """The C rows of this box's slice, via the `slice-quals --list-owed` CLI."""
    r = subprocess.run([sys.executable, str(REPO / "airuleset.py"), "slice-quals",
                        "--list-owed"], cwd=root, capture_output=True, text=True, timeout=180)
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


def run_for(root, apply):
    """List + close for the repo at `root` -> (result dict, report lines)."""
    owed = owed_rows(root)
    if not owed:
        return {"closed": [], "refused": [], "failed": [], "would": [],
                "no_evidence": []}, []
    res = close_owed(owed, _facts(root), _slug(root), apply=apply)
    titles = dict(owed)
    lines = []
    for key, verb in (("closed", "closed"), ("would", "would close"),
                      ("refused", "close guard refused"), ("failed", "gh close failed"),
                      ("no_evidence", "kept (no readable PROD evidence)")):
        for n in res[key]:
            lines.append("#%d %s — %s" % (n, verb, titles.get(n, "")))
    return res, lines


def cmd_close_released(args):
    root = os.getcwd()
    _res, lines = run_for(root, apply=getattr(args, "apply", False) is True)
    print("\n".join(lines) if lines else "close-released: no owed (C) rows")
    return 0


def register_parser(sub):
    p = sub.add_parser(
        "close-released",
        help="#1428: close this stream box's owed C rows (fix on main and live) "
             "with an evidence comment, after the close guard; dry run unless --apply")
    p.add_argument("--apply", action="store_true", help="really close (default: list)")
