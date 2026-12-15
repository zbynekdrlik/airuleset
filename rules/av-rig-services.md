---
paths: ["**/*"]
---

### Rig Services Follow dcontroller's Contract (#1448, #1484)

Only audio/video rig projects (`"domain": "av-rig"` in `projects-registry.json`) get this rule. **dcontroller's map is the one place to set and watch every rig service**. It extends the Dante rule (`rules/dante-naming.md`: names and patching) to settings, state and machines.

**dcontroller defines the contract; every rig service provides it, new and existing ones** (owner 14.12.2026, #1484). The text lives in ONE place: https://github.com/zbynekdrlik/dcontroller/blob/main/docs/rig-service-contract.md (version 2). Read it before you add or change a service. In short: `/api/status` (with `contract: 2`, `machine: {name, addresses}`, `state: "on"|"off"`), `/api/config` + `/api/schema` + `/api/sources`, the service's own on/off switch. It is a FLOOR, never a ceiling: a service keeps its full API.

- **A new setting or state goes into the contract**, never into a per-box UI only. A local UI may stay for diagnostics only.
- **A need the contract does not cover is dcontroller's to define**: a ticket in `zbynekdrlik/dcontroller` (`Requested by owner/repo#N`), plus `peer_send` to `dcontroller`. Never invent a parallel shape.
- **Every dcontroller write is a confirmed, logged change** (who, before, after), like a Dante patch. Your service logs the change it applied.
- Never hard-code another service's address; discovery is dcontroller's config.
