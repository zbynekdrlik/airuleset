---
paths: ["**/*"]
---

### Rig Services Follow dcontroller's Contract

For projects with `"domain": "av-rig"` in `projects-registry.json`. dcontroller's map is the one place where every rig service is set and watched, so every rig service, new or existing, provides dcontroller's contract. `rules/dante-naming.md` says the same for Dante names and patching.

Read the current contract before you add or change a service (its status, settings, machine, or switching it on and off): https://github.com/zbynekdrlik/dcontroller/blob/main/docs/rig-service-contract.md. Its fields are described only there. The contract is a minimum; a service keeps its full API.

- Before an install, a restart or a test on the rig, ask dcontroller's plan of events for `stop`, the way the contract describes it. While it is true, nothing is developed on the rig and no new version goes in; other work goes on. The owner keeps the plan there, and dcontroller tells the sessions of a change, of the stop 12 hours ahead and of its end.
- Hours on the rig come from dcontroller alone. Tell its session which part you need (`stream-snv`, `strih-snv`, `stream-pp`, …), from when, for how long, and the ticket; up to 15 minutes need only the lease. Who comes next stands under `bookings` in http://dev1.lan:8890/rig-lease.json. Nobody takes a computer for days, because the others stand still meanwhile: a long trial runs beside them without a lease and goes off within five minutes when somebody needs the computer.
- PP follows SNV: what runs at SNV and works there goes to PP without a question, in the same version, with the same settings and tuning of the PCs. A change is finished when it is at both venues, and your report says what changed at PP. PP has its own plan of events. Ask only about something that is not proven at SNV or a step by hand at PP. Where the owner decided a difference (PP's network devices are read-only, no paid AI keys there), it stays.
- A new setting or state goes into the contract. A local UI on the box is for diagnostics.
- When the contract does not cover a need, dcontroller defines it: open a ticket in `zbynekdrlik/dcontroller` (`Requested by owner/repo#N`) and `peer_send` to `dcontroller` when its session is live. Do not make your own format.
- Every write from dcontroller is a confirmed change; your service logs who made it and the value before and after.
- The address of another service comes from dcontroller's configuration, never from your code.
