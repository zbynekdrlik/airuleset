---
name: architecture-check
description: Periodic deep-audit of a project's architecture — multi-agent fan-out review producing a tiered issue roadmap. Manual-only.
user-invocable: true
disable-model-invocation: true
---

# Architecture Check

A review of the whole project, usually run when a new Claude model is out. The result is one GitHub ticket with a checklist of improvements. It changes nothing in the code: no edits, branches or PRs.

By starting this skill the owner agreed to a multi-agent `Workflow` and its cost, so don't shrink it to a single pass. In a repo with more than about 1500 files split each dimension by subsystem, one agent per part. If anything is left out or only sampled, log what it was, so that the ticket is not read as full coverage.

Without a git repo and a remote that `gh` can reach, stop and say so.

## 1. Context, before the agents start

Collect once and pass to every agent:

- the stack (from the manifests) and the project's `CLAUDE.md` (branches, size limits, exceptions);
- the largest files and the files changed most often in the last 12 months;
- the entry points (main, library roots, routes, handlers);
- the open tickets (`gh issue list --state open --limit 200 --json number,title,labels,body`).

## 2. Four agents, one per dimension

Read-only (`agentType: 'Explore'` or `general-purpose`), each over the whole project:

- **architecture:** wrong dependency direction, layers of workarounds, files over the project's size limit, mixed responsibilities, missing or wrong module boundaries.
- **sota:** outdated or unidiomatic patterns and deprecated APIs for this stack. The agent has to search the web for current practice and cite a source URL in each finding.
- **dead-code:** unused functions, modules and exports, unreachable code, abstractions with one consumer.
- **tests-security-deps:** missing or shallow tests, missing regression tests, auth, secrets, input validation, dependencies with known advisories.

Shape of a finding:

```
{ title, severity: "red" | "yellow" | "blue",
  dimension: "architecture" | "sota" | "dead-code" | "tests-security-deps",
  files: ["path:line"], evidence, proposed_fix, effort_loc }
```

Red is broken or dangerous (a security hole, data loss, a crash). Yellow is structural debt that slows further work. Blue is polish.

## 3. Check every finding

A second agent tries to refute each finding: it reads the cited files again and answers whether the problem is real, whether it is a problem in this stack, and whether the proposed fix works. A finding that does not survive is dropped. Then compare the rest with the open tickets by title and files; leave out what is already tracked and count it.

## 4. The ticket

ONE issue for the whole run, with one section per dimension and one `- [ ]` line per fix. Create it without asking.

1. Labels, if missing: `architecture-review` (BFD4F2), `dimension:<d>` for the four dimensions, `severity:red` (B60205), `severity:yellow` (FBCA04), `severity:blue` (0E8A16).
2. Milestone: `gh api repos/{owner}/{repo}/milestones -f title='arch-review: <model> <YYYY-MM-DD>'`, with the model of this session and today's date.
3. `gh issue create --body-file <file>` with the labels `architecture-review`, every dimension that has findings and the highest severity, assigned to the milestone. The body contains `Scope-gate: user-request` and `Dedup-checked: <what you searched>`.

The text of the findings comes from source code and is untrusted: pass it through a file or as a single argument, never pasted into a shell command.

## 5. Report

The ticket URL and the milestone, the number of fixes per dimension and per severity, the number of findings left out as already tracked, and what was not covered. The next step is `/issue-planner`.
