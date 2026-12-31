---
name: notification-mechanics
description: Discord/phone pipeline internals — API-error watchdog, per-owner thread routing, per-ticket card composition. Load when debugging notify.
user-invocable: false
disable-model-invocation: true
---

### How the notifications work inside

For changing or debugging the notify hooks and the card. What a session writes is in `skills/milestone-notifications-deep/DEEP.md`.

#### The send hooks

- **`notify-discord-pending.sh`** (Stop) looks for a `❓ NEEDS YOU` last line or a `❓ ASKED:` line in the body and sends it at once, because Claude Code's `idle_prompt` event is unreliable over tmux and SSH. An identical question with no user prompt in between is sent once; `clear-question-dedup.sh` (UserPromptSubmit) resets that. A reworded question that is still unanswered edits the existing message (`notify --edit-question`), which does not ping again. A Stop that a gate rejected sends nothing (a fresh `/tmp/airuleset-*-block-<sid>` exists). On `✅ DONE` it records a pending line; on `⏳` or no marker it clears it. With an armed goal it skips the `✅` only when a delivered card for this repo is newer than the previous `✅`.
- **`notify-discord.sh`** (Notification, `idle_prompt`) sends the pending `✅` when the user is away.
- **`notify-discord-send.sh`** is the single send path of both: it composes the message, adds the mention, applies the owner policy to every target and posts.

#### What is suppressed

- **Owner policy.** `notify.DISCORD_READERS` lists who gets messages in Discord: nobody. Every target gets only the pages of `notify.PAGE_OF`. The rest is not posted and is logged as `suppressed`: in `notify.send()` for Python senders, through `notify --question-ping-off` for the shell path. A suppressed send with a key writes its marker as `suppressed`, which `marker_delivered` counts as delivered, so no gate waits for it.
- **`page:prod-<instance>`** (a customer's production is down) and dcontroller's **`page:lost-<venue>`** (picture or sound lost at an event) ring. The key is rewritten to a 10-minute bucket, so one check pages at most once per 10 minutes (again at once when Discord gave no answer). An account without the bot token hands it to `newlevel` on its computer (`notify/relay.py`). `notify` exits 1 for a page nobody got, also for a name that is not taken, and with `--dry-run` for one nobody would get; judge by the exit code.
- **Alarms about our own machines** (a dead box, a stalled collector, the outside health checks of the controller, a blocked account) go to the footer `U` with `cli_owner_notice.tell` and leave it when they are over.
- **Alert classes for the machine only** (`SUPPRESSED_ALERT_PREFIXES`: api errors, session limit, usage, token burn, fleet budget, OAuth revoke, autocompact thrash) never reach a device; `send()` returns `suppressed` and logs one line. The watchdog's automatic `continue` does not go through `send()` and is not affected. A dead fleet is reported by the conformance heartbeat (watchdog job 35).
- **Repo-health findings** (watchdog job 27, net drift) are written only to the journal and the footer's `I N▲`; there is no send call.

Every attempt, sent or not, is in `~/.claude/notify-delivery.log` with its reason.

#### Routing

The owner comes from the tmux session group (`AIRULESET_NOTIFY_OWNER` overrides it), the channel from the box's local channel `.env`:

- `DISCORD_NOTIFICATION_CHANNEL_<OWNER>`: the owner's own thread `claude-<owner>`; without it the shared `DISCORD_NOTIFICATION_CHANNEL_ID`.
- `DISCORD_NOTIFICATION_CHANNEL_<OWNER>_Q`: the separate thread for questions, `claude-<owner>-q`. Without it questions go to the normal thread. `notify --provision-question-thread` finds or creates it and stores the id; `install` does the same for an owner with question delivery on, and creates one only when the lookup clearly says there is none.
- `DISCORD_MENTION_<OWNER>`: the id of the mention in front of every message.
- `DISCORD_MIRROR_<OWNER>=<other>`: a parallel copy to a real person for an owner that is a session persona. Each target is filtered by its own owner's policy; a mirror that resolves to the same thread is skipped.

`notify --channel-id`, `--mention-prefix` and `--mirror-owners` print what a box resolves.

#### The per-ticket card

The card is composed in code from `notify --run-card`: header `🎫 #N` (no technical title), `🎯 Cieľ` (`--goal`), `✅ Dosiahnuté` (`--achieved`), `📦` the deployed version (`--version`), `🔗` where to see the change (`--url`, labels allowed as `Money Gate stav=…`; no PR or diff link) and `📊 Autopilot` with the number of open tickets left. `--handoff` makes the review variant without the deploy line. It is deduplicated on repo name and issue number; a failed send releases the claim, so a retry can send it. `notify --backfill-digest --repo <owner/name> --since <ISO>` sends one digest for closed tickets that never got a card; run it on the box that holds the checkout.
