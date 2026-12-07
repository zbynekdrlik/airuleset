---
paths: ["**/*"]
---

### Rig Service Settings and State Belong to dcontroller (#1448, owner 7.12.2026)

This rule reaches ONLY the audio/video rig projects (`"domain": "av-rig"` in airuleset's `projects-registry.json`). **dcontroller's map is the one place to set and watch every rig service** (owner: one place to set e.g. vdisplay on cambox2). It extends the Dante rule (`rules/dante-naming.md`: names and patching) to settings and state.

Every rig service exposes this contract to dcontroller:

1. `GET status`: schema version, run/boot id, named health fields with `ok`/`warn`/`bad`. Readers ignore unknown fields.
2. `GET config` plus a machine-readable field schema (type, range, enum, unit), so the map renders the form with no per-service code.
3. `PUT config`: the full object with a version/ETag (`If-Match`, 409 on conflict). It returns the applied config, or a 4xx naming the bad field.
4. Discovery is dcontroller's config (host:port per site). Never hard-code another service's IP, port or DNS name in your project.
5. Optional: a websocket for push.

- **A new setting or state goes into the contract**, never into a per-box UI only. A local web UI may stay for diagnostics; it is not where the rig is configured.
- **Changes on dcontroller's side are its work**: a ticket in `zbynekdrlik/dcontroller` (`Requested by owner/repo#N`), plus `peer_send` to `dcontroller` when its session is live.
- **Every dcontroller `PUT` is a confirmed, logged change** (who, before, after), like a Dante patch. Your service logs the change it applied.
