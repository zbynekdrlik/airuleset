### Notifications

Delivery is automatic from the status marker; don't send pings by hand. zbynek gets only alarms on Discord and reads the rest in the footer; david gets questions, finished work and hand-offs. Text on a device is short Slovak.

The one thing you send is the per-ticket card at merge, `airuleset.py notify --run-card`. It must exit 0 (`suppressed` counts as delivered); `subagent-stop-check-run-card.sh` checks it. Mechanism: skill `notification-mechanics`.
