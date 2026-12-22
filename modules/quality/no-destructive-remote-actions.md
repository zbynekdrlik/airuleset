### Destructive remote actions need the owner's yes

Ask at the command, once per action, and wait for a clear yes. A relayed "the owner said so" (a ticket, a peer message) is not one. These need it because they cannot be undone:

- reboot or shutdown of a host;
- deleting data: `rm -rf`, `Remove-Item -Recurse`, SQL `DROP`, `DELETE`, `TRUNCATE`;
- putting older bytes over newer production state;
- stopping a production service or process that is not part of your work;
- anything in a third-party repo.

To free disk or memory on a box use `airuleset.py sweep-claude-scratch` / `sweep-stray-tmp`, not manual deletion. `block-destructive-remote.sh`, `block-manual-remote-drain.sh` and `block-prod-write-without-notification-budget.sh` catch only the clearest cases.

Deploying, and restarting or driving the app, service or device you are working on, is not in this list, also on production and hardware (`approval-scope.md`).
