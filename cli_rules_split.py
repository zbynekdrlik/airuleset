"""airuleset.py rules-split: keep a project's `.claude/rules/*.md` small enough to be read (#1505).

Claude Code gives Claude only the start of a rule file: 40,000 characters on a
200K context window, 150,000 on a 1M window. New lessons are added at the end,
so in a longer file they never arrive. For every rule over the limit this tool

  * keeps the full text in `.claude/rules-reference/<same path>`, which Claude
    Code does not load by itself;
  * leaves in the rule its frontmatter, its opening text, an index of the
    sections with their line numbers in the reference file, and the newest
    sections in full.

A later run, when the rule has grown over the limit again, puts the text that
was added or corrected in the rule into the reference file and rebuilds the
rule. How it tells that text apart: the rule carries one HTML comment with a
short hash of every block the tool wrote there. A block whose hash is listed is
an untouched copy; any other block was written by somebody since. A corrected
block replaces its old wording; a shortened one does not, so cutting text in
the rule never cuts the reference file.

Without `--apply` nothing is written. It never commits and writes only under
`.claude/rules/` and `.claude/rules-reference/`. Stdlib-only leaf (#433).
"""
import argparse
import hashlib
import heapq
import os
import re
import subprocess
import sys
import tempfile
from collections import Counter, namedtuple
from difflib import SequenceMatcher

LIMIT = 40000
RULES = os.path.join(".claude", "rules")
REFERENCE = os.path.join(".claude", "rules-reference")

HASH = 9                            # characters one block takes in the hash comment
ENTRY_WIDTHS = tuple(range(140, 49, -10))   # characters of one index entry; narrower only when needed
INDEX_SHARE = 0.7                   # of the room left after the opening text
SCAN_MAX = 8000                     # a section up to this long may stay without its parts
OPENING_MAX = 6000                  # a longer opening ends earlier and the rest is indexed
OPEN_SECTION_OVER = 2500            # a section this long also gets its parts indexed

SIGNATURE = "# Full text of `%s`"
SIGNED_BY = " (kept by `airuleset.py rules-split`)"
NOTICE = ("The full text of this rule is in `%s`, which is not loaded automatically: before you "
          "change this area, grep that file for the topic, or take the line number from the index, "
          "and read that section there.")
NOTICE_RE = re.compile(r"The full text of this rule is in `\.claude/rules-reference/[^`]+`, which is not loaded")
INDEX_HEAD = "## Index of the full text (line number: section)"
NEWEST_HEAD = "## Newest sections, in full"
GAP = "[… the earlier parts of this section are in the reference file]"
ENTRY_RE = re.compile(r"\s*- \d+: ")
STATE_RE = re.compile(r"<!-- rules-split((?: [0-9a-f]{8})*) -->\s*")

FRONTMATTER = re.compile(r"\A\ufeff?---[ \t]*\r?\n(?:.*?\r?\n)??---[ \t]*(?:\r?\n|\Z)", re.S)
HEADING = re.compile(r"(#{1,6})[ \t]+\S")
BULLET = re.compile(r"(?:[-*+]|\d{1,3}[.)])[ \t]+\S")
FENCE = re.compile(r"[ \t]*(?:(?:[-*+]|\d{1,3}[.)])[ \t]+)?(`{3,}|~{3,})(.*)")

BOLD, ITEM = 7, 8       # ranks below the six heading levels
OPENS, INSIDE = 1, 2    # what a line is to a fenced code block; 0: nothing
Chunk = namedtuple("Chunk", "rank raw line")   # rank None: code, table: never a section


class Refused(Exception):
    """The run stops and nothing is written; the message says why."""


# ---------------------------------------------------------------- reading a rule

def split_frontmatter(text):
    m = FRONTMATTER.match(text)
    return (text[:m.end()], text[m.end():]) if m else ("", text)


def _lines(text):
    return re.findall(r"[^\n]*\n|[^\n]+", text)


