---
name: issue-planner
description: Select GitHub issues, check for already-solved ones, audit CI health, and create an implementation plan. Use when starting work on a project to pick what to work on next.
user-invocable: true
disable-model-invocation: true
---

# Issue Planner

The owner starts this to choose new work, and he is at the terminal: use `AskUserQuestion` for the choices below. Tasks and assumptions from earlier work in this session no longer apply; close an old task list first.

## 1. State of the CI

A gap here costs time on every later ticket, so check it before the tickets. Read all files in `.github/workflows/`.

- **Quality gates:** tests, mutation testing (cargo-mutants, StrykerJS), Playwright E2E for a web UI, the test-integrity gate.
- **Build cache on every job that compiles.** One cached job does not help the others:
  - Rust: `Swatinem/rust-cache@v2` before the first cargo command of each job (test, clippy, build, coverage, mutants, Tauri, WASM);
  - Node: `setup-node` with `cache:`, or `actions/cache` for the package store;
  - Python: `setup-python` with `cache:`, or `actions/cache`;
  - Go: `setup-go` (caches by itself from v4), or `actions/cache`.
- **Version label in a web UI:** visible, and covered by a Playwright test (`version-on-dashboard`). When it is missing, it becomes the first commit of the next web work; it needs no question and no ticket of its own.

If a gate or a cache is missing, show which jobs are affected and an estimate of the minutes lost per push, and ask: fix the CI first (recommended), or go on to the tickets. Wait for the answer.

## 2. Are the open tickets still true?

```bash
gh issue list --state open --limit 200 --json number,title,labels,assignees,createdAt,updatedAt
```

Dispatch the read-only `ticket-validator` for the tickets you will offer, at most 30, highest priority first and several at once, and say how many you did not check (`subagent_type: ticket-validator`, prompt `Validate issue #<N> in <repo>`). Without the subagent do the same check yourself (`verify-issue-still-valid`). Its verdict decides:

| Verdict | Do |
|---|---|
| `OVERCOME`, confidence `hard` (a merged PR that solved it, or a passing reproduction) | close it with the evidence in a comment and mention it in step 3 |
| `OVERCOME`, confidence `soft` | ask whether to close it |
| `PARTIAL` | ask: rescope it to `still_to_do`, or work it as written |
| `UNCLEAR` | show its `premise_check` and ask only what the code does not answer |
| `STILL_VALID` | offer it in step 3 |

Settle the questions about closing before you offer the list. Every close except the `hard` one needs the owner's yes.

## 3. Selection

One `AskUserQuestion` with `multiSelect: true`, grouped by priority or area. Each option has the number and title, one line on what it is about, its age, and whether it can go into a bundle or needs its own PR (the conditions in `batch-issue-development`), for example `#42 — Log line in the deploy script (bundle, 5 d)`. Mark a ticket older than 90 days with no related work as such. When there are no open tickets, say so and ask what to work on.

## 4. Work

Load `batch-issue-development` and work through the selection as it says: the tickets that fit together in one PR, each of the others in its own PR, design comment before code, one push, CI until every job is green, merge and deploy according to `pr-merge-policy`, one completion report. The order is your decision, and you don't stop between tickets to ask.
