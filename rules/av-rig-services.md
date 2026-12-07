---
paths: ["**/*"]
---

### Rig Service Settings and State Belong to dcontroller (#1448, owner 7.12.2026)

This rule reaches ONLY the audio/video rig projects (`"domain": "av-rig"` in airuleset's `projects-registry.json`). **dcontroller's map is the one place to set and watch every rig service** (owner: one place to set e.g. vdisplay on cambox2). It extends the Dante rule (`rules/dante-naming.md`: names and patching) to settings and state.

**One common contract, applied backwards too** (owner on dcontroller#197: "nesmie to znížiť kvalitu projektov tým, že sa niečo unifikuje"). It is a FLOOR, never a ceiling: a service keeps its full API, dcontroller keeps its richer dedicated views. Every rig service, new or existing, exposes:

1. `GET /api/status` = `{app, version, run_id, health: "ok"|"warn"|"bad", problems: [text], ...service fields}`. The service judges its own health; dcontroller never guesses thresholds. Readers ignore unknown fields.
2. `GET /api/config` with an `ETag`. `PUT /api/config` takes the whole object with `If-Match`: 412 when stale, 400 `{"error": "<field> ..."}` when refused. It returns the applied config.
3. `GET /api/schema` = JSON Schema of the config (title, unit, min/max, enum). A field with `x-options: "<key>"` takes its picker from `GET /api/sources[key]`.
4. `GET /api/sources` = picker lists plus `errors[]`.
5. Optional: `GET /api/ws` pushes the status.

Discovery is dcontroller's config (host[:port] per site). Never hard-code another service's IP, port or DNS name in your project.

- **A new setting or state goes into the contract**, never into a per-box UI only. A local web UI may stay for diagnostics; it is not where the rig is configured.
- **Changes on dcontroller's side are its work**: a ticket in `zbynekdrlik/dcontroller` (`Requested by owner/repo#N`), plus `peer_send` to `dcontroller` when its session is live.
- **Every dcontroller `PUT` is a confirmed, logged change** (who, before, after), like a Dante patch. Your service logs the change it applied.
