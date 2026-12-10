"""#1461: the worker prompts must not tell a worker to put a close keyword in a
commit. `agents/autopilot-worker.md` said "each member its own `Closes #<n>`
commit", the source of `block-worker-close-trigger.sh`'s 115 blocks: the prompt
ordered what the hook refuses. A PR body may still carry `Closes #<n>`.

Review round 1: the skills a worker loads (batch-issue-development,
regression-test-first) are scanned too; a negation counts only when it sits
right before the keyword; `#<N>` / `#N` forms and wrapped lines count."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FILES = ["agents/autopilot-worker.md", "agents/implementer.md", "skills/autopilot/SKILL.md",
         "skills/batch-issue-development/SKILL.md", "skills/regression-test-first/SKILL.md"]
CLOSE = re.compile(r"\b(?:Closes|Fixes|Resolves) #(?:<[nN]>|N\b)")
NEG_BEFORE = re.compile(r"(?:never|refuses|not|no)\b[^.;]{0,40}$", re.I)
PR_BEFORE = re.compile(r"\b(?:PR|body)\b[^.;]{0,60}$", re.I)


def offenders(text):
    bad = []
    for m in CLOSE.finditer(text):
        before = text[max(0, m.start() - 160):m.start()]
        after = text[m.end():m.end() + 80]
        if NEG_BEFORE.search(before[-60:]) or PR_BEFORE.search(before[-80:]):
            continue
        if re.search(r"\bcommit", before + after, re.I):
            bad.append(text[max(0, m.start() - 60):m.end() + 20].replace("\n", " "))
    return bad


def test_no_close_keyword_commit_instruction():
    bad = []
    for rel in FILES:
        bad += ["%s: %s" % (rel, b) for b in offenders((ROOT / rel).read_text())]
    assert not bad, "\n".join(bad)


def test_the_checker_catches_the_review_shapes():
    for text in ("Commit each member with its own `Closes #<n>` message; never push twice.",
                 "6. Commit with `Closes #<N>` in the message",
                 "GREEN commit references the issue (`Closes #N`).",
                 "gets its own `Closes #<n>`\n   commit message (you never write it)"):
        assert offenders(text), text
    for text in ("never `Closes`/`Fixes`/`Resolves #<n>` in a commit",
                 "ONE PR whose body has a `Closes #<n>` line for every member; commit once"):
        assert not offenders(text), text
