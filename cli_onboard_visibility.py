"""cli_onboard_visibility.py — public or private is the owner's word (#1518).

airuleset used to create every repository with a fixed ``--private``. GitHub
bills its own machines in private repositories only, so each one nobody chose
could cost money or be refused for the account's billing. A new repository now
needs an explicit choice, with no default: a wrong ``public`` cannot be taken
back, a wrong ``private`` costs. ``audit_drift`` names a private project whose
workflows still ask for GitHub's machines; our own runners are free there.

In a public repository anybody can propose a change, and its workflow would run on
our own runner. GitHub's default asks for an approval only the first time, so every
public project asks for each outside contributor (`guard_outside_runs` for a new
one, `approval_drift` for one that became public later).
"""
import json
import re

from cli_onboard_exec import _exec

CHOICES = ("public", "private")
APPROVAL = "all_external_contributors"
ASK = ("%s not created: ask the owner whether it is public or private, then run "
       "again with --visibility public|private")

# a runner label where a job or its matrix names the machine (also as a bare
# list item), not in a comment and not as an own runner's extra label
_LABEL = r"(?:ubuntu|windows|macos)-(?:latest|slim|\d)"
_PAID_RE = re.compile(r"^(?![^#]*self-hosted)(?:[^#]*\b(?:runs-on|os|runner|platform)\b[^#]*\b%s"
                      r"|\s*-\s*[\"']?%s[\w.-]*[\"']?\s*(?:#.*)?$)" % (_LABEL, _LABEL))
_SLUG_RE = re.compile(r"github\.com[:/]([\w.-]+/[\w.-]+?)(?:\.git)?/?$")


def paid_lines(path, host=None, run=None):
    """`file:line` of every job that asks for a GitHub machine."""
    r = _exec(["grep", "-rnE", "(ubuntu|windows|macos)-(latest|slim|[0-9])",
               "%s/.github/workflows" % path], host=host, run=run)
    out = []
    for row in (r.stdout or "").splitlines():
        name, _, rest = row.partition(":")
        number, _, text = rest.partition(":")
        if _PAID_RE.search(text):
            out.append("%s:%s" % (name.rsplit("/", 1)[-1], number))
    return out


def visibility_of(slug, run=None):
    """`(public|private|None, why)` of a repository on GitHub."""
    r = _exec(["gh", "repo", "view", slug, "--json", "visibility"], run=run)
    try:
        return json.loads(r.stdout)["visibility"].lower() if r.returncode == 0 else None, (
            r.stderr or "no answer").strip()[:120]
    except (ValueError, KeyError, TypeError, AttributeError):
        return None, "unreadable answer"


def _approval(slug, *args, run=None):
    return _exec(["gh", "api", *args, "repos/%s/actions/permissions/fork-pr-contributor-approval"
                  % slug], run=run)


def guard_outside_runs(slug, visibility, run=None):
    """Set the approval on a new public repository; the words for its step."""
    if visibility != "public":
        return ""
    r = _approval(slug, "-X", "PUT", "-f", "approval_policy=" + APPROVAL, run=run)
    return "" if r.returncode == 0 else (
        "; NOT SET: approval of outside contributors' workflow runs (%s)" % (r.stderr or "").strip()[:120])


def approval_drift(path, url, host=None, run=None):
    """The `--audit` row of a public project whose own runner takes an outside
    contributor's run without an approval, or None."""
    slug = _SLUG_RE.search(url or "")
    if not slug or not (_exec(["grep", "-rl", "self-hosted", "%s/.github/workflows" % path],
                              host=host, run=run).stdout or "").strip():
        return None
    r = _approval(slug.group(1), run=run)
    if "private repo" in (r.stdout or "") + (r.stderr or ""):
        return None                     # GitHub has no such setting there: nobody outside sees it
    try:
        policy = json.loads(r.stdout)["approval_policy"] if r.returncode == 0 else None
    except (ValueError, KeyError, TypeError):
        policy = None
    return None if policy == APPROVAL else {
        "kind": "outside-runs-unapproved",
        "detail": "%s: approval of outside contributors' workflow runs is %s, not %s"
                  % (slug.group(1), policy or "unreadable", APPROVAL)}


def audit_drift(path, url, host=None, run=None):
    """The `--audit` row, or None. GitHub is asked only when a job names one
    of its machines."""
    slug = _SLUG_RE.search(url or "")
    lines = paid_lines(path, host=host, run=run) if slug else []
    if not lines:
        return None
    visibility, why = visibility_of(slug.group(1), run=run)
    if visibility is None:
        return {"kind": "unverified-visibility", "detail": "%s: %s" % (slug.group(1), why)}
    if visibility == "public":
        return None
    return {"kind": "private-on-paid-runner",
            "detail": "%s is private and asks for GitHub's paid machines: %s (use an own runner)"
                      % (slug.group(1), ", ".join(lines[:5]))}
