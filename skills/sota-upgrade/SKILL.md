---
name: sota-upgrade
description: Takes a whole project to the design it would get today — owners, boundaries, shared stacks, look, tests. One plan, the owner's yes, then small releases.
argument-hint: "[what to look at first]"
user-invocable: true
disable-model-invocation: true
---

# /sota-upgrade

A project keeps the decisions of everybody who built it: copies of the same thing, layers around a mistake, libraries nobody would pick today. This command finds them and takes the project to a clean design. The aim is the design, not speed and not fewer lines.

If you leave a part of the project out or only sample it, say so in the plan.

## 1. The last run first

Find earlier reviews with two searches: `gh issue list --state all --search "sota-upgrade in:title"` and `gh issue list --state all --label architecture-review`. For each finding they closed, measure today whether its cause is gone. It is gone when something prevents its return: the compiler, a CI check, a type or module that no longer exists. "The file is shorter" is not that. What came back goes to the top of the new plan, with the reason the last repair did not hold.

Collect what the owner decided and refused, per page or area. Part of it stands in `ROZHODNUTÉ` comments, much only in closed tickets and in tests, and a redrawn page breaks what nobody collected. A refused proposal comes back only with a new fact.

## 2. The facts, once

- what the project is for, who uses it, what must keep working; other projects and programs that use its code, API or files;
- the entry points, the stack with versions, the files changed most often, the open tickets;
- what is really used: logs, databases, metrics, the live pages. Text in the code does not show this. Where nothing records it, a log becomes an early step of the plan and question 6 waits for it;
- what others see of it: ask the projects on the same machines and network what they measure, and compare the configuration of all sites once, because sites drift apart in data, not in code;
- the important data: for each kind the place where it is kept, who writes it, who reads it, who holds a copy;
- the age of the parts and their growth per month. The owner is told how much of the sprawl is recent.

## 3. The questions

They are read-only work over the whole project. In a large project give each one, or each subsystem, its own agent with the same digest of step 2; in a small one answer them yourself. Each finding has the file and line, what it costs today, and what would replace it.

1. **Owners.** For each important fact: where is the one truth, and who else writes it or keeps a copy that can disagree? What does a page or a caller show when a read fails, and can it write that back over the stored value?
2. **Boundaries.** What must a caller know to use a module, and is that less than what the module does? Would deleting the module gather the complexity in one place or only move it? Which dependencies run in the wrong direction? How many places does one new field pass on its way from storage to the screen?
3. **Shared parts.** For each part of `~/.claude/rules/house-stack.md` under "Shared parts" (`wstack`, `astack`, `vstack`, `nstack`, `dstack`): does the project use it, does it carry its own copy, is it on an old tag, does it go around it, or does it not fit, and why? Read the source of the stack, not its name. The other way round: what here do other projects need too?
4. **Technology.** Versions and practice looked up now, with source and date. Name only the breaking changes this code really meets, and what the platform does by itself today.
5. **The look.** Open every page in a real browser, phone and desktop size, also empty, failed and with long names, take a picture and look at it before you read styles. Then measure: how many different colours, sizes, distances and variants of the same button there are, what the console says, what a finger cannot reach. A project without a page is judged by what people and programs see instead: its answers, messages and logs.
6. **Dead weight.** Pages, settings, endpoints, jobs, scripts, dependencies, old plans and compatibility code without use, judged by the usage data from step 2.
7. **Tests and CI.** Which behaviour that has to stay is protected by a test that can fail? Which tests hold only the inside of a module and will be in the way?
8. **Running it.** Login, input validation, secrets, dependencies with known advisories, failure paths, logs, update, restart, and whether `CLAUDE.md` and the project's rules are still true.

Then one agent tries to refute all findings in one pass: against the code, against the history of what looks odd (`git log`, tickets), and against everything that uses it, tests and tools too. A search for a name proves use, never the lack of it, and a fault read out of somebody's source is measured before it counts. What does not survive is dropped; what is already on an open ticket is linked.

A security hole or a loss of data is no step of the plan: fix it at once, and put no exploitable detail on a public ticket or page.

## 4. The target before the repairs

A list of repairs leads back to the old shape. Ask how this would be built today. The project keeps its language and its stack (`stack` in airuleset's `projects-registry.json`): the technology table of `house-stack.md` is for `house` projects, the shared parts are for all, and a rewrite from scratch is not a target.

For the part with the most findings draw two or three targets that differ in structure, not in names, compare them on what the owner needs and on how much a caller has to know, and choose one. The number of parts or lines is no goal, a large application may have many; what goes to zero is the number of places where one part reaches into another past its interface. Write down what stays as it is and why.

## 5. The plan

One ticket in the project, titled `sota-upgrade: <model id>, <YYYY-MM-DD>`, with `Scope-gate: user-request`, `Dedup-checked: <what you searched>` and the owner's message that started the run, with the word `verbatim` and its date. One `- [ ]` line per step:

- the first line is the report to airuleset (step 6), due as soon as the owner has answered;
- then the safety net: tests for the behaviour that must stay, each shown to fail when that behaviour breaks;
- then a small pilot step that proves the target on a real part;
- each step is its own PR and release that works alone, and says what it deletes, which check refuses the old state from then on, and the condition that shows it is done. Without that check it is half a step, because the old state comes back. Try by hand to get past a new check. A part taken from a shared stack counts when the own copy is deleted;
- the last line: measure steps 1 and 2 again, put before and after here and on the airuleset ticket of step 6, and tell airuleset with `peer_send`.

What was considered and refused stands there too, with the reason.

Then one page for the owner in Slovak, readable on a phone and delivered as a design for approval (`deliver-files-as-urls`): how the project looks today, in pictures; what it will be; what disappears; what changes for its users; the steps. With it goes one question, whether to do it. Until the owner says yes nothing in the project changes. What they correct goes into the plan. Ask early whether the look itself is to become better or only tidier. Before a step that changes how a page looks or works for its users they are asked again, with today's page beside the proposal and one decision per message.

## 6. Report to airuleset

One ticket, as soon as the owner has answered:

```bash
gh issue create -R zbynekdrlik/airuleset --title "sota-upgrade: <repository>, <model id>, <YYYY-MM-DD>" --body-file <file>
```

The title has this form because airuleset reads from it which projects have been through it with which model. The airuleset repository is public: no clients, people, hosts, file names or quotes, and a private project that is not in `projects-registry.json` reports with `peer_send` instead. The text:

- what the owner corrected or missed in the plan;
- what mattered and no question above asks for;
- which question found nothing or cost more than it gave;
- which findings turned out wrong, and why;
- the lines `Scope-gate: separate-work`, `Dedup-checked: one report per run` and `Impact: the next project goes through a better command`.

What a shared stack lacks goes to that stack's own project.

## 7. Carry it out

Work the steps like any other tickets, through review, CI, release and a check on the live target, the last line included. The repairs are reviewed too, until a look finds nothing: faults hide in the repairs of the first round. A page that stays open is older than its server, so a field leaves an answer in two releases.
