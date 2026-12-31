---
name: notification-mechanics
description: How a question, a script's notice, a page and a ticket's card travel. Load when debugging notify.
user-invocable: false
disable-model-invocation: true
---

### Notifications: what you write, what you send, how it works

A question, finished work, a state or a result goes to nobody's Discord (owner, 31.12.2026). So do not call the discord `reply` tool or `PushNotification` to announce a merge, a deploy, a green CI or a finished ticket, and a project does not post there with its own code either: its page, its log or CI shows it. A thread in which a project talks with people on the owner's order is something else; answer there with a new message, not `edit_message`, because an edit does not ping.

#### A question

The Stop hook `question-to-footer.sh` (`question_footer.py`) takes a `❓ NEEDS YOU:` last line or a `❓ ASKED:` line, with everything from the `**Otázka — projekt …:**` line on, into `~/.claude/discord-questions.json`. The footer counts it in `U` until a person types in that session. A draft that a gate refused is not taken. Write everything the reader needs inside the block, up to about 1800 characters; a longer one loses its middle.

- `NEEDS YOU`, `ASKED` and `DONE` stay English, the hooks look for them.
- Woken again on the same open question, repeat only the bare `❓ NEEDS YOU:` line, byte-identical. A reworded line counts as a new question. A `❓ ASKED` line is never repeated.
- **Inside an armed `/goal`** (the footer shows `◎ /goal`) a finished, verified ticket ends with `✅ DONE`; the armed goal shows that the loop goes on. `⏳ WORKING` is only for something still running.

#### A notice of a script

`airuleset.py notify --body <text> --owner-notice <slug> --cwd <repo>` puts it into the footer `U` of that project, `--clear-owner-notice <slug> --cwd <repo>` takes it back once the condition is gone. In our own code the same is `cli_owner_notice.tell` and `clear`.

#### A page

Two names ring on the owner's phone, each only from its own account (`notify.PAGE_OF`): `page:prod-<instance>` when a customer's production is down, dcontroller's `page:lost-<venue>` when picture or sound is lost at an event.

```bash
python3 ~/devel/airuleset/airuleset.py notify --dedup-key page:prod-<instance> --body "<čo nejde, od kedy>"
```

One check pages at most once per 10 minutes, and at once again when Discord gave no answer. An account without the bot's token hands the page to `newlevel` on its computer (`notify/relay.py`). The command exits 1 for a page nobody got, also for a name that is not taken, and with `--dry-run` for one nobody would get: judge by the exit code. A new name needs the owner's word and a line in `PAGE_OF`.

#### The card of a finished ticket

After the merge and the post-deploy check the `/autopilot` worker records one card per ticket, also inside a batch:

```bash
python3 ~/devel/airuleset/airuleset.py notify --run-card --repo <owner/name> --issue <N> \
  --goal "<čo sa chcelo>" --achieved "<čo je hotové>" --version "<verzia prečítaná zo stránky>" [--url <kde to vidno>] [--handoff]
```

It prints `suppressed` and exits 0; an empty phrase in `--achieved` is refused. `subagent-stop-check-run-card.sh` stops a worker that claims a merged and closed ticket without a card.

Every call, sent or not, leaves a line with its reason in `~/.claude/notify-delivery.log`.
