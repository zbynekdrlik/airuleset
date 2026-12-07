"""#1448 — the av-rig services rule, linked ONLY into audio/video rig checkouts.

Owner 7.12.2026: the rule "plati pre projekty tykajuce sa audiovideo rigu, aby
nezacalo odoo alebo nejaka marekova skola mat sekciu v dcontrolleri". The scope
is therefore per PROJECT, never per account: ``newlevel`` holds camera-box
(rig) next to odoo-slovnormal / tv-manager / voiceagent (not rig).

The ONE declared list is ``"domain": "av-rig"`` on a ``projects-registry.json``
row. ``install`` (run as each account) links ``rules/av-rig-services.md`` into
``<checkout>/.claude/rules/`` of every rig row this account owns on this box and
adds the path to the checkout's local ``.git/info/exclude``, so no project repo
changes. A managed link (one pointing into this repo's ``rules/``) left in a
checkout whose row is no longer rig is removed. A regular file or a foreign
symlink is never touched: it is reported loudly instead.

Pure functions over (user, host_keys, home, registry) so tests run on a fake
tree; ``maybe_link_rig_rules`` is the never-raising ``cmd_install`` step.
"""
import json
import os
import sys
from pathlib import Path

REPO_DIR = Path(__file__).resolve().parent
RULE_NAME = "av-rig-services.md"
DOMAIN = "av-rig"
EXCLUDE_LINE = "/.claude/rules/" + RULE_NAME


def rule_source(repo_dir=REPO_DIR):
    return Path(repo_dir) / "rules" / RULE_NAME


def is_managed_link(link, repo_dir=REPO_DIR):
    """True when ``link`` is a symlink pointing into ``<repo_dir>/rules/`` (a
    dangling one too): the only shape this step may replace or remove."""
    link = Path(link)
    if not link.is_symlink():
        return False
    try:
        raw = os.readlink(link)
    except OSError:
        return False
    target = os.path.realpath(os.path.join(str(link.parent), raw))
    rules = os.path.realpath(str(Path(repo_dir) / "rules"))
    return target.startswith(rules + os.sep)


def _checkout(row, home):
    p = str(row.get("path") or "")
    if not p:
        return None
    if p.startswith("~/"):
        return Path(home) / p[2:]
    return Path(p) if os.path.isabs(p) else Path(home) / p


def is_install_link(link, repo_dir=REPO_DIR):
    """The governance view: a managed link of THIS checkout, or one an
    airuleset checkout of another account made (``.../airuleset/rules/<rule>``).
    Install itself only ever replaces or removes ``is_managed_link``."""
    link = Path(link)
    if is_managed_link(link, repo_dir):
        return True
    try:
        raw = os.readlink(link) if link.is_symlink() else ""
    except OSError:
        return False
    return raw.endswith(os.sep + os.path.join("airuleset", "rules", RULE_NAME))


def own_checkouts(user, host_keys, home, registry):
    """``[(row, checkout, is_rig)]`` for every row of ``user`` on this box
    whose checkout is a git checkout under this account. One real path
    appears once; a rig row wins a clash, so two rows naming one checkout
    never flip the link on alternate installs.

    Lane worktrees (``<co>/.claude/worktrees/*``) get no link on purpose:
    Claude Code 2.1.332 skips the main checkout's ``.claude/rules`` for a
    nested worktree session, but an excluded file in a lane reads as
    non-regenerable ignored data to the disk-guard reclaim gate (#1380) and
    would pin every rig lane forever."""
    by_path = {}
    for row in registry or []:
        if not isinstance(row, dict) or row.get("account") != user:
            continue
        if row.get("host") not in host_keys:
            continue
        co = _checkout(row, home)
        if co is None or not (co / ".git").exists():
            continue
        is_rig = row.get("domain") == DOMAIN
        key = os.path.realpath(str(co))
        if key not in by_path or (is_rig and not by_path[key][2]):
            by_path[key] = (row, co, is_rig)
    return list(by_path.values())


