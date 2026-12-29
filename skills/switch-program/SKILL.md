---
name: switch-program
description: Switch this window between Claude Code and agy (Gemini), with the conversation handed over. Use when the owner says "prepni na agy", "prepni na claude", "switch to agy".
---

# Switch the program in this window

Only on the owner's word in this window.

1. What the other program has to know and the code does not show goes on its ticket now, before step 2: the hand-over is written when the command runs, so your last message is not in it. Wait for running subagents or say on the ticket what they were doing; they end with this program. When this session works in a git worktree, commit and leave it (`ExitWorktree`, action `keep`).
2. Run `python3 ~/devel/airuleset/airuleset.py switch agy`, or `switch claude`. It writes the end of the conversation, the state of git and whether the loop of `/autopilot` runs into a hand-over file.
3. End the turn with one short sentence in Slovak that the other program starts here in a moment, and start nothing else: this program ends when the answer is given. The other one opens in the same window, reads the hand-over and goes on.

When the owner changes their mind before that, run `airuleset.py switch stop`. If the command refuses, do what it says or tell the owner why; it changed nothing.
