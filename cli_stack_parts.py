"""cli_stack_parts.py -- the list of what our shared stacks have (#1651).

Written from the sources, never by hand: every crate of ``STACKS`` at its
newest release, with the description of its ``Cargo.toml``, and the house
projects whose ``Cargo.lock`` files hold it; then the crates one project takes
from another that is no stack. ``airuleset.py push`` makes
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
    "astack": "sound, in the sound thread: also hosting plug-ins and showing their windows, our own in place of bought "
              "ones, and running a trained network. It knows nothing of pages",
    "vstack": "picture: switching, capture, encoding, display",
    "dstack": "Dante; a program embeds `dlink`. The PTP clock is `dsync`'s, asked for through `dstack`",
    "nstack": "network video (NDI), from Rust on Linux with `av-ndi` of `vstack`. Private, airuleset gives the access",
}
# a private repository's own words are not published by an unattended commit
FIXED_PARTS = {"nstack": {"nstack": "a library file of its release, which a program opens at run time"}}
NOT_LISTED = ("dsync",)   # reached only through dstack (owner, #1280)
# not a part: vendored code, test pages, fuzzing, proofs, bindings for C, the inside of an application
_INTERNAL_DIR = re.compile(r"(?:^|/)(?:vendor|third_party|fuzz|pages|proof|tests?|e2e|examples|target)(?:/|$)")
_INTERNAL_NAME = re.compile(r"-(?:ffi|sys|c|fuzz|config|ui)$")
_TICKET_NOTE = re.compile(r"\s*\([^()]*#\d+[^()]*\)|^(?:Issue|issue) \d+[^:]*:\s*")
_LOCK_SOURCE = re.compile(r'name = "([\w-]+)"\nversion = "[^"]*"\nsource = "git\+https://github\.com/%s/([\w.-]+?)(?:\.git)?[?#"]' % OWNER)
_PART = re.compile(r"(?m)^- `([\w-]+)`(?: \([^)]*\))?:")
# the injector gives the list and rules/house-stack.md in one go: a longer list gets shorter lines
LIST_MAX = 9000
ABOUT_WIDTHS = (90, 75, 60, 45)
USERS_SHOWN = 2
WORKERS = 8

HEAD = """---
paths:
  - "**/Cargo.toml"
---

### Stack parts: what is written already

Made from the sources on %s by `airuleset.py stack-parts`; don't edit it.

A part that two projects need is written once, in its stack, and each project pins a release of it by a git tag (take the newest, releases come often). So look here before you write one:

- **It is here:** take it. What it lacks or does wrong is a ticket in the stack, not a copy at home.
- **It is not here, and another project has it or will need it:** it is written in the stack, or moves there with its tests. Look at the stack's open tickets, it may be on its way, and agree on it with the stack's session. The move is done when each application has deleted its own copy.
- **No other project has it or needs it:** write it at home. You see only your own project, so ask airuleset when you are not sure; it sees them all and links you.

In a project of the house stack a design says which of the three it is for each part, in a line that replaces `Shared-benefit:`. It names a part or a stack, also when nothing is taken:

`Stack parts: taken: wstack-page, wstack-look; new in vstack: films and letters, wall-songs has them today; at home: the scenes of this wall, no other project has or needs them`

The question that puts a design before the owner says the same in plain Slovak, in a line `Spoločné časti:`. They want to see it without asking.

`Linux` or `Windows` beside a part: it, or a piece of it, runs only there. In brackets: who uses it, to read how.
"""


class NotThere(RuntimeError):
    """GitHub answered 404."""


def _gh(path, raw=False, run=None):
    """Parsed JSON of `gh api <path>` (the text with `raw`); raises RuntimeError."""
    argv = ["gh", "api", path] + (["-H", "Accept: application/vnd.github.raw"] if raw else [])
    r = (run or subprocess.run)(argv, capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        why = (r.stderr or "").strip()[:160]
        raise (NotThere if "HTTP 404" in why else RuntimeError)("gh api %s: %s" % (path, why))
    return r.stdout if raw else json.loads(r.stdout)


def _tree(repo, ref, run):
    """The paths of a repository; an incomplete answer is no answer."""
    got = _gh("repos/%s/%s/git/trees/%s?recursive=1" % (OWNER, repo, ref), run=run)
    if got.get("truncated") or not got.get("tree"):
        raise RuntimeError("%s: GitHub gave only a part of its files" % repo)
    return {t["path"] for t in got["tree"]}


def clean_about(text):
    """A crate's description in one line, without its ticket numbers."""
    return re.sub(r"\s+", " ", _TICKET_NOTE.sub("", text or "")).strip(" .")


def cut(text, width):
    if len(text) <= width:
        return text
    return text[:width].rsplit(" ", 1)[0].rstrip(",;:(. ") + " …"


