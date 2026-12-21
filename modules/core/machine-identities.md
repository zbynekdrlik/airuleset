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
- **airuleset:** `python3 airuleset.py push` runs on the controller (`airuleset@100.101.214.103`) and deploys to ALL managed targets: dev1 and dev2 (`newlevel`), the **gk VPS** (`gatekeeper` user only; **`gk.newlevel.media`** = public `88.99.170.148`, tailscale `100.90.94.41`, node `gatekeeper-cx23`) and the **subdev VPS** (tailscale `100.118.174.27` / MagicDNS `subdev` — the address for push + automation; **`subdev.newlevel.media`** = `116.203.108.177` is the human login name and the fallback when the tailnet is down). subdev hosts the isolated sub-dev users (`david1`…: no sudo, no prod keys; authority via `airuleset.py authority`). RETIRED, never use: `odoo-gatekeeper`, `100.77.52.43`, `202.148.55.31`, `168.119.99.160`. Do not hand-edit those users' `~/.claude` — push manages them. History: `.claude/rules-reference/machine-identities-history.md` (#1461).
- **The airuleset REPO is written ONLY from its own session** (hook: `block-foreign-airuleset-write.sh`). A foreign session that finds an airuleset problem — an environment problem too: a missing file, a dead credential, a tool that fails silently — files it as a handover ticket (`gh issue create -R zbynekdrlik/airuleset` with `Requested by <own owner/repo>#<N>`, `no-dropped-work.md`), never drops it. **App-token streams (issue 888)** get a 403 there (the `odoo-erp-stream-tokens` App is installed only on odoo-erp): relay via `python3 ~/devel/airuleset/airuleset.py gk-request --title "..." --repo zbynekdrlik/airuleset` — the gk box files it.
- **`simap1@subdev` is PAUSED (#851, owner directive 2026-09-02, customer/access dispute) — never ssh/deploy/heal/soniox-provision it until the owner deletes the `"paused"` flag on its `cli_fleet.REMOTE_HOSTS` entry.**
- **david1-8 + dominika = webterm-ONLY (#869, owner directive 2026-09-04) — direct SSH fallback len owner (zbynek) (#882: marek decommissioned); managed authorized_keys + sshd Match drop-in mechanicky cez `cli_webterm_only.py`.**

When the user says "deploy to both" / "on dev2" / "the other machine", resolve it from this table — never ask which IP or re-discover the hosts.
