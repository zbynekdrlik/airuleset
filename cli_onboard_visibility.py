"""cli_onboard_visibility.py — public or private is the owner's word (#1518).

airuleset used to create every repository with a fixed ``--private``. GitHub
bills its own machines in private repositories only, so each one nobody chose
could cost money or be refused for the account's billing. A new repository now
needs an explicit choice, with no default: a wrong ``public`` cannot be taken
back, a wrong ``private`` costs. ``audit_drift`` names a private project whose
workflows still ask for GitHub's machines; our own runners are free there.
"""
import json
import re

from cli_onboard_exec import _exec

CHOICES = ("public", "private")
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