def only_on(lib):
    """`Linux` / `Windows` when the crate, or some of its modules, are built only there."""
    linux, windows = (re.search(r"#!?\[cfg\((?:%s)\)\]" % c, lib) for c in
                      (r'target_os = "linux"|unix', r'target_os = "windows"|windows'))
    return "" if bool(linux) == bool(windows) else "Linux" if linux else "Windows"


def house_repos(rows):
    """{repo: branch} of the registered house projects that are no stack themselves."""
    out = {}
    for r in rows:
        repo = str(r.get("github_repo") or r.get("name") or "").rsplit("/", 1)[-1]
        if repo and repo not in STACKS and r.get("stack") == "house":
            out[repo] = r.get("work_branch") or r.get("default_branch") or "main"
    return out


def _stack_crates(stack, pool, run):
    """One stack at its newest release; `silent` names the crates that say nothing about themselves."""
    release = _gh("repos/%s/%s/releases/latest" % (OWNER, stack), run=run).get("tag_name")
    if not release:
        raise RuntimeError("%s: no release" % stack)
    if stack in FIXED_PARTS:
        return {"stack": stack, "release": release, "silent": [],
                "crates": [{"name": n, "about": a, "marks": []} for n, a in FIXED_PARTS[stack].items()]}
    paths = _tree(stack, release, run)
    folders = sorted(os.path.dirname(p) for p in paths
                     if p.endswith("/Cargo.toml") and not _INTERNAL_DIR.search(os.path.dirname(p)))

    def one(folder):
        where = "repos/%s/%s/contents/%s/%%s?ref=%s" % (OWNER, stack, folder, release)
        got = _gh(where % "Cargo.toml", run=run)
        pkg = tomllib.loads(base64.b64decode(got["content"]).decode("utf-8")).get("package") or {}
        name, about = pkg.get("name") or "", pkg.get("description")
        if not name or _INTERNAL_NAME.search(name):
            return None
        lib = _gh(where % "src/lib.rs", raw=True, run=run) if folder + "/src/lib.rs" in paths else ""
        marks = (["program"] if folder + "/src/main.rs" in paths else []) + [m for m in [only_on(lib)] if m]
        return {"name": name, "about": clean_about(about if isinstance(about, str) else ""), "marks": marks}

    found = [c for c in pool.map(one, folders) if c]
    crates = [c for c in found if c["about"]]
    if not crates:
        raise RuntimeError("%s: not one part found in %s" % (stack, release))
    return {"stack": stack, "release": release, "crates": crates, "silent": [c["name"] for c in found if not c["about"]]}


def _taken(repos, pool, run):
    """{(source repo, crate): [repo, ...]} from every lock file of the projects."""
    def one(item):
        repo, branch = item
        try:
            locks = [p for p in _tree(repo, branch, run) if os.path.basename(p) == "Cargo.lock" and not _INTERNAL_DIR.search(p)]
        except NotThere:      # registered, and its repository is gone
            return repo, ""
        return repo, "\n".join(_gh("repos/%s/%s/contents/%s?ref=%s" % (OWNER, repo, p, branch), raw=True, run=run)
                               for p in sorted(locks))

    taken = {}
    for repo, lock in pool.map(one, sorted(repos.items())):
        for crate, source in set(_LOCK_SOURCE.findall(lock)):
            if source != repo and source not in NOT_LISTED:
                taken.setdefault((source, crate), []).append(repo)
    return taken


def collect(rows, run=None):
    """({stacks: [{stack, release, crates, silent}], elsewhere: {repo: {crate: [user]}}}); raises
    when something could not be read: half a list is worse than the one of yesterday."""
    with ThreadPoolExecutor(WORKERS) as pool:
        stacks = [_stack_crates(s, pool, run) for s in STACKS]
        taken = _taken(house_repos(rows), pool, run)
    for s in stacks:
        for c in s["crates"]:
            c["users"] = taken.get((s["stack"], c["name"]), [])
    elsewhere = {}
    for (source, crate), users in sorted(taken.items()):
        if source not in STACKS:
            elsewhere.setdefault(source, {})[crate] = users
    return {"stacks": stacks, "elsewhere": elsewhere}


def _who(users):
    return " [%s%s]" % (", ".join(users[:USERS_SHOWN]), ", …" if len(users) > USERS_SHOWN else "") if users else ""


def render(found, day):
    for width in ABOUT_WIDTHS:
        text = _render(found, day, width)
        if len(text) <= LIST_MAX:
            break
    return text


