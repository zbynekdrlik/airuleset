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
CLOSE = re.compile(r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s*:?\s*#(?:<[^>\s]+>|N\b|\d+)", re.I)
NEG_BEFORE = re.compile(r"\b(?:never|refuses|not|no)\b[^.;]{0,40}$", re.I)
_SENT = re.compile(r"(?<=[.!?])\s+|\n\s*\n|\n\s*(?:[-*]|\d+\.)\s")


def offenders(text):
    """Close tokens in a sentence that speaks of a commit, unless a negation
    sits right before the token or the sentence is about the PR body."""
    bad = []
    for m in CLOSE.finditer(text):
        head = _SENT.split(text[max(0, m.start() - 240):m.start()])[-1]
        tail = _SENT.split(text[m.end():m.end() + 160])[0]
        sentence = head + m.group(0) + tail
        if NEG_BEFORE.search(head[-60:]) or re.search(r"\bcontains:\s*[^.;]{0,40}$", head):
            continue    # a prohibition, or a detection rule describing a commit
        if re.search(r"\bPR\b", sentence) and re.search(r"\bbody\b", sentence, re.I) \
                and not re.search(r"\bcommit", head, re.I):
            continue
        if re.search(r"\bcommit", sentence, re.I):
            bad.append(sentence.replace("\n", " ").strip()[:160])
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
                 "gets its own `Closes #<n>`\n   commit message (you never write it)",
                 # review round 2
                 "Write the commit body with `Closes #<N>` for every member.",
                 "Before opening the PR, commit each member with `Closes #<n>`.",
                 "You cannot skip this step: commit with `Closes #<N>` in the message.",
                 "Run the casino tests then commit with `Closes #<N>`.",
                 "commit with `closes #<n>`", "commit with `Closes: #<n>`",
                 "commit with `Fix #<n>`", "commit with `Closes #<issue>`",
                 "commit with `Closes #123`"):
        assert offenders(text), text
    for text in ("never `Closes`/`Fixes`/`Resolves #<n>` in a commit",
                 "ONE PR whose body has a `Closes #<n>` line for every member; commit once",
                 "- Commit body contains: `Closes #N`, `Fixes #N` where the issue is a bug"):
        assert not offenders(text), text
