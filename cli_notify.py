"""`airuleset.py notify` (#1648): page the owner, put a notice into the footer's `U`, record a finished ticket.

    notify --body TEXT --dedup-key page:prod-<instance>            # rings, only from the account that knows (notify.PAGE_OF)
    notify --body TEXT --owner-notice SLUG --cwd REPO              # stands in U until --clear-owner-notice SLUG
    notify --run-card --repo OWNER/NAME --issue N --goal … --achieved … --version … --url "Label=URL"

The card is the record that a ticket was checked on its live target. Its marker is what
`hooks/subagent-stop-check-run-card.sh` and the watchdog's card job look for.
"""
import argparse
import re
import sys

import cli_owner_notice

# Text that says nothing about what landed (#272).
_FILLER = frozenset(("", "pr zmergnutý deploy beží", "pr zmergnutý", "zmergnuté", "zmergnutý", "deploy beží", "hotovo", "hotové",
                     "dokončené", "done", "merged", "ok", "áno", "ano", "yes", "n a", "na", "none", "null", "nil", "tbd", "tba", "todo", "xxx"))


def says_nothing(text):
    words = " ".join(re.sub(r"[\W_]+", " ", str(text or "").casefold()).split())
    return words in _FILLER or not re.search(r"[^\W\d_]{2}", words)


def register_parser(sub):
    p = sub.add_parser("notify", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
                       help="page the owner, put a notice into the footer, record a finished ticket")
    p.add_argument("--body", help="the text of a page or a notice")
    p.add_argument("--dedup-key", dest="dedup_key", help="page:<check>: at most one message per check and 10 minutes")
    p.add_argument("--dry-run", dest="dry_run", action="store_true", help="print the page and whether it would ring")
    p.add_argument("--owner-name", dest="owner_name", help=argparse.SUPPRESS)       # programs of other projects pass it
    p.add_argument("--cwd", help="the project whose footer shows the notice")
    cli_owner_notice.add_notify_args(p)
    p.add_argument("--run-card", dest="run_card", action="store_true", help="record the finished ticket --repo --issue")
    p.add_argument("--repo", help="owner/name")
    p.add_argument("--issue", type=int)
    p.add_argument("--goal", help="what the ticket wanted, one plain sentence")
    p.add_argument("--achieved", help="what landed and was checked, one plain sentence")
    p.add_argument("--version", help="the version read on the live target")
    p.add_argument("--url", action="append", help="where the change shows, LABEL=URL")
    p.add_argument("--handoff", action="store_true", help="a branch handed to the gatekeeper, nothing deployed")
    for name in ("--pr", "--merge-sha", "--review", "--done", "--remaining"):       # prompts of other repositories pass them
        p.add_argument(name, help=argparse.SUPPRESS)


def _run_card(args):
    from notify import log_delivery, send
    repo = str(args.repo or "").rstrip("/").split("/")[-1]
    key = "%s#%s" % (repo or "?", "?" if args.issue is None else args.issue)
    lacks = " and ".join(["--repo"] * (not repo) + ["--issue"] * (args.issue is None))
    why = "needs %s" % lacks if lacks else \
        "--achieved %r says nothing: write what landed and was checked" % (args.achieved or "") if says_nothing(args.achieved) else ""
    if why:
        if not args.dry_run:
            log_delivery("refused", kind="run-card", key=key, reason="missing " + lacks if lacks else "achieved-says-nothing")
        print("notify --run-card: REFUSED (%s): %s" % (key, why), file=sys.stderr)
        sys.exit(1)
    status = send(args.achieved, dedup_key=key, dry_run=args.dry_run)
    if not args.dry_run:
        log_delivery("recorded", kind="run-card", key=key, reason="%s: %s" % (
            "handoff" if args.handoff else args.version or "-", args.achieved))
    print(status)


def cmd_notify(args):
    if args.run_card:
        return _run_card(args)
    if args.body is None and not cli_owner_notice.requested(args):
        print("notify: nothing to do, see --help", file=sys.stderr)
        sys.exit(1)
    from notify import relay, send
    root = cli_owner_notice.preflight(args)
    status = "clear-owner-notice" if args.body is None else send(
        args.body, owner=args.owner_name, dedup_key=args.dedup_key, dry_run=args.dry_run)
    print(status)
    cli_owner_notice.after_send(args, status, root)
    if relay.page_exit(args, status):                # #1621: nobody was told
        sys.exit(1)