def _render(found, day, width):
    lines = [HEAD % day]
    for s in found["stacks"]:
        lines.append("**%s** %s: %s" % (s["stack"], s["release"], STACKS[s["stack"]]))
        for c in s["crates"]:
            marks = " (%s)" % ", ".join(c["marks"]) if c["marks"] else ""
            lines.append("- `%s`%s: %s%s" % (c["name"], marks, cut(c["about"], width), _who(c["users"])))
        lines.append("")
    if found["elsewhere"]:
        lines.append("**Shared from another repository, not in a stack** (one more user of such a part is the reason to move it):")
        for source, crates in found["elsewhere"].items():
            users = sorted({u for us in crates.values() for u in us})
            lines.append("- %s: %s%s" % (source, ", ".join("`%s`" % c for c in crates), _who(users)))
    return "\n".join(lines).rstrip() + "\n"


def part_names(text):
    """The names of the parts a rendered list holds."""
    return set(_PART.findall(text or ""))


def _by_stack(text):
    """{stack: number of its parts} in a rendered list."""
    return {m.group(1): len(_PART.findall(m.group(2)))
            for m in re.finditer(r"(?ms)^\*\*(\w+)\*\* \S+: (.*?)(?=^\*\*|\Z)", text or "")}


def _without_day(text):
    return re.sub(r"(?m)^Made from the sources on .*$", "", text or "")


def _rows():
    return json.loads((REPO_DIR / "projects-registry.json").read_text(encoding="utf-8"))


def write_list(repo_dir=REPO_DIR, run=None, day=None, force=False):
    """Write the list; True when something else than its date changed. A stack that lost more
    than a third of its parts is a fault of the reading until somebody has looked (`force`)."""
    path = Path(repo_dir) / LIST_FILE
    old = path.read_text(encoding="utf-8") if path.exists() else ""
    found = collect(_rows(), run=run)
    new = render(found, day or time.strftime("%-d.%-m.%Y"))
    had, has = _by_stack(old), _by_stack(new)
    lost = ["%s %d of %d" % (s, has.get(s, 0), n) for s, n in had.items() if s in STACKS and has.get(s, 0) * 3 < n * 2]
    if lost and not force:
        raise RuntimeError("parts left: %s; look, then `airuleset.py stack-parts --write --force`" % ", ".join(lost))
    for s in found["stacks"]:
        if s["silent"]:
            print("  Stack parts: %s has crates without a description, not listed: %s" % (s["stack"], ", ".join(s["silent"])))
    if _without_day(new) == _without_day(old):
        return False
    path.write_text(new, encoding="utf-8")
    return True


def refresh_for_push(repo_dir=REPO_DIR, run=None):
    """`push` ships the list as the stacks are now: made anew and committed on main.
    Whatever goes wrong, the release goes on with the list it has, and says so."""
    # some tests of `push` clear the environment, so the variable alone does not tell
    if run is None and ("unittest" in sys.modules or os.environ.get("PYTEST_CURRENT_TEST")):
        return None

    def git(*argv):
        return subprocess.run(["git", "-C", str(repo_dir)] + list(argv), check=True, capture_output=True, text=True,
                              stdin=subprocess.DEVNULL, timeout=60).stdout

    path = Path(repo_dir) / LIST_FILE
    before = path.read_bytes() if path.exists() else None
    try:
        if git("symbolic-ref", "--short", "HEAD").strip() != "main":
            raise RuntimeError("the checkout is not on main")
        write_list(repo_dir, run=run)
        changed = bool(git("status", "--porcelain", "--", LIST_FILE).strip())
        if changed:
            git("commit", "-q", "-m", "chore: the list of the stacks' parts, made anew (ref issue 1651) [no-test: data]",
                "--", LIST_FILE)
    except Exception as e:  # airuleset:script-ok a release never stops over this list, it says so
        if before is not None and path.read_bytes() != before:
            path.write_bytes(before)
        print("  Stack parts: NOT renewed (%s); the release carries the list it has."
              % (str(getattr(e, "stderr", "") or e).strip()[:300] or type(e).__name__), file=sys.stderr)
        return None
    print("  Stack parts: %s." % ("renewed and committed" if changed else "unchanged"))
    return changed


def register_parser(sub):
    p = sub.add_parser("stack-parts", help="What our shared stacks have, read live from their sources (#1651)")
    p.add_argument("--write", action="store_true", help="write " + LIST_FILE)
    p.add_argument("--force", action="store_true", help="with --write: also when a stack lost many parts")


def cmd_stack_parts(args):
    try:
        if getattr(args, "write", False):
            print("stack-parts: %s %s" % (LIST_FILE, "written" if write_list(force=args.force) else "unchanged"))
        else:
            print(render(collect(_rows()), time.strftime("%-d.%-m.%Y")))
    except (RuntimeError, OSError, subprocess.TimeoutExpired) as e:
        print("stack-parts: %s\nThe list of the last release: ~/.claude/%s" % (e, LIST_FILE), file=sys.stderr)
        return 1
    return 0
