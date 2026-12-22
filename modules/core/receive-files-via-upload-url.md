### Files and secrets from the owner

The owner works through a browser terminal and cannot copy files to a box, so don't ask for scp, sftp, an SSH key or a tunnel.

- **File:** `python3 ~/devel/airuleset/airuleset.py upload` prints a public drag-and-drop URL `https://drop-<box>.newlevel.media/<token>/`, or none and exit 1 (then repair the lane). Files land in `~/uploads/`, which is the owner's data and is never cleaned. Check the log path the command prints before you go on.
- **Password, key, token:** `secret request` receives it, `secret exec` uses it without showing it, `secret show --ttl 3600` delivers one to the owner. `secret show` needs the owner's click, so send it in a `❓` block with the `needs-owner-action` label. Never have a secret pasted into the chat; it stays in the transcript. Mechanics: `skills/receive-files-credentials/DEEP.md`.
- **Between boxes:** `share` it and send the URL; the other side runs `airuleset.py fetch <url>`.
