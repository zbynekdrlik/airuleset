"""Rules for one area of a project, in agy (#1631): Claude Code loads a file of `.claude/rules/` when it reads
a file that the rule's `paths:` name, agy knows only its own rule folder. `for_file` gives the rules of a file,
`always` those without `paths:`, and the project's `CLAUDE.md` when it has no file that agy reads itself (#1639);
each once in a conversation, which the caller's `seen` list remembers. What `claudeMdExcludes` names stays out."""
import json
import os
import re
from pathlib import Path

MAX = 24_000                  # bytes of one rule; the end of a longer one is left to the model
_HEAD = re.compile(r"\A---[ \t]*\n(.*?)^---[ \t]*\n", re.S | re.M)


def pattern(glob):
    """The glob of a rule as a regex: `**/` any folders, `*` within one name, `{a,b}` either, `[ab]` one of them.
    Without a slash it is for files in any folder, with one at its start for the project's own folder."""
    glob = glob[1:] if glob.startswith("/") else glob if "/" in glob else "**/" + glob
    out, i, depth = "", 0, 0
    while i < len(glob):
        if glob.startswith("**/", i):
            out, i = out + r"(?:.*/)?", i + 3
        elif glob.startswith("**", i):
            out, i = out + ".*", i + 2
        else:
            c, one = glob[i], re.match(r"\[([!^]?)([^\]/]+)\]", glob[i:])
            if one:
                out, i = out + "[%s%s]" % ("^/" if one[1] else "", re.escape(one[2]).replace("\\-", "-")), i + one.end()
                continue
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
    end = next((i for i, ln in enumerate(lines[at + 1:], at + 1) if re.match(r"[^\s\-\]#]", ln)), len(lines))
    out = []
    for ln in [lines[at][6:], *lines[at + 1:end]]:
        ln = re.sub(r"^\s*-\s+|(^|\s)#.*", "", ln)
        for quoted, single, bare in re.findall(r"""\"([^\"]+)\"|'([^']+)'|((?:\{[^}]*\}|\[[^\]\s,]+\](?=[^\s,])|[^\s,\[\]"'])+)""", ln):
            out.append(quoted or single or bare)
    return out


def _left_out(project, home):
    """The `claudeMdExcludes` of the account and the project, for a path without its first slash."""
    out = []
    for f in (Path(home) / ".claude/settings.json", Path(project) / ".claude/settings.json", Path(project) / ".claude/settings.local.json"):
        try:
            globs = json.loads(f.read_text(encoding="utf-8")).get("claudeMdExcludes")
        except (OSError, ValueError, AttributeError):      # airuleset:script-ok it leaves nothing out
            continue
        out += [pattern(g) for g in globs if isinstance(g, str)] if isinstance(globs, list) else []
    return out


def _rules(project, home):
    left_out = _left_out(project, home)
    for folder in (Path(project) / ".claude/rules", Path(home) / ".claude/rules"):
        for f in sorted(folder.rglob("*.md")) if folder.is_dir() else []:
            if any(p.match(str(f)[1:]) for p in left_out):
                continue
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
    main = Path(project) / "CLAUDE.md"
    first = [(main, main.read_text(encoding="utf-8", errors="replace"))] if main.is_file() and not any(
        (Path(project) / name).exists() for name in ("AGENTS.md", "GEMINI.md")) else []
    return [t for t in (_give(f, text, seen, "for the whole project") for f, text in [*first, *_rules(project, home)]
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
    tmp = path.with_suffix(".%d.tmp" % os.getpid())      # several tools may end at once
    tmp.write_text(json.dumps(seen), encoding="utf-8")
    tmp.replace(path)