def _fences(lines):
    """Per line: OPENS a fenced code block, is INSIDE one (closing line included),
    or 0. A fence that is never closed counts as text, or it would swallow the
    rest of the file."""
    out, i = [0] * len(lines), 0
    while i < len(lines):
        m = FENCE.match(lines[i])
        if m and not (m[1][0] == "`" and "`" in m[2]):
            close = re.compile(r"[ \t]*%s{%d,}\s*\Z" % (re.escape(m[1][0]), len(m[1])))
            end = next((j for j in range(i + 1, len(lines)) if close.match(lines[j])), None)
            if end is not None:
                out[i] = OPENS
                out[i + 1:end + 1] = [INSIDE] * (end - i)
                i = end
        i += 1
    return out


def _rank(line, opens_fence):
    heading = HEADING.match(line)
    if opens_fence:
        return ITEM if BULLET.match(line) else None
    if heading:
        return len(heading[1])
    if line.startswith("**"):
        return BOLD
    return None if line[0] in "|<" or not line.strip() else ITEM


def chunks(text, first_line=1):
    """Cut text into headings, list items (with their indented lines) and
    paragraphs; a code block is never cut. The joined `raw` parts are the text."""
    lines = _lines(text)
    out = []
    fresh = True        # the next text line starts a new chunk
    in_item = False     # indented lines belong to the list item above
    for n, (line, fence) in enumerate(zip(lines, _fences(lines)), first_line):
        blank = not line.strip()
        bullet, heading = BULLET.match(line), not fence and HEADING.match(line)
        starts = not blank and fence != INSIDE and bool(
            heading or bullet or (fresh and not (in_item and line[0] in " \t")))
        if starts or not out:
            out.append((_rank(line, fence == OPENS), [line], n))
            in_item, fresh = bool(bullet), blank or bool(heading)
        else:
            out[-1][1].append(line)
            fresh = blank and fence != INSIDE
    return [Chunk(rank, "".join(part), n) for rank, part, n in out]


def key(raw):
    return hashlib.sha256(raw.strip().encode("utf-8", "surrogateescape")).hexdigest()[:8]


def opening_end(chs):
    """Index of the first chunk after the opening text: the title and what follows
    it up to the first heading; when that is too long, up to the first list item
    or bold line; when that is too long as well, the title alone."""
    i = 0
    while i < len(chs) and not chs[i].raw.strip():
        i += 1
    if i < len(chs) and chs[i].rank == 1:
        i += 1
    for stops in (lambda c: c.rank and c.rank < BOLD,
                  lambda c: c.rank and (c.rank <= BOLD or BULLET.match(c.raw)),
                  lambda c: True):
        end, size = i, 0
        while end < len(chs) and not stops(chs[end]):
            size += len(chs[end].raw)
            end += 1
        if size <= OPENING_MAX:
            break
    return end


# ---------------------------------------------------------------- the index

class Section:
    __slots__ = ("rank", "text", "line", "first", "own", "end", "size", "parts", "parent")

    def __init__(self, rank, text, line, first, parent):
        self.rank, self.text, self.line, self.first, self.parent = rank, text, line, first, parent
        self.own, self.end, self.size, self.parts = first, first, 0, []


def title(raw):
    """The words an index entry shows: the heading, the bold lead or the first sentence."""
    lines = []
    for line in _lines(raw.strip()):
        if not line.strip() or lines and (FENCE.match(line) or line.lstrip()[0] == "|"):
            break
        lines.append(line)
    text = " ".join(" ".join(lines).split())
    heading = HEADING.match(text)
    if heading:
        return text[len(heading[1]):].strip()
    text = re.sub(r"\A(?:[-*+]|\d{1,3}[.)])\s+", "", text)
    if text.startswith("**"):
        lead, closed, _ = text[2:].partition("**")
        if len(lead) >= 25 or not closed:
            return lead
    sentence = re.match(r".{40,}?[.!?](?=\s+[^\W\d_a-z]|\s+[`*#(])", text)
    return sentence[0] if sentence else text


def shorten(text, width):
    if len(text) <= width:
        return text
    cut = text[:width].rpartition(" ")[0] or text[:width]
    return cut.rstrip(" ,;:(—–-") + "…"


