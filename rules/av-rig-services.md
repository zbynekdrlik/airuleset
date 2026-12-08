---
paths: ["**/*"]
---

### Rig Service Settings and State Belong to dcontroller (#1448, owner 7.12.2026)

Only audio/video rig projects (`"domain": "av-rig"` in `projects-registry.json`) get this rule. **dcontroller's map is the one place to set and watch every rig service**. It extends the Dante rule (`rules/dante-naming.md`: names and patching) to settings and state.

**One common contract, applied backwards too** (owner on dcontroller#197: "nesmie to znížiť kvalitu projektov tým, že sa niečo unifikuje"). It is a FLOOR, never a ceiling: a service keeps its full API, dcontroller keeps its richer dedicated views. Every rig service, new or existing, exposes:

1. `GET /api/status` = `{app, version, run_id, health: "ok"|"warn"|"bad", problems: [text], ...service fields}`. The service judges its own health; dcontroller never guesses. Readers ignore unknown fields.
2. `GET /api/config` with an `ETag`. `PUT /api/config` takes the whole object with `If-Match`: 412 when stale, 400 `{"error": "<field> ..."}` when refused. It returns the applied config.
3. `GET /api/schema` = JSON Schema of the config (title, unit, min/max, enum). A field with `x-options: "<key>"` takes its picker from `GET /api/sources[key]`.
4. `GET /api/sources` = picker lists plus `errors[]`.
5. Optional: `GET /api/ws` pushes the status.
6. Optional status `links: [{id, to, kind, direction: "up"|"down"|"both", health, problems, detail, latency_ms}]`, one per connection held; `to` = a map name, `kind` = free text (vban, dante, hdmi ...), `latency_ms` = the leg's one-way latency in ms (absent = unknown). Drawn as map edges.

Discovery is dcontroller's config (host[:port] per site). Never hard-code another service's address.

- **A new setting or state goes into the contract**, never into a per-box UI only. A local UI may stay for diagnostics only.
- **Changes on dcontroller's side are its work**: a ticket in `zbynekdrlik/dcontroller` (`Requested by owner/repo#N`), plus `peer_send` to `dcontroller` when its session is live.
- **Every dcontroller `PUT` is a confirmed, logged change** (who, before, after), like a Dante patch. Your service logs the change it applied.
