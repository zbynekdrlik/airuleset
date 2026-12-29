"""#1630 — the events of a ticket (comments, labels, closing) for whoever judges it by the last of them.

GitHub gives the REST timeline oldest first. One page is the whole history of an ordinary ticket. On a
long one it ends in the past, so a verdict read from it is an old one: the newest events are read then,
for all long tickets of a slice in one query. Stdlib only.
"""
import json

PAGE = 100              # the largest page of the REST timeline
NEWEST = 100            # events that say something about the ticket's state, from the end
_KINDS = {"IssueComment": "commented", "LabeledEvent": "labeled", "UnlabeledEvent": "unlabeled",
          "ClosedEvent": "closed"}
_QUERY = ("i%d: issue(number: %d) { timelineItems(last: %d, itemTypes: [ISSUE_COMMENT, LABELED_EVENT, "
          "UNLABELED_EVENT, CLOSED_EVENT]) { nodes { __typename ... on IssueComment { createdAt body } "
          "... on LabeledEvent { createdAt label { name } } ... on UnlabeledEvent { createdAt label { name } } "
          "... on ClosedEvent { createdAt } } } }")


def first_page(number, slug, root):
    """The oldest events of the ticket, [] when unreadable, None when the answer is no list of events."""
    import airuleset
    raw = airuleset._gh_out("api", "repos/%s/issues/%d/timeline?per_page=%d" % (slug, number, PAGE),
                            cwd=root, timeout=20)
    try:
        events = json.loads(raw)
    except (ValueError, TypeError):
        return []
    return events if isinstance(events, list) else None


def newest(numbers, slug, root):
    """`{number: its newest events}`, oldest first and in the shape of the REST timeline. A ticket that
    could not be read is absent."""
    import airuleset
    import cli_gh_rate_cost
    if not numbers:
        return {}
    owner, name = slug.split("/", 1)
    query = ("query($owner: String!, $name: String!) { repository(owner: $owner, name: $name) { %s } "
             "rateLimit { cost remaining } }" % " ".join(_QUERY % (n, n, NEWEST) for n in numbers))
    raw = airuleset._gh_out("api", "graphql", "-f", "query=" + query, "-f", "owner=" + owner,
                            "-f", "name=" + name, cwd=root, timeout=20)
    try:
        data = json.loads(raw)
        repo = data["data"]["repository"] or {}
        nodes = {n: repo["i%d" % n]["timelineItems"]["nodes"] for n in numbers if repo.get("i%d" % n)}
    except (ValueError, TypeError, KeyError, AttributeError):
        return {}
    cli_gh_rate_cost.record_query_cost("newest-events", data)
    return {n: [{"event": _KINDS.get(e.get("__typename")), "created_at": e.get("createdAt"),
                 "body": e.get("body"), "label": e.get("label")} for e in got if isinstance(e, dict)]
            for n, got in nodes.items() if isinstance(got, list)}


def events_since(start, number, slug, root):
    """The ticket's events back to the last one that `start(event)` accepts, or further. The newest ones
    of a long history are enough when that event is among them; else the whole history is read."""
    events = first_page(number, slug, root) or []
    if len(events) < PAGE:
        return events
    events = newest([number], slug, root).get(number, [])
    if any(start(e) for e in events):
        return events
    import airuleset
    raw = airuleset._gh_out("api", "--paginate", "repos/%s/issues/%d/timeline?per_page=%d" % (slug, number, PAGE),
                            "-q", ".[] | {event, created_at, body, label} | tojson", cwd=root, timeout=20)
    try:
        return [json.loads(line) for line in raw.splitlines()]
    except ValueError:
        return []
