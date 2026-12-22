---
name: mdreview
description: Fleet-wide ruleset review — prompt-audit of modules, skills and the targets' own files, measured with context-baseline. Run on a new model generation or Claude Code release.
user-invocable: true
disable-model-invocation: true
allowed-tools: Bash, Read, Edit, Write, WebSearch, WebFetch, Grep, Glob, AskUserQuestion, Skill
---

# /mdreview: do the rules still fit the current model?

Run it on every new model generation and after every Claude Code release that changes hooks, skills or prompting. The question for each rule is whether the current model still needs it and whether it agrees with the code, not how long it is. Size is only measured, by a ceiling that goes down (`tests/context_ratchet.json`).

## 1. Collect

Read the model name from this session's environment and use it everywhere below.

```bash
python3 ~/devel/airuleset/airuleset.py context-baseline --check    # keep the output: BEFORE
ls -t ~/.claude/mdreview-audit/*.json | head -1                    # older than 7 days or missing:
python3 ~/devel/airuleset/airuleset.py mdreview-audit --fleet --json
echo '/skill-doctor' | claude -p
```

The artifact `~/.claude/mdreview-audit/<date>.json` already contains, so don't search for it again:

- per box (`boxes[]`): the modules, skills and rules with their sizes, `dedup_pairs` (the same sentence on two surfaces), `memory` (R = a rule that belongs in a managed file, P = a preference, S = looks like a credential), `zero_caller_skills` (no call in the fleet in 90 days), `slimming.candidates` (text that a hook already enforces, reference files that grow);
- `boxes[].inventory.target_governance`: what each project added to its own `.claude/`;
- `scoping`: which role has which profile and skills. Look for a file on a box where it does not belong, or missing where it does.

`/skill-doctor` adds what each skill costs per turn, duplicate sources and the state of plugins. Its usage columns cover one machine and 7 days, so they are no reason to retire a skill; `zero_caller_skills` is.

## 2. Audit

Run `prompt-audit` from the bundled skill (`Skill` with `claude-api`, argument `prompt-audit`) with the current model as the target, over:

1. `modules/`, `rules/`, `skills/`, `agents/` and the project `CLAUDE.md` of airuleset;
2. the messages that hooks and gates show to a session;
3. the targets' own files from `target_governance`.

It asks for current prompting documentation, so read that live, and check every sentence about a hook, command or limit against the code. A change needs a source: a documentation URL, a line of code or an entry in the artifact.

## 3. Decide

Every slimming candidate and every finding gets a verdict with its reason:

- **keep**: say what the model still needs it for, or what the hook does not cover;
- **rewrite**: a plain sentence with the reason;
- **move**: into a hook, a `paths:` rule, a companion or a reference file, when it is needed only sometimes. A rule that a dispatched subagent also needs does not belong in a skill body;
- **remove**: what the model does by itself, what a hook enforces completely, or what is no longer true.

For a target's own file: keep a real project workflow, rename one that hides a Claude Code command (`BUILTIN-COLLISION`, to `<name>-<scope>`), fold one that copies a managed skill or rule (`MANAGED-DUPLICATE`), remove one that contradicts a module. Record it on the tracking ticket and hand it to that project; don't edit the project from here. For memory: R moves to the managed file or is deleted as a duplicate, P stays, S is reported at once with path and pattern, never the value.

Present the changes with `AskUserQuestion` (apply, later, reject), the most useful first. Nothing is applied without the owner's answer.

## 4. Apply and record

1. Make the changes, run the tests that name the edited files, `python3 airuleset.py validate`, then `python3 airuleset.py push`.
2. `context-baseline --check` again: AFTER. A review that raises it has to say why.
3. Write `audits/mdreview-<date>.md`: findings, sources, verdicts, bytes BEFORE and AFTER. "Nothing to change" is a valid result when it lists what was reviewed and why it stays.

## The daily part

Watchdog job 43 compares the targets' own files once a day and comments `Target-governance delta …` on the open ticket titled `mdreview: recurring fleet-wide audit (pinned)`. It never creates or reopens a ticket, so leave that one open.
