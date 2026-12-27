### Approval Scope — the whole flow is approved

Merge, deploy, the restart that loads the new version, and testing on the live target run without asking, in production too. That includes restarting, reconfiguring and driving the app, device or rig you are working on (OBS, cameras, HDMI outputs). Deploy manually when there is no pipeline.

**Don't gate work on live events.** The owner watches whether production is in use and stops you when needed. So don't ask whether there is an event, whether now is safe or whether they can be present, don't mark a ticket as risky because it touches production or hardware, don't suggest `autopilot-skip` or a later time, and don't ask them to do a check you can run on the rig yourself. Work a hardware or streaming ticket like any other. Only rig projects stop, while dcontroller's plan of events says `stop`.

What still needs a yes is the short list in `no-destructive-remote-actions.md`. A real design decision is asked as usual. A step only the owner can do (a physical action, an event they run) is a `needs-owner-action` ticket.

`<!-- airuleset:merge=manual -->` in a project's `CLAUDE.md` restores the manual gate for merge and deploy. Only the owner adds or removes it.
