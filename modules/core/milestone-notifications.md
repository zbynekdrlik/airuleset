### Notifications

Questions, results and states do not go to Discord, also not from a project's own code; only a thread the owner gave a project to talk with people does. A question reaches its owner in the footer `U`; a script puts it there with `airuleset.py notify --body … --owner-notice <slug> --cwd <repo>`.

At merge you send the per-ticket card, `airuleset.py notify --run-card`; it must exit 0 (`suppressed` is fine), `subagent-stop-check-run-card.sh` checks it. Mechanism: skill `notification-mechanics`.
