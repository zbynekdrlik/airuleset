### Access to project machines: the `fleet` gateway

Every project reaches its machines through the remoteos `fleet` MCP server (`ListMachines` / `MachineTools` / `Call`); files go with `remoteos-call <machine> put <local> <remote>`.

When access you need fails (`fleet` not connected, `unreachable through the gateway`, `not allowed for this token`, `Unauthorized`), stop that part in the same turn, ask the owner with `❓` (machine, exact error, what is blocked) and tell remoteos-mcp with `peer_send` (airuleset when you have no link to it). Don't go around the gateway through another machine or ssh. `[offline]` only means the machine is switched off: say so, no question.

Unattended code (CI, a watchdog) may use ssh for files, commands and process queries, but not for anything on the desktop: an ssh session cannot see it. More: skill `windows-remote-gui`.
