"""Rules for one area of a project, in agy (#1631): Claude Code loads a file of `.claude/rules/` when it reads
a file that the rule's `paths:` name, agy knows only its own rule folder. `for_file` gives the rules of a file,
`always` those without `paths:`; each once in a conversation, which the caller's `seen` list remembers."""
import json
import re
from pathlib import Path

MAX = 24_000                  # bytes of one rule; the end of a longer one is left to the model
_HEAD = re.compile(r"\A---[ \t]*\n(.*?)^---[ \t]*\n", re.S | re.M)


def pattern(glob):
    """The glob of a rule as a regex: `**/` any folders, `*` within one name, `{a,b}` either."""
    out, i, depth = "", 0, 0
    while i < len(glob):
        if glob.startswith("**/", i):
            out, i = out + r"(?:.*/)?", i + 3
        elif glob.startswith("**", i):
            out, i = out + ".*", i + 2
        else:
            c = glob[i]
            depth += (c == "{") - (c == "}" and depth > 0)
            out += {"*": "[^/]*", "?": "[^/]", "{": "(?:", "}": ")"}.get(c) or ("|" if c == "," and depth else re.escape(c))
            i += 1
    return re.compile(out + r"\Z")


def paths(text):
    """The `paths:` of a rule's header, None when it has none."""
    head = _HEAD.match(text)
    lines = head[1].splitlines() if head else []
    at = next((i for i, ln in enumerate(lines) if ln.startswith("paths:")), None)
    if at is None:
        return None
    inline = lines[at][6:].strip()
    items = inline.strip("[]").split(",") if inline else []
    for ln in lines[at + 1:]:
        m = re.match(r"\s*-\s+(.+)", ln)
        if not m:
            break
        items.append(m[1])
    return [p for p in (i.strip().strip("\"'") for i in items) if p]


def _rules(project, home):
    for folder in (Path(project) / ".claude/rules", Path(home) / ".claude/rules"):
        for f in sorted(folder.rglob("*.md")) if folder.is_dir() else []:
            try:
                yield f, f.read_text(encoding="utf-8", errors="replace")
            except OSError:            # airuleset:script-ok a rule that cannot be read is not handed over
                continue


def _give(f, text, seen, why):
    if str(f) in seen:
        return None
    seen.append(str(f))
    body = _HEAD.sub("", text, count=1).strip().encode()
    more = "" if len(body) <= MAX else "\n[… the rest of this rule is in %s, read it before you change this area]" % f
    return "Rule %s (%s):\n\n%s%s" % (f, why, body[:MAX].decode("utf-8", "ignore"), more)


def always(project, home, seen):
    return [t for t in (_give(f, text, seen, "for the whole project") for f, text in _rules(project, home)
                        if paths(text) is None) if t]


def for_file(project, home, name, seen):
    """The rules for the file `name` (absolute, or relative to the project)."""
    try:
        rel = Path(project, name).resolve().relative_to(Path(project).resolve()).as_posix()
    except ValueError:                 # a file of another folder has no rules here
        return []
    return [t for t in (_give(f, text, seen, "for files like %s" % rel) for f, text in _rules(project, home)
                        if any(pattern(p).match(rel) for p in paths(text) or [])) if t]


def load(path):
    try:
        seen = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):      # airuleset:script-ok the first rule of a conversation
        return []
    return seen if isinstance(seen, list) else []


def save(path, seen):
    path.write_text(json.dumps(seen), encoding="utf-8")