def outline(chs, begin):
    """The tree of sections after the opening text; returns its root."""
    root = Section(0, "", 0, begin - 1, None)
    path, flat = [root], []
    for i in range(begin, len(chs)):
        c, last = chs[i], path[-1]
        if c.rank is None:
            continue
        if last.own == i - 1 and 0 < last.rank < BOLD:
            if c.rank == last.rank and chs[i - 1].raw.count("\n") == 1:
                last.text += " " + title(c.raw)      # one heading written on two lines
                last.own = i
                continue
            if c.rank == ITEM and not BULLET.match(c.raw):
                continue                             # the text right under its heading
        while path[-1].rank >= c.rank:
            path.pop().end = i
        new = Section(c.rank, title(c.raw), c.line, i, path[-1])
        path[-1].parts.append(new)
        path.append(new)
        flat.append(new)
    for s in path:
        s.end = len(chs)
    for s in flat:
        s.size = sum(len(c.raw) for c in chs[s.first:s.end])
    root.size = sum(len(c.raw) for c in chs[begin:])
    return root, flat


def _entry(s, depth, width):
    return "%s- %d: %s\n" % ("  " * depth, s.line, shorten(s.text, width))


def index(root, room):
    """The index of `root` in at most `room` characters: the widest entries that
    still leave no long section without its parts, else the most detail."""
    best = None
    for width in ENTRY_WIDTHS:
        text, unopened = _index_at(root.parts, room, width)
        if text is not None and (best is None or unopened < best[1]):
            best = (text, unopened)
            if unopened <= SCAN_MAX:
                break
    return best[0] if best else _grouped(root.parts, room)


def _index_at(top, room, width):
    """Start with the coarsest level, then open the largest section again and
    again while its parts still fit. Returns the text and the size of the
    largest section left closed, or (None, 0) when the coarsest level is too long."""
    used = sum(len(_entry(s, 0, width)) for s in top)
    if used > room:
        return None, 0
    opened, unopened = set(), 0
    heap = [(-s.size, s.line, 0, s) for s in top]
    heapq.heapify(heap)
    while heap and -heap[0][0] > OPEN_SECTION_OVER:
        size, _, depth, s = heapq.heappop(heap)
        cost = sum(len(_entry(p, depth + 1, width)) for p in s.parts)
        if s.parts and used + cost <= room:
            used += cost
            opened.add(s)
            for p in s.parts:
                heapq.heappush(heap, (-p.size, p.line, depth + 1, p))
        elif s.parts:
            unopened = max(unopened, -size)
    out = []

    def write(parts, depth):
        for s in parts:
            out.append(_entry(s, depth, width))
            if s in opened:
                write(s.parts, depth + 1)

    write(top, 0)
    return "".join(out), unopened


def _grouped(top, room):
    """More sections than fit even at the smallest width: name every n-th one."""
    width, step = ENTRY_WIDTHS[-1], 2
    while True:
        lines = []
        for i in range(0, len(top), step):
            more = min(step, len(top) - i) - 1
            line = _entry(top[i], 0, width)
            lines.append(line if not more else "%s (+%d more)\n" % (line[:-1], more))
        if sum(map(len, lines)) <= room or step >= len(top):
            return "".join(lines)
        step += 1


# ---------------------------------------------------------------- the newest sections

def newest(chs, flat, room):
    """The longest run of whole sections at the end that fits, under the
    headings it belongs to. A run that starts inside a section says so."""
    best = ""
    for s in reversed(flat):
        above, up = [], s.parent
        while up.rank:
            above[:0] = [c.raw.rstrip() + "\n\n" for c in chs[up.first:up.own + 1]]
            up = up.parent
        if above and s.first != s.parent.own + 1:
            above.append(GAP + "\n\n")
        text = "".join(above) + "".join(c.raw for c in chs[s.first:])
        if len(text) + HASH * (len(chs) - s.first + len(above)) > room:
            break
        best = text
    return best


# ---------------------------------------------------------------- putting it together

