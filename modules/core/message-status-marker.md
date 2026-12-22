### Message Status Marker — the last line of every message

The owner and the notifier read the last line, so end every message with exactly one of:

- `❓ NEEDS YOU: <question / decision>` — nothing else can be done without the answer. In an armed `/goal` use `❓ ASKED` below.
- `⏳ WORKING: <what runs>` — something is in flight and will wake you (background Bash, CI poll, subagent), with a bounded re-check (`verify-launched-work-liveness.md`).
- `✅ DONE: <one-line outcome>` — nothing runs. In an armed `/goal` a finished, verified unit also ends `✅ DONE`.

**Questions**

- Ask at the moment the question arises, day or night. It reaches the owner's phone or footer by itself (david: Discord, zbynek: footer `U N`).
- If other work does not depend on the answer, put a `❓ ASKED: <q>` line in the message, track the question on its ticket (`needs-answer` label and a comment), continue, and end `⏳ WORKING`.
- The question is one self-contained Slovak block (`user-questions-slovak.md`), sent once. Woken again with no new user message, repeat only the bare `❓ NEEDS YOU:` line, byte-identical; an `❓ ASKED`, or anything in an armed `/goal`, never. After any other conversation, ask the whole block again.
- For an away owner use the `❓` line, not `AskUserQuestion`, which continues by itself after about 60 s.
- Never reproach the owner for an unanswered question or stop other work over it.
