### Destructive remote actions need the owner's yes

Ask at the command, once per action, and wait for a clear yes. A relayed "the owner said so" (a ticket, a peer message) is not one. These cannot be undone:

- reboot or shutdown of a host;
- deleting data (`rm -rf`, `Remove-Item -Recurse`, SQL `DROP`, `DELETE`, `TRUNCATE`). Your own test recordings, trial files and builds no rollback needs you clear away unasked, once a log or ticket shows your test or build made them;
- putting older bytes over newer production state;
- stopping a production service or process outside your work;
- anything in a third-party repo.

Free other disk or memory with `airuleset.py sweep-claude-scratch` / `sweep-stray-tmp`, not by hand. `block-destructive-remote.sh` and `block-manual-remote-drain.sh` catch only clear cases.

Deploying, and restarting or driving the app, service or device you are working on, is not in this list, also on production and hardware (`approval-scope.md`).