def build_rule(front, body, ref_name, first_line, limit):
    """The short rule for the full text `body`, which starts at line `first_line`
    of the reference file."""
    chs = chunks(body, first_line)
    begin = opening_end(chs)
    opening = "".join(c.raw for c in chs[:begin]).strip("\r\n")
    root, flat = outline(chs, begin)
    parts = [opening, NOTICE % ref_name, INDEX_HEAD]
    head = front + ("\n" if front else "") + "\n\n".join(p for p in parts if p) + "\n\n"
    room = limit // 2 - len(head) - len(NEWEST_HEAD) - 40 - HASH * begin
    listed = index(root, max(int(room * INDEX_SHARE), 0))
    tail = newest(chs, flat, room - len(listed)).strip("\r\n")
    marks = " ".join(key(c.raw) for part in (opening, tail) for c in chunks(part) if c.raw.strip())
    return "%s%s\n<!-- rules-split %s -->\n\n%s\n%s" % (
        head, listed, marks, NEWEST_HEAD, "\n" + tail + "\n" if tail else "")


def read_rule(body):
    """(opening, rest, hashes) of a rule: what people wrote in it, without the
    lines this tool generated. A rule that was never split is all `rest`."""
    lines = _lines(body)
    split_at = next((i for i, s in enumerate(lines) if NOTICE_RE.match(s) or s.strip() == INDEX_HEAD
                     or STATE_RE.fullmatch(s)), None)
    if split_at is None:
        return "", body, None
    known, rest, in_index = [], [], False
    for line in lines[split_at:]:
        plain, state = line.strip(), STATE_RE.fullmatch(line)
        if state:
            known += state[1].split()
        elif plain in (INDEX_HEAD, NEWEST_HEAD):
            in_index = plain == INDEX_HEAD
        elif not (plain == GAP or NOTICE_RE.match(line)
                  or in_index and ENTRY_RE.match(line) and len(line) < 200):
            rest.append(line)
    return "".join(lines[:split_at]), "".join(rest), known


# ---------------------------------------------------------------- a rule that grew again

def _plain(raw):
    return " ".join(raw.split())


def _relation(old, new):
    """"corrected" when `new` keeps most of the words of `old`, "shortened" when
    it is only a part of it, else None: two different texts. Words count in runs
    of four, so common words that are in both by chance do not."""
    heading = bool(HEADING.match(old))
    if heading != bool(HEADING.match(new)):
        return None
    if _plain(old) in _plain(new):
        return "corrected"
    was, now = re.findall(r"\w+", old), re.findall(r"\w+", new)
    enough = max(1, len(was) * (0.5 if heading else 0.8))
    if sum((Counter(was) & Counter(now)).values()) < min(enough, len(now)):
        return None                                # cheap look before the slow one
    blocks = SequenceMatcher(None, was, now, autojunk=False).get_matching_blocks()
    shared = sum(b.size for b in blocks if b.size >= (1 if heading else 4))
    if shared >= enough:
        return "corrected"
    return "shortened" if shared == len(now) else None


def _place(old, new, known, copies):
    """One stretch where the two texts differ: `old` is only in the reference
    file, `new` only in the rule. `copies` counts the blocks the tool wrote that
    are not accounted for yet. Yields (raw, changed)."""
    kept = [(c.raw, False) for c in old]
    before = [[] for _ in range(len(old) + 1)]     # what goes in front of kept[i]
    waiting, at = [], 0
    for c in new:
        if copies[key(c.raw)] > 0:
            copies[key(c.raw)] -= 1
            continue                               # an untouched copy: the reference was changed
        for i in range(at, len(old)):
            if known and key(old[i].raw) not in known:
                continue                           # it was not in the rule, so nobody edited it there
            relation = _relation(old[i].raw, c.raw)
            if relation:
                before[i], waiting, at = waiting, [], i
                if relation == "corrected":
                    end = old[i].raw[len(old[i].raw.rstrip()):]
                    kept[i], at = (c.raw.rstrip() + end, True), i + 1
                    while at < len(old) and _plain(old[at].raw) in _plain(c.raw):
                        kept[at], at = ("", False), at + 1     # joined with the one above
                break
        else:
            waiting.append((c.raw, True))
    before[-1] = waiting
    for i, part in enumerate(before):
        yield from part
        yield from kept[i:i + 1]