def _info_dir(checkout):
    """The checkout's git ``info/`` dir: ``.git/info`` for a plain checkout,
    the common dir's ``info`` for a linked worktree (``.git`` is a file)."""
    dot = Path(checkout) / ".git"
    if dot.is_dir():
        return dot / "info"
    text = dot.read_text(encoding="utf-8").strip()
    if not text.startswith("gitdir:"):
        raise ValueError("%s: not a gitdir pointer" % dot)
    gitdir = Path(text[len("gitdir:"):].strip())
    if not gitdir.is_absolute():
        gitdir = (Path(checkout) / gitdir).resolve()
    common = gitdir / "commondir"
    if common.is_file():
        c = Path(common.read_text(encoding="utf-8").strip())
        gitdir = c if c.is_absolute() else (gitdir / c).resolve()
    return gitdir / "info"


def ensure_exclude(checkout):
    """Add ``EXCLUDE_LINE`` to the checkout's ``info/exclude`` once. True =
    the file was changed."""
    info = _info_dir(checkout)
    exclude = info / "exclude"
    text = exclude.read_text(encoding="utf-8") if exclude.is_file() else ""
    if EXCLUDE_LINE in text.splitlines():
        return False
    info.mkdir(parents=True, exist_ok=True)
    if text and not text.endswith("\n"):
        text += "\n"
    exclude.write_text(text + EXCLUDE_LINE + "\n", encoding="utf-8")
    return True


def link_one(checkout, repo_dir=REPO_DIR):
    """Link the rule into one rig checkout. Returns a report line."""
    src = rule_source(repo_dir)
    link = Path(checkout) / ".claude" / "rules" / RULE_NAME
    for d in (link.parent.parent, link.parent):
        if d.is_symlink():  # the link would land outside the checkout, past its exclude
            return "  WARN: rig rule: %s is a symlink, rule not linked there" % d
    if link.is_symlink() and not is_managed_link(link, repo_dir):
        return "  WARN: rig rule: %s is a foreign symlink -> %s, left as is" % (
            link, os.readlink(link))
    if link.exists() and not link.is_symlink():
        return "  WARN: rig rule: %s is a regular file (the project's own), left as is" % link
    excl = ensure_exclude(checkout)
    if link.is_symlink() and os.readlink(link) == str(src):
        return "  OK rig rule: %s%s" % (link, " (exclude added)" if excl else "")
    if link.is_symlink():
        link.unlink()
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(src)
    return "  Linked:    %s -> %s" % (link, src)


def unlink_one(checkout, repo_dir=REPO_DIR):
    """Remove a managed link from a checkout that is no longer rig. Returns a
    report line, or None when there is nothing of ours there."""
    link = Path(checkout) / ".claude" / "rules" / RULE_NAME
    if not is_managed_link(link, repo_dir):
        return None
    link.unlink()
    return "  Unlinked:  %s (project is no longer av-rig)" % link


def sync(user, host_keys, home, registry, repo_dir=REPO_DIR):
    """Link/unlink across this account's checkouts. Returns report lines; a
    per-checkout failure is reported and never stops the others."""
    lines = []
    for row, co, is_rig in own_checkouts(user, host_keys, home, registry):
        try:
            line = link_one(co, repo_dir) if is_rig else unlink_one(co, repo_dir)
        except (OSError, ValueError) as exc:
            line = "  WARN: rig rule: %s (%s): %s" % (row.get("name"), co, exc)
        if line:
            lines.append(line)
    return lines


def _load_registry(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError("%s: not a list" % path)
    return data


def maybe_link_rig_rules(user=None, host_keys=None, home=None,
                         registry_path=None, repo_dir=REPO_DIR):
    """The ``cmd_install`` step. Never raises: a failure prints one loud line
    to stderr and install continues. Under pytest with no injected home it is
    inert (#1196): an install test must never link into the box's real
    checkouts."""
    if home is None and os.environ.get("PYTEST_CURRENT_TEST"):
        return
    try:
        import pwd
        pw = pwd.getpwuid(os.getuid())
        user = user or pw.pw_name
        home = home or os.path.expanduser("~")  # an isolated test HOME holds no checkouts
        if host_keys is None:
            from watchdog.checkout_freshness import _registry_host_keys
            host_keys = _registry_host_keys(user)
        registry = _load_registry(registry_path or Path(repo_dir) / "projects-registry.json")
        for line in sync(user, host_keys, home, registry, repo_dir):
            print(line)
    except Exception as exc:  # noqa: BLE001 — an install step must never abort install
        print("  WARN: av-rig rule step failed (non-fatal, #1448): %s: %s"
              % (type(exc).__name__, exc), file=sys.stderr)
