---
paths:
  - "**/*dante*"
  - "**/*Dante*"
---

### Dante Names and Patching Belong to dcontroller

dcontroller owns the names of all Dante devices and channels, their grouping, the map of names and connections, renames and subscriptions (patching). Its policy is in `zbynekdrlik/dcontroller#164`. A rename made elsewhere breaks the subscriptions of other devices.

In every other project:

- Do not choose or change a device name, a channel label, a grouping or another device's subscription yourself. `block-dante-change-outside-dcontroller.sh` stops such `netaudio` commands.
- When you need a name, a patch or an exception, open a ticket in `zbynekdrlik/dcontroller` (`Requested by owner/repo#N`) and `peer_send` to `dcontroller` when its session is live. The owner starts that session, so otherwise the ticket is the record.
- Apply the layout dcontroller gives you, exactly and only on your own device. The hook lets such a command through, one change per command, when it ends with the comment `# airuleset:dante-ok dcontroller#<N>`.
- Reading names and subscriptions, and debugging your own device's audio path, needs no ticket.
