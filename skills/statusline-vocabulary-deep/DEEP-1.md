### Statusline — how a ticket gets its bucket (I, P/M/C, U, gk)

One classifier (`cli_ticket_state.classify`, behind `_partition_workable`) puts every open ticket into exactly one bucket. The footer, `core-quals`, `slice-quals` and the `/goal` stop proof all read it, so their numbers agree. `--explain` prints every ticket with its bucket and the reason, `--conflicts` only contradictory label pairs. Use them before you explain a number.

**Which tickets a box counts**

- Core or gatekeeper box (`core-quals`): the core partition plus every open `needs-gatekeeper`, `ready-for-review` or `gk-processing` ticket of any stream, because only this box can act on a hand-off. Another stream's owner question is hidden there and counts on that stream's box; a stream without a live box keeps it here.
- Sub-dev box (`slice-quals`): its own slice (assigned, authored or labelled `stream:<me>`) minus what the gatekeeper has.
- `--role review|infra|quality` splits the core set without overlap: label `gk-quality` → quality (it wins over `infra`), `infra` or `architecture-rework` → infra, everything else → review. The gatekeeper box has a window for each: `gk`, `gk-infra` and `gk-quality` (delivery quality: review lenses, bounce causes, hand-off evidence).

**Order of the decision, first match wins**

1. An owner question → `U`: `needs-answer`, `needs-decision`, `needs-owner-action`, or `needs-acceptance` whose client message was not sent yet. It beats every hand-off label and `ops-wait`. Exception: `prio:bounce` on a `needs-acceptance` ticket → `I`, because rework was asked for. A ticket this box asked about with an unanswered `❓` is `U` whatever its labels say.
2. `ops-wait` → `W`; `prio:bounce`, a hand-off label or `verify-on-copy` next to it → `I`. A plain `ops-wait` without a valid wait line → `I` (DEEP-2).
3. `C`: the fix is on main and live. Close it. A bounce, an acceptance, `verify-on-copy`, a hand-off label, an open PR, a reopened ticket or open `- [ ]` lines keep it out of `C`.
4. `P`: a linked PR is in CI. `M`: merged and not on main yet, or on main and not on PROD yet. An open `- [ ]` line in the description, or an epic, keeps a merged ticket of this box in `I`, also until its lines were read after the push. Tick what is done. When only the release is left, a box that releases makes it; a stream hands it off or sets `ops-wait` with the release by its name.
5. `gk` on a sub-dev box: handed over. Everything else is `I`.

Tickets labelled `autopilot-skip` (shown as `skip N`) or `ops-channel` (a permanent operations ticket, shown nowhere) are in no bucket.

`--count` is `I` plus `C`; it does not include `P`, `U` or `W`. When `gh` fails, the segment is left out instead of showing a wrong number.

#### `I`

- **`--list`** has the action in its third column. `implement` = write the code here. `action-only` = a stream's hand-off that this box must review, merge, release and then return or close; it is still your `I` (`gk-processing` means you already picked it up). `dep-wait:<refs>` = blocked by an open `Depends-on:`, counted but not dispatchable. `released` = live, close it.
- If a ticket belongs to someone else, move its label instead of explaining the number: `infra` → the infra window, `prio:bounce` → back to the stream, `needs-answer` / `needs-decision` → `U`, `ops-wait` → `W`. A message that calls items of your own `I` someone else's is blocked by `stop-check-prose-violations.sh`.
- `N rot` counts live fixes whose open lines have not changed for 2 days; `--list` puts them first, and `python3 ~/devel/airuleset/airuleset.py close-released --rot` prints what to do with each line.
- `I N▲` = more tickets were created than closed today. `bounce N` = returned hand-offs, the most urgent.

#### `U`: the owner must answer, approve or do something

- `--waiting` lists it with a reason: `answer`, `decision`, `action`, `acceptance` (the draft was shown to the owner), `queued` (the draft is ready and waits its turn), `ping` (an unanswered `❓` without its own ticket; one that names no ticket at all counts together with a listed ticket nobody else asked about, other than an acceptance, and stands below in a `#` line). `no-question!` or `no-action!` means the owner was never told: send the question or the notice.
- The owner is not a third party. A physical step, their presence at a rig or an event they run is `needs-owner-action`, also when `ops-wait` is set. You remove the label with evidence that the step was done.
- **When the owner asks "U N?"**, deliver the questions one at a time, each as its own full block (`user-questions-slovak`), the next after the answer. The `--waiting` table is for you.
- Acceptance drafts of one feature family are one question (DEEP-2).
- A `U` ticket holds the loop open (the goal ends at `I=0 U=0 W=0`), but never keeps you from other work. Once a day the watchdog asks an armed session to check that every `U` is still an open question; remove the label and the question entry of an answered one, then run `tickets-status --refresh`.

#### `gk`: the gatekeeper has it

- The count holds from the hand-off to the return: `ready-for-review` or `needs-gatekeeper`, then `gk-processing`, which the gatekeeper sets at pickup. Without a label (a fork's own label change often fails with 403) a `READY-FOR-REVIEW:` comment counts, until a newer gatekeeper action follows it in the timeline: the queue label removed or the ticket closed.
- After the deploy the gatekeeper replaces its labels with `verify-on-copy` and comments the deployed version and the `REFRESH-DEV-BOX-FROM-PROD: <stream>` to run. That is the stream's `I`: refresh the copy, check the change there and post `Verified-on-copy: refresh <id> at <ISO-UTC> — <what was checked>`. Only then can the ticket close or go to acceptance. After 24 hours without that comment the Stop hook blocks the session's turn.
- Exception: on odoo-erp the stream that delivered the ticket closes it itself after its own check (`pr-merge-policy`).
- `python3 ~/devel/airuleset/airuleset.py labels --ensure` creates these labels in a repo.

#### Segments about the box

Each reads a local file that the watchdog writes and is left out when that file is old. A red segment needs an action, the others inform.

- `disk NN%`: the disk is at 95 % or more, or the disk guard could free nothing twice in a row. Below that the guard works by itself (`~/.claude/disk-guard/status.json`).
- `quota NN%`: this account is at 90 % of its disk quota or more and has less than 1 GiB left.
- `auth!`: a session's login is dead; it has to log in again. `stuck! <project>`: the watchdog cannot resume a session that stopped on an API error. `rel Nh`: the last production deploy is 3 hours old or more.
- `goal lost`: Claude Code ended this window's `/goal` after an error, mostly a login that was renewed under a running request. The window works no backlog until the owner types `/autopilot`. When they do not want it back, `/goal clear` typed between two turns takes the word away within a few minutes; otherwise it goes after a week.
- `shrink NM`: this transcript has at least 100 MiB. Exit and start `claude` again: the launcher shrinks the file first, about a minute per 700 MB.
- `reminders off N`: N of the automatic reminders this account should have are off, such as the one that has the `W` tickets looked through. `airuleset.py nudges status` names them, `nudges reset` puts them back; left out while all are on.
- `no-repo`: this directory is not a repository.
- On a narrow terminal the account e-mail is dropped first.
