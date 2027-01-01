"""cli_stack_parts.py -- the list of what our shared stacks have (#1651).

Written from the sources, never by hand: every crate of ``STACKS`` with the
description of its ``Cargo.toml``, the newest release of its stack, and the
house projects whose ``Cargo.lock`` holds it. ``airuleset.py push`` makes
``rules/stack-parts.md`` anew before its checks (``refresh_for_push``);
``airuleset.py stack-parts`` prints it live, ``--write`` writes the file.

The injector brings the file into a session of a house project when it opens a
ticket, writes a design or makes a crate (``hooks/situational-triggers.conf``);
``gates/stackparts.py`` checks that a design answers it.
"""
import base64
import json
import os
import re
import subprocess
import sys
import time
import tomllib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

OWNER = "zbynekdrlik"
REPO_DIR = Path(__file__).resolve().parent
LIST_FILE = "rules/stack-parts.md"
# stack: what it is for, and what its crates do not say themselves
STACKS = {
    "wstack": "around a page; the page needs Leptos 0.8",
    "astack": "sound, in the sound thread; it knows nothing of pages",
    "vstack": "picture: switching, capture, encoding, display",
    "dstack": "Dante; a program embeds `dlink`. The PTP clock is `dsync`'s, asked for through `dstack`",
    "nstack": "network video (NDI): a library file of its release that a program opens at run time, "
              "from Rust with `av-ndi` of `vstack`. Private, airuleset gives the access",
}
# not a part: vendored code, test pages, fuzzing, proofs, bindings for C, the inside of an application
_INTERNAL_DIR = re.compile(r"(?:^|/)(?:vendor|third_party|fuzz|pages|proof|tests?|e2e|examples|target)(?:/|$)")
_INTERNAL_NAME = re.compile(r"-(?:ffi|sys|c|fuzz|config|ui)$")
_TICKET_NOTE = re.compile(r"\s*\([^()]*#\d+[^()]*\)|^(?:Issue|issue) \d+[^:]*:\s*")
_LOCK_SOURCE = re.compile(r'name = "([\w-]+)"\nversion = "[^"]*"\nsource = "git\+https://github\.com/%s/(\w+)' % OWNER)
# the injector gives the list and rules/house-stack.md in one go: a longer list gets shorter lines
LIST_MAX = 8600
ABOUT_WIDTHS = (90, 75, 60, 45)
USERS_SHOWN = 2
WORKERS = 8

HEAD = """---
paths:
  - "**/Cargo.toml"
---

### Stack parts: what is written already

Made from the sources on %s by `airuleset.py stack-parts`; don't edit it.

A part that two projects need is written once, in its stack, and each project pins a release of it by a git tag. So look here before you write one:

- **It is here:** take it. What it lacks or does wrong is a ticket in the stack, not a copy at home.
- **It is not here, and another project has it or will need it:** it is written in the stack, or moves there with its tests. Agree on it with the stack's session; airuleset links you. The move is done when each application has deleted its own copy.
- **Nobody else needs it:** write it at home.

A design says which of the three it is for each part, in a line that replaces `Shared-benefit:`. It names a part or a stack; when nothing is taken, the stack you looked in:

`Stack parts: taken: wstack-page, av-ndi; new in vstack: layers on the card, wall-songs needs them too; at home: the scenes of this wall, no stack has them`

The question that puts a design before the owner says the same in plain Slovak, in a line `Spoločné časti:`. They want to see it without asking.
"""


