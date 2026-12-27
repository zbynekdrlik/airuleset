---
paths: ["**/*"]
---

### Rig Services Follow dcontroller's Contract

For projects with `"domain": "av-rig"` in `projects-registry.json`. dcontroller's map is the one place where every rig service is set and watched, so every rig service, new or existing, provides dcontroller's contract. `rules/dante-naming.md` says the same for Dante names and patching.

Read the current contract before you add or change a service (its status, settings, machine, or switching it on and off): https://github.com/zbynekdrlik/dcontroller/blob/main/docs/rig-service-contract.md. Its fields are described only there. The contract is a minimum; a service keeps its full API.

- Before an install, a restart or a test on the rig, read `stop` in the plan of events, `GET https://dcontroller.newlevel.media/api/events`. While it is true, nothing is developed on the rig and no new version goes in; other work goes on. The owner keeps the plan there, and dcontroller tells the sessions of a change, of the stop 12 hours ahead and of its end.
- A new setting or state goes into the contract. A local UI on the box is for diagnostics.
- When the contract does not cover a need, dcontroller defines it: open a ticket in `zbynekdrlik/dcontroller` (`Requested by owner/repo#N`) and `peer_send` to `dcontroller` when its session is live. Do not make your own format.
- Every write from dcontroller is a confirmed change; your service logs who made it and the value before and after.
- The address of another service comes from dcontroller's configuration, never from your code.
