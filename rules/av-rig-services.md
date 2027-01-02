---
paths: ["**/*"]
---

### Rig Services Follow dcontroller's Contract

For projects with `"domain": "av-rig"` in `projects-registry.json`. dcontroller's map is where every rig service is set and watched, so each one, new or existing, provides its contract. `rules/dante-naming.md` says the same for Dante names and patching.

Read the contract before you add or change a service (status, settings, machine, on and off): https://github.com/zbynekdrlik/dcontroller/blob/main/docs/rig-service-contract.md. Its fields are described only there. The contract is a minimum; a service keeps its full API.

- Before an install, a restart or a test on the rig, read `stop` in dcontroller's plan of events (see the contract). While it is true, nothing is developed or installed there without dcontroller's go. That go is enough, without a yes from the owner. dcontroller announces changes, the stop 12 hours ahead and its end.
- Once a venue is on, finish what waited for it before the event, so the event tests it.
- Your own delays are by hours, never by days (owner). What waited for a Sunday service moves from 13:00, as soon as `stop` is false, on all computers of the venue side by side, in the hours dcontroller gives.
- Hours come from dcontroller alone: tell its session which part you need, from when, how long, and the ticket. Up to 15 minutes need only the lease. `bookings` in http://dev1.lan:8890/rig-lease.json shows who is next. Nobody takes a computer for days: a long trial runs without a lease and leaves within five minutes when asked.
- PP follows SNV: what works at SNV goes to PP without a question, same version, settings and tuning of the PCs. A change is finished when it is at both venues, and the report says what changed at PP. Ask only about what is not proven at SNV or a step by hand at PP. A difference the owner decided stays (PP's network devices read-only, no paid AI keys).
- A new setting or state goes into the contract; a UI on the box is for diagnostics.
- When the contract does not cover a need, dcontroller defines it: a ticket in `zbynekdrlik/dcontroller` (`Requested by owner/repo#N`) and a `peer_send` when its session is live. Do not make your own format.
- Every write from dcontroller is a confirmed change; your service logs who made it and the value before and after.
- The address of another service comes from dcontroller's configuration, never from your code.
