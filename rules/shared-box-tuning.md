---
paths:
  - "**/*cpu-map*"
  - "**/*irq*"
---

### Tuning a Shared Box Starts From Its History (#1490)

A shared rig box (strih-snv, stream-pp, …) runs programs of several projects. Sessions kept moving its CPU cores back and forth, because each one fixed its own program and did not know what had been tried.

This covers every tuning change of such a box: CPU and IRQ placement (`taskset`, `CPUAffinity=`, `AllowedCPUs=`, `smp_affinity`, `rps_cpus`), priority (`chrt`, `renice`, RT), NIC rings, queues and coalescing (`ethtool -G/-L/-C/-K`), kernel settings (`sysctl`, `isolcpus`, governor). It also covers asking another project for one, by ticket or `peer_send`, and it applies to the project that keeps the box.

1. **Read the history and cite its rows.** Print it with `python3 ~/devel/airuleset/airuleset.py measure history <box>`. Name the rows you build on (date, ticket) in the change, the request and the commit. Over ssh, the rig guard refuses a tuning write without the shell comment `# tuning-history: <rows>` (a date, ticket or number). The first `peer_send` of a session that asks for tuning is held back once with this rule. If the box has no declared history, ask the keeping project to declare one (`measure boxes declare <box> --history owner/repo:path`) and read its rules file meanwhile.
2. **Reversing an earlier row needs the owner's go**, whether you make the change or ask for it. Tell the owner which row it reverses and what is different now. Do not repeat a row marked failed.
3. **Accept a change only on a read under real production load**: the loss counter of the moved program (for the intercom hub the `engine pump lost` seconds in its journal) during a service or a full E2E run. Record it as a dated row in the history. A result from a quiet hour stays unproven: its row says so, and the ticket keeps a `- [ ]` line to read it again under load.
