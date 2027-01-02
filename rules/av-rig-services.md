---
paths: ["**/*"]
---

### Rig Services Follow dcontroller's Contract

For projects with `"domain": "av-rig"` in `projects-registry.json`. Each rig service, new or existing, provides the contract of dcontroller's map, which sets and watches it. For Dante names and patching: `rules/dante-naming.md`.

Read the contract before you add or change a service (status, settings, machine, on and off): https://github.com/zbynekdrlik/dcontroller/blob/main/docs/rig-service-contract.md. Its fields are described only there. The contract is a minimum; a service keeps its full API.

- Before an install, a restart or a test on the rig, read `stop` in dcontroller's plan of events. While it is true, nothing is developed or installed there without dcontroller's go. That go replaces the owner's yes. dcontroller announces changes, the stop 12 hours ahead and its end.
- Once a venue is on, finish what waited for it, so the event tests it.
- Your own delays are by hours, never by days. What waited for a Sunday service moves from 13:00, once `stop` is false, on all computers side by side.
- Hours come from dcontroller alone: tell its session which part, from when, how long, and the ticket. Up to 15 minutes need only the lease. `bookings` in http://dev1.lan:8890/rig-lease.json shows who is next. A long trial runs without a lease and leaves within five minutes when asked.
- PP follows SNV: what works at SNV goes to PP without a question, same version, settings and PC tuning. A change is finished at both venues, and the report says what changed at PP. Ask only about what is not proven at SNV or a step by hand at PP. A difference the owner decided stays (PP's network devices read-only, no paid AI keys).
- A new setting or state goes into the contract; a UI on the box is for diagnostics.
- What the contract lacks, dcontroller defines: a ticket in `zbynekdrlik/dcontroller` (`Requested by owner/repo#N`) and a `peer_send` when its session is live. Do not make your own format.
- Every write from dcontroller is a confirmed change; your service logs who made it and the value before and after.
- The address of another service comes from dcontroller's configuration, never from your code.
