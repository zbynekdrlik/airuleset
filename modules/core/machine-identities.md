### Machine Identities — dev1, dev2 & controller

| Name | Hostname | Tailscale | Role |
|---|---|---|---|
| **controller** | `airuleset` | `ar.newlevel.media` / `100.101.214.103` | airuleset source of truth; `push` runs here; hosts the webterm lanes. Break-glass: `docs/break-glass.md`. |
| **dev1** | `dev1` | `100.104.8.125` | Primary workstation, most projects, the file-drop. |
| **dev2** | `dev2` | `100.82.64.27` | Not ours, nothing new goes there (has `bakerion-ai`, `presenter`, `codex-bridge`). |

- Use the tailscale name or IP; LAN IPs change. `hostname` says where you are. "Both" or "the other machine" means this table, so don't ask which IP.
- SSH: dev1→dev2 `ssh newlevel@dev2`, dev2→dev1 `ssh newlevel@dev1`.
- `python3 airuleset.py push` runs on the controller and deploys to every managed account. It owns their `~/.claude`, so don't hand-edit it.
- **Gatekeeper VPS**: `gk.newlevel.media`, tailscale `100.90.94.41`, user `gatekeeper`. The name `odoo-gatekeeper` and its older addresses are retired.
- **subdev VPS**: tailscale `100.118.174.27` (`subdev`); `subdev.newlevel.media` is the login name for people and the fallback when the tailnet is down. It hosts the isolated sub-dev users. david1 is an external developer on slovnormal Odoo: no sudo, no prod keys, authority `fork-no-merge`.
- **`simap1@subdev` is paused** by the owner (customer dispute): no ssh, deploy or repair until the owner removes `"paused"` from its `cli_fleet.REMOTE_HOSTS` entry.
- **david1-8 and dominika are webterm-only**; direct SSH is the owner's fallback (`cli_webterm_only.py`).
- **The airuleset repo is written only from its own session** (`block-foreign-airuleset-write.sh`). From another project, file `gh issue create -R zbynekdrlik/airuleset`. A stream box gets 403 there and uses `python3 ~/devel/airuleset/airuleset.py gk-request --title "..." --repo zbynekdrlik/airuleset`.