def _align(old, new, known):
    """The blocks of `old` with those that are new or corrected in `new`."""
    new = [c for c in new if c.raw.strip()]
    ops = SequenceMatcher(None, [c.raw.strip() for c in old], [c.raw.strip() for c in new],
                          autojunk=False).get_opcodes()
    copies = Counter(known)
    copies.subtract(key(c.raw) for op, _, _, j1, j2 in ops if op == "equal" for c in new[j1:j2])
    for op, i1, i2, j1, j2 in ops:
        if op in ("equal", "delete"):
            yield from ((c.raw, False) for c in old[i1:i2])
        else:
            yield from _place(old[i1:i2], new[j1:j2], known, copies)


def merge(full, rule_body):
    """The full text with everything that was added or corrected in the rule
    since the tool wrote it, and the number of changed blocks. New text goes
    where it stands in the rule; nothing is removed from the full text."""
    opening, rest, known = read_rule(rule_body)
    old, new = chunks(full), chunks(rest)
    begin = opening_end(old)
    shown = begin       # where the part of the full text begins that the rule shows
    if known is None:
        cut = opening_end(new)
        first, new = new[:cut], new[cut:]
    else:
        first = chunks(opening)
        same = SequenceMatcher(None, [key(c.raw) for c in old], known, autojunk=False).find_longest_match()
        shown = max(begin, same.a - same.b)
    out, changes, last, last_new = "", 0, "", False
    for raw, changed in [*_align(old[:begin], first, known or ()),
                         *((c.raw, False) for c in old[begin:shown]),
                         *_align(old[shown:], new, known or ())]:
        if (changed or last_new) and out.strip():
            if not out.endswith("\n"):
                out += "\n"
            if not out.endswith("\n\n") and not (BULLET.match(raw) and BULLET.match(last)):
                out += "\n"
        out += raw
        changes, last, last_new = changes + changed, raw, changed
    return out, changes


# ---------------------------------------------------------------- files

Plan = namedtuple("Plan", "rule reference size new_rule new_reference note")


def _read(path):
    with open(path, encoding="utf-8", errors="surrogateescape", newline="") as f:
        return f.read()


def _write(path, text, like):
    """Replace `path` in one step, with the file mode of `like`."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".rules-split-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", errors="surrogateescape", newline="") as f:
            f.write(text)
        os.chmod(tmp, os.stat(like).st_mode & 0o777)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def plan_file(repo, rule, limit):
    """What would become of one rule file, or None when it is not over the limit."""
    path = os.path.join(repo, rule)
    text = _read(path)
    if len(text) <= limit:
        return None
    reference = os.path.join(REFERENCE, os.path.relpath(rule, RULES))
    front, body = split_frontmatter(text)
    shown_rule, shown_ref = rule.replace(os.sep, "/"), reference.replace(os.sep, "/")
    ref_path = os.path.join(repo, reference)
    if os.path.realpath(ref_path) != os.path.join(os.path.realpath(repo), reference):
        raise Refused("%s is a link to another place" % shown_ref)
    existing = _read(ref_path) if os.path.lexists(ref_path) else ""
    signature = SIGNATURE % shown_rule
    signed = re.search(r"^%s.*\n" % re.escape(signature), existing, re.M)
    note = "new file"
    if signed:
        before = existing[:signed.end()]
        full, changes = merge(existing[signed.end():], body)
        note = "%d parts added or corrected" % changes
    else:
        before, full = "", body if body.startswith(("\n", "\r\n")) else "\n" + body
        if existing.strip():
            before = existing.rstrip("\n") + "\n\n"
            note = "added below the text already there"
        before += signature + SIGNED_BY + "\n"
    new_rule = build_rule(front, full, shown_ref, before.count("\n") + 1, limit)
    if len(new_rule) > limit:
        raise Refused("%s: its frontmatter and opening text alone do not fit into %s characters; "
                      "shorten them by hand" % (shown_rule, format(limit, ",")))
    return Plan(rule, reference, len(text), new_rule, before + full, note)


def rule_files(repo):
    """The project's own rule files. A linked file belongs to somebody else."""
    root = os.path.join(repo, RULES)
    if not os.path.isdir(root):
        raise Refused("%s has no %s directory" % (repo, RULES))
    base = os.path.realpath(repo)
    for part in (RULES, REFERENCE):
        if os.path.realpath(os.path.join(repo, part)) != os.path.join(base, part):
            raise Refused("%s is a link to another place" % os.path.join(repo, part))
    found = []
    for folder, _, names in os.walk(root):
        for name in names:
            path = os.path.join(folder, name)
            if name.endswith(".md") and not os.path.islink(path):
                found.append(os.path.relpath(path, repo))
    return sorted(found)


