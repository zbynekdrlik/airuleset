# machine-identities — History & Rationale (#1461)

Never injected. Holds the text that left the always-on module
`modules/core/machine-identities.md`, so nothing is lost when the module shrinks.

## Pre-#1461 module text (verbatim, 2026-12-21)

#1461 cut the migration history out of the always-on `**airuleset:**` bullet: the dates of the gk and subdev moves (2026-07-07, 2026-07-21/22), the Hetzner plans, the david→david1 rename (#537), the marek decommission (#882, odoo-erp 6257), the montalu deletion (#1306), the evidence tickets (airuleset 23, odoo-erp 1895) and the 2026-07-23 foreign-write incident. Every live address, every retired address and both owner directives (simap1 paused, webterm-only) stay in the module. The bullet also gained the environment-problem reporting path (a handover ticket with `Requested by`), the #1461 unattended-loops finding.

````markdown
### Machine Identities — dev1, dev2 & controller (don't probe, just know)

Three managed machines. Do NOT waste turns figuring out "which computer is this / where does X run" — the mapping is fixed:

| Name | Hostname | Tailscale (use this) | Role |
|---|---|---|---|
| **controller** | `airuleset` | `ar.newlevel.media` / MagicDNS `airuleset` / `100.101.214.103` | airuleset SoT. `push` runs HERE. Hosts webterm lanes. Break-glass: `docs/break-glass.md`. |
| **dev1** | `dev1` | `dev1` / `100.104.8.125` | Primary workstation. Most projects live here. Deploy target. Hosts the file-drop. |
| **dev2** | `dev2` | `dev2` / `100.82.64.27` | Secondary. GPU/CUDA workloads + a few projects (e.g. `bakerion-ai`, `presenter`, `codex-bridge`). |

**Address by TAILSCALE, not the LAN IP.** LAN IPs drift; tailscale IPs and MagicDNS names are stable. Controller: `ar.newlevel.media` or MagicDNS `airuleset`.

- **Which am I on?** `hostname` → `dev1` / `dev2` / `airuleset` (controller). Or `tailscale ip -4`.
- **SSH:** dev1→dev2 `ssh newlevel@dev2`; dev2→dev1 `ssh newlevel@dev1`. MagicDNS resolves from any tailnet node.
- **airuleset:** `python3 airuleset.py push` runs on the controller (`airuleset@100.101.214.103`) and deploys to ALL managed targets: dev1 (`newlevel`), dev2 (`newlevel`), the odoo-gatekeeper VPS (`gatekeeper` user ONLY since 2026-07-22 — Hetzner cx23 **`gk.newlevel.media`** = public `88.99.170.148`, tailscale `100.90.94.41`, node `gatekeeper-cx23`, since 2026-07-07; the MagicDNS name `odoo-gatekeeper` and the prior HostKey box `100.77.52.43` / `202.148.55.31` — like the original `168.119.99.160` — are RETIRED, never use them), the **subdev VPS** (`david1` (renamed from `david`, #537, 2026-08-21) isolated sub-dev user, MIGRATED off the gk VPS 2026-07-21/22 — Hetzner cx33/nbg1 **`subdev`**, project odoo-subdev, tailscale `100.118.174.27` / MagicDNS `subdev` — the PRIMARY address for push + automation (address-by-tailscale rule); public name **`subdev.newlevel.media`** = `116.203.108.177` (A record since 2026-07-22) is the box's HUMAN-facing login name (the user + David ssh via it) and the fallback path when the tailnet is down; david1 is an isolated external-dev account for slovnormal odoo work (no sudo, no prod keys); autopilot authority: david1=fork-no-merge (`airuleset.py authority` — the /autopilot /goal template adapts per stream); marek stream DECOMMISSIONED #882 2026-09-05 (odoo-erp#6257); evidence: airuleset #23 + odoo-erp #1895) — the subdev VPS hosts the isolated sub-dev users (`david1`…; the montalu accounts were deleted 16.11.2026, #1306). Do not hand-edit those users' `~/.claude` — push manages them. And the airuleset REPO is written ONLY from its own session: a foreign project session that finds an airuleset problem files a ticket (`gh issue create -R zbynekdrlik/airuleset`) or redirects the user — never commits/pushes there itself (hook-enforced: `block-foreign-airuleset-write.sh`; incident 2026-07-23). **App-token streams (issue 888):** the `odoo-erp-stream-tokens` App is installed ONLY on `zbynekdrlik/odoo-erp` (adding airuleset would give every stream `contents:write` on airuleset's code), so a direct `gh issue create -R zbynekdrlik/airuleset` from a stream box gets 403. The relay path is `python3 ~/devel/airuleset/airuleset.py gk-request --title "..." --repo zbynekdrlik/airuleset` — the gk box has the owner identity and files it.
- **`simap1@subdev` is PAUSED (#851, owner directive 2026-09-02, customer/access dispute) — never ssh/deploy/heal/soniox-provision it until the owner deletes the `"paused"` flag on its `cli_fleet.REMOTE_HOSTS` entry.**
- **david1-8 + dominika = webterm-ONLY (#869, owner directive 2026-09-04) — direct SSH fallback len owner (zbynek) (#882: marek decommissioned); managed authorized_keys + sshd Match drop-in mechanicky cez `cli_webterm_only.py`.**

When the user says "deploy to both" / "on dev2" / "the other machine", resolve it from this table — never ask which IP or re-discover the hosts.
````
