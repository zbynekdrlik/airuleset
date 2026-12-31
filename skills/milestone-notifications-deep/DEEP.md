### Device notifications: what you write and what you send

The hooks send everything from the status marker: `❓` at once, `✅` when the owner is idle or away, `⏳` never. So do not call the discord `reply` tool or `PushNotification` to announce a merge, a deploy, a green CI or a finished ticket. (In a live Discord conversation, answer with a new message, not `edit_message`; an edit does not ping.)

**Who gets what** (`notify.DISCORD_READERS`, `notify.PAGES`)

- Nobody gets questions, finished work or cards in Discord (owner, 31.12.2026): they are logged as `suppressed`. The owner and the developers read the footer `U N` and the web terminal; a script puts its notice there with `--owner-notice <slug>` and takes it back with `--clear-owner-notice <slug>`.
- Two pages ring on the owner's phone: `page:prod-<instance>` when a customer's production is down, and dcontroller's `page:lost-<venue>` when picture or sound is lost at an event.
- A project does not post there with its own code either: no results of tests or deploys, no states, no "is fine again". Its page, its log or CI shows them. A thread in which a project talks with people on the owner's order is something else.

**What the text is**

- `✅ DONE:` one short Slovak line, for example `✅ DONE: nasadené v1.2.3, CI zelené`.
- `❓` forwards the whole block from the `**Otázka — projekt …:**` line to the marker line, up to about 1500 characters. Everything the reader needs is inside it (`user-questions-slovak`). A longer block loses its middle.
- The keywords `NEEDS YOU`, `ASKED` and `DONE` stay English, because the hooks look for them.
- Woken again on the same open question: repeat only the bare `❓ NEEDS YOU:` line, byte-identical. A reworded line counts as a new question. A `❓ ASKED` line is never repeated.

**Inside an armed `/goal`** (the footer shows `◎ /goal`) a finished, verified ticket ends with `✅ DONE`; the armed goal shows that the loop goes on. `⏳ WORKING` is only for something still running. When the ticket's card was delivered, `notify-discord-pending.sh` does not send a second ping for its `✅`; without a delivered card the ping goes out.

#### The one message you send: the per-ticket card

After the merge and the post-deploy check the `/autopilot` worker sends one card per ticket, also inside a batch:

```bash
python3 ~/devel/airuleset/airuleset.py notify --run-card --repo <owner/name> --issue <N> \
  --goal "<čo sa chcelo>" --achieved "<čo je hotové>" --version "<verzia prečítaná zo stránky>" [--url <kde to vidno>]
```

`--goal` and `--achieved` are plain Slovak without technical terms. The command exits non-zero when the card was not delivered; `suppressed` counts as delivered. `subagent-stop-check-run-card.sh` stops a worker that claims a merged and closed ticket without a card, and watchdog job 25 finds merged tickets with no card. Failures are in `~/.claude/notify-delivery.log`. The supervisor only checks that the card was sent.
