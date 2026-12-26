---
name: sota-upgrade
description: Brings a whole project to the design it would get if it were started today with the current model — architecture, shared stacks, look, tests. Proposes one plan, waits for the owner's yes, carries it out in small releases.
argument-hint: "[what to look at first]"
user-invocable: true
disable-model-invocation: true
---

# /sota-upgrade

A project keeps the decisions of the models that built it: copies of the same thing, layers around a mistake, libraries nobody would pick today. This command finds them and takes the project to a clean design. The aim is the design, not speed and not fewer lines. Usually it is run after a new model is out.

By typing it the owner agreed to several agents and their cost. If you leave a part of the project out or only sample it, say so in the plan.

## 1. The last run first

Find earlier reviews: `gh issue list --state all --search "sota-upgrade in:title"` and `--label architecture-review`. For each finding they closed, measure today whether its cause is gone. It is gone when something prevents its return: the compiler, a CI check, a type or module that no longer exists. "The file is shorter" is not that. What came back goes to the top of the new plan, with the reason the last repair did not hold.

Read what the owner decided and refused (`ROZHODNUTÉ` comments). A refused proposal comes back only with a new fact.

## 2. The facts, once

Collect these before any agent starts and give each of them the same short digest:

- what the project is for, who uses it, what must keep working; other projects and programs that use its code, API or files;
- the entry points, the stack with versions, the files changed most often, the open tickets;
- what is really used: logs, databases, metrics, the live pages. Text in the code does not show this;
- the important data: for each kind the place where it is kept, who writes it, who reads it, who holds a copy;
- the age of the parts: what was written when, and what the early versions left behind.

## 3. Readers

Read-only agents, one per question, over the whole project. Each finding has the file and line, what it costs today, and what would replace it.

1. **Owners.** For each important fact: where is the one truth, and who else writes it or keeps a copy that can disagree?
2. **Boundaries.** What must a caller know to use a module, and is that less than what the module does? Would deleting the module gather the complexity in one place or only move it? Which dependencies run in the wrong direction? How many places does one new field pass on its way from storage to the screen?
3. **Shared parts.** Go through each row of `~/.claude/rules/house-stack.md`, the table and the shared parts (`wstack`, `astack`, `vstack`, `nstack`, `dstack`): does the project use it, does it still carry its own copy, is it on an old tag, does it go around it? The other way round: what here do other projects need too?
4. **Technology.** Versions and practice looked up now, with source and date, never from memory. Name only the breaking changes this code really meets, and what the platform does by itself today.
5. **The look.** Open every page in a real browser, phone and desktop size, take a picture and look at it before you read styles. Then measure: how many different colours, sizes, distances and variants of the same button there are, what the console says, what is unreachable by touch.
6. **Dead weight.** Pages, settings, endpoints, jobs, scripts, dependencies, old plans and compatibility code without use, judged by the usage data from step 2.
7. **Tests and CI.** Which behaviour the rebuild has to keep is protected by a test that can fail? Which tests hold only the inside of a module and will be in the way? How long does it take?
8. **Running it.** Login, secrets, failure paths, logs, update, restart, and whether `CLAUDE.md` and the project's rules are still true.

Then one agent tries to refute all findings in one pass against the code. What does not survive is dropped; what is already on an open ticket is linked, not repeated.

## 4. The target before the repairs

A list of repairs leads back to the old shape. Ask how this would be built today. For the part with the most findings draw two or three targets that differ in structure, not in names, compare them on what the owner needs and on how much a caller has to know, and choose one. The number of parts or lines is no goal, a large application may have many; what goes to zero is the number of places where one part reaches into another past its interface. Write down what stays as it is and why; a good part is not rebuilt.

## 5. The plan

One ticket in the project, titled `sota-upgrade: <model>, <YYYY-MM-DD>`, with one `- [ ]` line per step:

- first the safety net: tests for the behaviour that must stay, each shown to fail when that behaviour breaks;
- then a small pilot step that proves the target on a real part;
- each step is one release that works alone, and says what it deletes, what from then on prevents the old state, and the condition that shows it is done;
- a part taken from a shared stack counts when the own copy is deleted.

What was considered and refused stands there too, with the reason.

Then one page for the owner (`airuleset.py share`), readable on a phone and in his language: how the project looks today, in pictures; what it will be; what disappears; what changes for him; the steps. With it goes one question, whether to do it. Until his yes nothing in the project changes. What he corrects is part of the result: put it into the plan and keep it for step 7. Before a step that changes how a page looks or works for its users he is asked again, with a picture.

## 6. Carry it out

Work the steps like any other tickets, through review, CI, release and a check on the live target. After the last one measure the same things as in steps 1 and 2 and put before and after on the ticket.

## 7. Report to airuleset

This command learns only from what the runs send back. When the owner has answered on the plan, file one ticket:

```bash
gh issue create -R zbynekdrlik/airuleset --title "sota-upgrade: <repository>, <model id>, <YYYY-MM-DD>" --body-file <file>
```

The title has this form, because airuleset reads from it which projects have been through it with which model. The text, without anything private of the project:

- what the owner corrected or missed in the plan;
- what mattered and no step above asks for;
- which step found nothing or cost more than it gave;
- which findings turned out wrong, and why;
- what a shared stack lacks;
- the lines `Scope-gate: separate-work`, `Dedup-checked: one report per run` and `Impact: the next project goes through a better command`.

When the last step is live, add a comment: what held, what did not, before and after. airuleset changes this file by it.
