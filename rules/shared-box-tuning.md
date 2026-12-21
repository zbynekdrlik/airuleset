---
paths:
  - "**/*cpu-map*"
  - "**/*irq*"
---

### Tuning a Shared Box Starts From Its History (#1490, owner 16.12.2026)

A shared rig box (strih-snv, stream-pp, …) runs programs of several projects. For weeks its CPU cores were moved back and forth: each session fixed one thing, broke another, and started from zero again. Owner: "zabudne že už niečo menil takým spôsobom 10krat a tak dokolečka idú tieto zmeny doľava doprava".

This covers every **tuning change** of such a box — CPU / IRQ placement and affinity (`taskset`, `CPUAffinity=`, `AllowedCPUs=`, `smp_affinity`, `rps_cpus`), priority (`chrt`, `renice`, RT), NIC rings, queues and coalescing (`ethtool -G/-L/-C/-K`), kernel knobs (`sysctl`, `isolcpus`, governor) — and every **request** for one to another project (a ticket or `peer_send`). It applies to the project that keeps the box too.

1. **Read the box's history first and cite the rows the change builds on.** The project that keeps the box declares where its history lives; print it with `python3 ~/devel/airuleset/airuleset.py measure history <box>`. Name the rows (date, ticket) in the change, the request and the commit. Over ssh to a box with a declared history, the rig guard refuses a tuning write without a `# tuning-history: <rows>` shell comment (a date, ticket or number) on the command; the first `peer_send` asking for one in a session is held back with this rule. No history declared yet → ask the keeping project to declare one (`measure boxes declare <box> --history owner/repo:path`) and read its rules file meanwhile.
2. **A change that reverses or re-shuffles an earlier row is never made or requested without the owner's go.** A row marked failed is never repeated. Ask the owner with the row it reverses and what is different now.
3. **A change is accepted only on a read under real production load** — the moved program's own loss counter (the intercom hub: `engine pump lost` seconds in its journal), during a service or a full E2E, not a quiet hour. Record the read as a dated row in the box's history. A quiet-window result stays unproven: its row says so, and the ticket keeps a `- [ ]` line to re-read it under load.

**Worked example (16.12.2026).** The 1.12. row moved the intercom hub to CPU 0 after a 1.5 h quiet read and was never re-read; the hub's journal lost pump blocks every day for two weeks. intercom then asked camera-box to move the hub to CPU 0-1 without reading the history and without the owner's go, and proposed RT priority (rejected: risk to OBS and capture). Right: `measure history strih-snv`, cite the failed 1.12. row, ask the owner, accept only after a read under service load.
