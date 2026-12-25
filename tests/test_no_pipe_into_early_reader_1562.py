"""#1562: `echo "$T" | grep -q P` under pipefail loses a hit at random. bash writes line by line, `grep -q` leaves at the
first hit, the next write dies of SIGPIPE and the pipe reads as "not found". The push of 1.2.3 stopped on it on 25.12.2026;
#192, #292, #772 and #824 had fixed single hooks. A text goes in as `<<<"$T"`, a filter's output as `< <(...)`."""
import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
QUIET = r"(?<!\|)\|\s*(?:[A-Z_]+=\S+\s+)*[ef]?grep\s(?:-\S+\s+)*(?:-[a-zA-Z]*q|--quiet|-[a-zA-Z]*m\s?\d)"
PIPED = re.compile(QUIET)
BUILTIN = re.compile(r"\b(?:echo|printf)\b[^|\n]*%s" % QUIET)
# `head` only where its failure ends the script or is its result: a statement or an assignment of its own
HEAD = re.compile(r"""^\s*(?:local\s+)?(?:\w+="?\$\(\s*)?(?:echo|printf\s+'[^']*')\s+"\$[^"|]+"\s*\|\s*head\b""")


def _statements(text):
    """(line number, statement) without comments; a line that ends in a backslash or before a leading pipe goes on."""
    start, held = 0, ""
    lines = text.split("\n")
    for i, line in enumerate(lines, 1):
        if line.lstrip().startswith("#"):
            continue
        start, held = (start, held) if held else (i, "")
        held += line.rstrip("\\") + " "
        following = lines[i].lstrip() if i < len(lines) else ""
        if line.endswith("\\") or (following.startswith("|") and not following.startswith("||")):
            continue
        yield start, held
        held = ""


def findings(name, text):
    shell = not name.endswith(".py")
    if shell and "pipefail" not in text:
        return []
    out = []
    for number, statement in _statements(text):
        cut = HEAD.search(statement) if shell else None
        if BUILTIN.search(statement) or (shell and name.startswith("hooks/") and PIPED.search(statement)) \
                or (cut and not re.search(r"\|\|\s*(?:true|echo)", statement[cut.end():])):
            out.append("%s:%d" % (name, number))
    return out


class NoPipeIntoAnEarlyReader(unittest.TestCase):
    def test_no_tracked_script_has_one(self):
        names = subprocess.run(["git", "-C", str(ROOT), "ls-files"], capture_output=True, text=True, check=True).stdout.split("\n")
        found, seen = [], 0
        for name in names:
            if not name or name.startswith(("tests/", "audits/", "docs/")) or not (ROOT / name).is_file():
                continue
            if name.endswith((".sh", ".py")) or name.startswith(("hooks/", "scripts/root/")):
                text = (ROOT / name).read_text(encoding="utf-8", errors="replace")
                seen += 1
                found += findings(name, text)
        self.assertGreater(seen, 200)
        self.assertEqual(found, [])

    def test_the_check_itself(self):
        head = "set -euo pipefail\n"
        for bad in ('if echo "$T" | grep -q x; then', 'printf \'%s\' "$T" \\\n   | grep -qE x || exit 0', 'printf "%s" "$T"\n  | LC_ALL=C grep -iq x',
                    'echo "$T" | tr a b | grep -E -q x', 'git log | grep --quiet x', 'echo "$T" | head -20 | sed s/a/b/ >&2', 'A=$(printf \'%s\' "$T" | head -n1)', 'echo "$T" | grep -m1 x'):
            self.assertEqual(findings("hooks/a.sh", head + bad), ["hooks/a.sh:2"], bad)
        for good in ('grep -q x <<<"$T"', 'grep -q x < <(tr a b <<<"$T")', '# echo "$T" | grep -q x', 'echo "$T" | grep -c x',
                     'A=$(printf "%s" "$T" | grep x | head -1 || true)', 'grep -q x f || exit 0', 'echo a || grep -q x f'):
            self.assertEqual(findings("hooks/a.sh", head + good), [], good)
        self.assertEqual(findings("hooks/a.sh", 'echo "$T" | grep -q x'), [])                    # without pipefail grep's word counts
        self.assertEqual(findings("a.py", "S = '''if printf \"$h\" | grep -Fxq -- \"$n\"; then'''"), ["a.py:1"])

    def test_the_new_form_never_misses(self):
        """2 of 3000 were lost in the old one; here the reader is always the quicker one."""
        script = ('set -euo pipefail\nT=$(printf "hit\\n%s" "$(seq 1 20000)")\nfor i in $(seq 1 40); do\n'
                  '  grep -q hit <<<"$T" || echo lost\n  grep -q hit < <(tr a b <<<"$T") || echo lost\ndone\n')
        r = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=60)
        self.assertEqual((r.returncode, r.stdout), (0, ""))
        old = subprocess.run(["bash", "-c", script.replace('grep -q hit <<<"$T"', 'echo "$T" | grep -q hit')], capture_output=True, text=True, timeout=60)
        self.assertIn("lost", old.stdout)       # about every second time


if __name__ == "__main__":
    unittest.main()