def uncommitted(repo, paths):
    """Those of `paths` that git does not have in their present form."""
    out = []
    for path in paths:
        r = subprocess.run(["git", "-C", repo, "status", "--porcelain", "--untracked-files=all",
                            "--", path], capture_output=True, text=True, timeout=60)
        if r.returncode != 0:
            raise Refused("git cannot tell whether %s is committed: %s"
                          % (path, r.stderr.strip() or "exit %d" % r.returncode))
        if r.stdout.strip():
            out.append(path)
    return out


def _table(plans):
    width = max(len(p.rule) for p in plans)
    lines = ["%-*s  %10s  %s" % (width, "file", "characters", "becomes")]
    for p in sorted(plans, key=lambda p: -p.size):
        lines.append("%-*s  %10s  rule %s + reference %s (%s)" % (
            width, p.rule, format(p.size, ","), format(len(p.new_rule), ","),
            format(len(p.new_reference), ","), p.note))
    return "\n".join(lines)


def run(repo, apply=False, limit=LIMIT):
    plans = [p for p in (plan_file(repo, f, limit) for f in rule_files(repo)) if p]
    if not plans:
        print("rules-split: no rule file is over %s characters" % format(limit, ","))
        return 0
    found = "%d rule file%s over %s characters" % (len(plans), "s" * (len(plans) > 1), format(limit, ","))
    print(_table(plans))
    dirty = uncommitted(repo, [f for p in plans for f in (p.rule, p.reference)])
    if dirty:
        raise Refused("commit these files first, so that git keeps their present text: %s"
                      % ", ".join(dirty))
    # Ignored, the full text would stay on one box and the commit would lose it.
    if subprocess.run(["git", "-C", repo, "check-ignore", "-q", "--no-index",
                       os.path.join(REFERENCE, "x.md")], timeout=60).returncode == 0:
        raise Refused("git ignores %s: add the line `!.claude/rules-reference/` to .gitignore "
                      "after the line that ignores .claude" % REFERENCE)
    if apply:
        for p in plans:
            source = os.path.join(repo, p.rule)
            _write(os.path.join(repo, p.reference), p.new_reference, source)
            _write(source, p.new_rule, source)
    print("rules-split: %s%s" % (found, " split; review and commit" if apply
                                 else "; nothing written, add --apply"))
    return 0


def cmd_rules_split(args):
    try:
        return run(os.path.abspath(os.path.expanduser(args.repo)), args.apply, args.limit)
    except Refused as e:
        print("rules-split: refused, nothing was written: %s" % e, file=sys.stderr)
    except (OSError, subprocess.SubprocessError) as e:
        print("rules-split: failed, look at `git status`: %s" % e, file=sys.stderr)
    return 1


def _add_options(p):
    p.add_argument("repo", nargs="?", default=".", help="project directory (default: here)")
    p.add_argument("--apply", action="store_true", help="write the files (default: only show)")
    p.add_argument("--limit", type=int, default=LIMIT, metavar="N",
                   help="characters a rule file may have (default %d)" % LIMIT)


def register_parser(sub):
    _add_options(sub.add_parser(
        "rules-split", help="split rule files that are too long for Claude to read (#1505)"))


def main(argv=None):
    ap = argparse.ArgumentParser(prog="airuleset rules-split", description=__doc__.splitlines()[0])
    _add_options(ap)
    return cmd_rules_split(ap.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
