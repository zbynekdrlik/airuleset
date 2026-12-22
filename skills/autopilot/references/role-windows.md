# Declared role windows (gatekeeper box)

Read this when `airuleset.py status` prints a `role:` line for the pane, or its `goal:` row says `watch armed`. The windows are declared in `cli_fleet.py`: the gk review window (`review`), `gk-infra` (`infra`) and `gk-quality` (`quality`).

**Starting the loop.** `goal-arm --self` reads the pane's role and arms that role's variant from `goal_registry.py`. The `/goal` blocks in SKILL.md are the form without a role, so do not ask the owner to paste one here. Print instead: "this pane resolves to role `<role>`, `goal-arm --self` arms that variant; the `goal:` row of `airuleset.py status` confirms it."

**A watch window** (`steer=watch`, today `gk-quality`) has scheduled work and no `/goal`. `goal-arm --self` prints `watch armed (N triggers, next …)`; print no `/goal` line. The watchdog types each trigger as one line into the idle pane. Do the one job it names and end the turn. The box needs that delivery switched on once: `airuleset.py nudges on --kind watch-trigger`.

**Which tickets are yours.** `core-quals` and `slice-quals` take `--role review | infra | quality`. The three slices are disjoint and together make up the whole backlog:

- `--role infra` — tickets labelled `infra` or `architecture-rework`: CI workflows, hooks, gates, release chain, deploy tooling, runners, airuleset modules, skills and agents.
- `--role quality` — tickets labelled `gk-quality` in odoo-erp.
- `--role review` — everything else.

Work the slice of your window and list its owner questions only; another window asks its own. The review and quality variants prove an empty backlog with `core-quals --role <role> --count`; the infra variant uses `core-quals --count` without a role.