def _gh(path, raw=False, run=None):
    """Parsed JSON of `gh api <path>` (the text with `raw`); raises RuntimeError."""
    argv = ["gh", "api", path] + (["-H", "Accept: application/vnd.github.raw"] if raw else [])
    r = (run or subprocess.run)(argv, capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        raise RuntimeError("gh api %s: %s" % (path, (r.stderr or "").strip()[:160]))
    return r.stdout if raw else json.loads(r.stdout)


def clean_about(text):
    """A crate's description in one line, without its ticket numbers."""
    return re.sub(r"\s+", " ", _TICKET_NOTE.sub("", text or "")).strip(" .")


def cut(text, width):
    if len(text) <= width:
        return text
    return text[:width].rsplit(" ", 1)[0].rstrip(",;:(. ") + " …"


def is_part(name, folder, about):
    return bool(about) and not _INTERNAL_DIR.search(folder) and not _INTERNAL_NAME.search(name)


def house_repos(rows):
    """{repo: branch} of the registered house projects that are no stack themselves."""
    out = {}
    for r in rows:
        repo = str(r.get("github_repo") or r.get("name") or "").rsplit("/", 1)[-1]
        if repo and repo not in STACKS and r.get("stack") == "house":
            out[repo] = r.get("work_branch") or r.get("default_branch") or "main"
    return out


def _stack_crates(stack, pool, run):
    release = _gh("repos/%s/%s/releases/latest" % (OWNER, stack), run=run).get("tag_name") or ""
    tree = _gh("repos/%s/%s/git/trees/main?recursive=1" % (OWNER, stack), run=run)["tree"]
    paths = [t["path"] for t in tree if t["path"].endswith("Cargo.toml")
             and not _INTERNAL_DIR.search(os.path.dirname(t["path"]))]

    def one(path):
        got = _gh("repos/%s/%s/contents/%s" % (OWNER, stack, path), run=run)
        pkg = tomllib.loads(base64.b64decode(got["content"]).decode("utf-8")).get("package") or {}
        about = pkg.get("description")
        return pkg.get("name") or "", os.path.dirname(path), clean_about(about if isinstance(about, str) else "")

    crates = [{"name": n, "about": a} for n, folder, a in pool.map(one, paths) if n and is_part(n, folder, a)]
    return {"stack": stack, "release": release, "crates": crates}


def _users(repos, pool, run):
    """{(stack, crate): [repo, ...]}; a project without a lock file uses nothing."""
    def one(item):
        repo, branch = item
        try:
            return repo, _gh("repos/%s/%s/contents/Cargo.lock?ref=%s" % (OWNER, repo, branch), raw=True, run=run)
        except RuntimeError:
            return repo, ""

    users = {}
    for repo, lock in pool.map(one, sorted(repos.items())):
        for crate, stack in set(_LOCK_SOURCE.findall(lock)):
            users.setdefault((stack, crate), []).append(repo)
    return users


def collect(rows, run=None):
    """[{stack, release, crates: [{name, about, users}]}]; raises when a stack cannot be read."""
    with ThreadPoolExecutor(WORKERS) as pool:
        stacks = [_stack_crates(s, pool, run) for s in STACKS]
        users = _users(house_repos(rows), pool, run)
    for s in stacks:
        for c in s["crates"]:
            c["users"] = users.get((s["stack"], c["name"]), [])
    return stacks


def render(stacks, day):
    for width in ABOUT_WIDTHS:
        text = _render(stacks, day, width)
        if len(text) <= LIST_MAX:
            break
    return text


def _render(stacks, day, width):
    lines = [HEAD % day]
    for s in stacks:
        lines.append("**%s** %s: %s" % (s["stack"], s["release"], STACKS[s["stack"]]))
        for c in s["crates"]:
            used = c["users"]
            who = ", ".join(used[:USERS_SHOWN]) + (", …" if len(used) > USERS_SHOWN else "")
            lines.append("- `%s`: %s%s" % (c["name"], cut(c["about"], width), " [%s]" % who if who else ""))
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def part_names(text):
    """The names of the parts a rendered list holds."""
    return set(re.findall(r"(?m)^- `([\w-]+)`:", text or ""))


def _without_day(text):
    return re.sub(r"(?m)^Made from the sources on .*$", "", text or "")


def _rows():
    return json.loads((REPO_DIR / "projects-registry.json").read_text(encoding="utf-8"))


def write_list(repo_dir=REPO_DIR, run=None, day=None):
    """Write the list; True when something else than its date changed."""
    path = Path(repo_dir) / LIST_FILE
    old = path.read_text(encoding="utf-8") if path.exists() else ""
    new = render(collect(_rows(), run=run), day or time.strftime("%-d.%-m.%Y"))
    if _without_day(new) == _without_day(old):
        return False
    path.write_text(new, encoding="utf-8")
    return True


def refresh_for_push(repo_dir=REPO_DIR, run=None):
    """`push` ships the list as the stacks are now: made anew and committed.
    Without the network the release goes on with the list it has, and says so."""
    if os.environ.get("PYTEST_CURRENT_TEST") and run is None:
        return None
    try:
        changed = write_list(repo_dir, run=run)
    except (RuntimeError, OSError, ValueError, KeyError, subprocess.TimeoutExpired) as e:
        print("  Stack parts: NOT renewed (%s); the release carries the list it has." % e, file=sys.stderr)
        return None
    if changed:
        for argv in (["add", LIST_FILE],
                     ["commit", "-q", "-m", "chore: the list of the stacks' parts, made anew (ref issue 1651) [no-test: data]",
                      "--", LIST_FILE]):
            subprocess.run(["git", "-C", str(repo_dir)] + argv, check=True, stdin=subprocess.DEVNULL)
    print("  Stack parts: %s." % ("renewed and committed" if changed else "unchanged"))
    return changed


def register_parser(sub):
    p = sub.add_parser("stack-parts", help="What our shared stacks have, read live from their sources (#1651)")
    p.add_argument("--write", action="store_true", help="write " + LIST_FILE)


def cmd_stack_parts(args):
    if getattr(args, "write", False):
        print("stack-parts: %s %s" % (LIST_FILE, "written" if write_list() else "unchanged"))
    else:
        print(render(collect(_rows()), time.strftime("%-d.%-m.%Y")))
    return 0
