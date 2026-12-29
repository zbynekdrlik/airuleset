---
name: switch-program
description: Switch this window between Claude Code and agy (Gemini), with the conversation handed over. Use when the owner says "prepni na agy", "prepni na claude", "switch to agy".
---

# Switch the program in this window

Only on the owner's word in this window.

1. What only this conversation knows and the other program needs goes on its ticket first; unfinished work is committed or named in your last message. Stop background commands that are not needed.
2. Run `python3 ~/devel/airuleset/airuleset.py switch agy`, or `switch claude`. It writes the end of the conversation, the state of git and the loop of `/autopilot` into a hand-over file.
3. End the turn with one short sentence in Slovak that the other program starts here in a moment, and start nothing else: this program ends when the turn is over. The other one opens in the same window, reads the hand-over and goes on.

If the command refuses, tell the owner why; it changed nothing.
