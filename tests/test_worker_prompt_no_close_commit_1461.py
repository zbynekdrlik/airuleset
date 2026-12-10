"""#1461: the worker prompts must not tell a worker to put a close keyword in a
commit. `agents/autopilot-worker.md` said "each member its own `Closes #<n>`
commit", the source of `block-worker-close-trigger.sh`'s 115 blocks: the prompt
ordered what the hook refuses. A PR body may still carry `Closes #<n>`."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FILES = ["agents/autopilot-worker.md", "agents/implementer.md", "skills/autopilot/SKILL.md"]
CLOSE = re.compile(r"`(?:Closes|Fixes|Resolves) #<n>`")


def test_no_close_keyword_commit_instruction():
    bad = []
    for rel in FILES:
        for no, line in enumerate((ROOT / rel).read_text().splitlines(), 1):
            if CLOSE.search(line) and re.search(r"\bcommit", line, re.I) \
                    and not re.search(r"never|refuse", line, re.I):
                bad.append("%s:%d: %s" % (rel, no, line.strip()))
    assert not bad, "\n".join(bad)
