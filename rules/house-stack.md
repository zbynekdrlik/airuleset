---
paths:
  - "**/Cargo.toml"
  - "**/Trunk.toml"
---

### House Stack — the default for every NEW app (#1333)

A new standalone app or deployable (a new repo, or a new deployable inside a house project) is built on this stack. Read it before you choose any technology, in an empty repo too. Projects started on randomly chosen technologies had to be rebuilt.

An existing project keeps its own stack, but takes the shared parts below too, each by a ticket after which its own copy is deleted. Its stack is the `stack` field of its row in airuleset's `projects-registry.json` (`house`, or a platform id such as `odoo`, `n8n`, `python-tooling`; the list is `cli_stack_scope.STACK_IDS`). Only airuleset sets that field. A new repo of a kind that has a platform id follows that platform, and airuleset records its `stack` after onboarding. A component that deviates in a house project is maintained until its migration ticket lands; new features use the house stack or need the marker below.

| Layer | Applies when | Technology | Reference | Last reviewed |
|---|---|---|---|---|
| Workspace | every app | Rust Cargo workspace, crates `crates/<prefix>-*` | wall-bridge `wb-*` | 21.11.2026 |
| Service | an app that runs as a service or serves a UI / API (not a CLI or library) | axum + tokio; `GET /api/status` (JSON incl. version); WebSocket for live state | songplayer `sp-server` (`/api/v1/status` with the version, WebSocket); fohmixer `fohmixer-hub` (`/api/version`, WebSocket) | 21.11.2026: crates.io axum 0.8.9, tokio 1.54 |
| Web UI | an app with a UI | Leptos (latest 0.8.x) CSR → WASM (`wasm32-unknown-unknown`), built by Trunk, served by the axum service; PWA; version visible on the dashboard; where the user arranges controls or panels, a customizable UI (ARRANGE: reorder + hide/show, saved server-side) | fohmixer `crates/fohmixer-ui` (ARRANGE: `crates/fohmixer-ui/src/behave/arrange_drag.rs` + `behave/arrange_edit.rs`) | 21.11.2026: crates.io leptos 0.8.23, trunk 0.22.2 (fohmixer-ui, sp-ui still 0.7) |
| Tray | a desktop app (Windows or Linux) | `wstack-tray` (from `wstack`, by a git tag) in a `<prefix>-tray` crate; an app that is built with Tauri 2 uses its tray (no window needed) | intercom `tray` (`wstack-tray`); fohmixer `crates/fohmixer-tray` (Tauri 2 tray, no window) | 26.12.2026: wstack v0.8.0 |
| Graphics engine | a Windows app that renders video | `windows` crate Direct3D 11; NDI between PCs, Spout inside one PC; frames paced on vblank | songplayer `sp-gpu` (D3D11 compositor + Spout senders), wall-bridge `wb-spout` / `wb-scanout` | 21.11.2026: crates.io windows 0.62.2 (sp-gpu, wall-bridge 0.58) |
| Windows build | a Windows app | release artefacts come from the CI Windows runner; the local check is the dev1 cross-build `cargo build --release --target x86_64-pc-windows-gnu` (target + mingw are system-wide; never install a toolchain in the account) | wall-bridge | 21.11.2026 |
| Install | a Windows desktop app with a UI or video | installer registers scheduled tasks (service, tray at the desktop user's logon, watchdog/update); logs in `C:\ProgramData\<App>\logs` | wall-bridge `installer/` | 21.11.2026 |

A headless Linux service uses the Workspace, Service and Web UI rows. A reference shows the shape; take versions from the "Last reviewed" cell, because the reference projects may be older. Not a reference: wall-bridge's dashboard (a static `index.html` without WebSocket).

#### Shared parts

Every project used to write these for itself, and a fault mended in one stayed in the others. This holds for a file in an existing crate as for a new app. Look here first and name the row in the design's `Architektúra:` section. A need or a bug goes to the project named, or through airuleset when you have no link to it.

- **Dante** (discovery, flows, sending and receiving, health): `dstack`, by a git tag. An application embeds its crate `dlink`.
- **Sample-rate conversion:** `dstack-resample` in `dstack`.
- **PTP clock:** `dsync`, asked for through `dstack`, which decides it.
- **Network video (NDI):** `nstack`, a library file of its release that the program opens at run time; from Rust with `av-ndi` of `vstack`. It is private, airuleset gives the access.
- **Video** (switching, capture, encoding, display): `vstack`, by a git tag.
- **Around a page:** `wstack`, by a git tag. HTTPS under the public name, login, listening in the browser, tray icon, look and controls (these need Leptos 0.8 in the application). One part has its server half and its browser half together.
- **Sound:** `astack`, by a git tag. Equaliser, dynamics, loudness, hosting plug-ins and showing their windows, our own replacements of them, running a trained network in the sound thread. It knows nothing of pages. Training a network is a project of its own (`dfb`), which hands over the finished model.

`wstack` and `astack` began on 25.12.2026 and fill up part by part. When a part you need has no tag there yet, ask airuleset before you write one: it exists in another project already, or yours becomes the first. The stack's own session moves a part in, with its tests. The move is done when each application has deleted its own copy.

#### Exceptions

Another technology in a house project needs the owner's approval, recorded in the repo-root `CLAUDE.md` as `<!-- airuleset:stack-exception <what> — <owner ref> -->`. `<what>` names one technology (React, askama, plain JavaScript, …), one marker each. `<owner ref>` is the `#N` or GitHub URL where the owner approved it; never add the marker on your own judgement. A project's `## Stack` section only restates house rows; anything else in its Technology column needs the marker too.

Gates check this in house projects and unregistered repos: a `package.json` Write or Edit that brings a new JS UI framework is refused, and after a package-manager command the repo is compared with the default branch, so committing does not make a framework allowed. `onboard-project --audit` reports `stack-unpinned` (no known `stack`), `own-copy` (an own HTTPS certificate, tray icon or audio player in the browser, which `wstack` has) and one `stack-deviation` per technology without a marker: a JS framework, a template or UI crate (askama, tera, maud, yew, dioxus, sycamore, actix-web, warp, rocket, egui, iced, slint), hand-written JS outside a Trunk or WASM crate, or a foreign row in `## Stack`. Not counted as hand-written: vendored files, wasm-bindgen / Trunk output, generated reports, tooling dirs, gitignored paths and inline blocks with a non-JS `type=`.

#### Stack evolution

The stack is a default that keeps improving.

- **At every design step (`Architektúra:`)** check for each layer you touch whether a clearly better option exists today, from release notes, source, docs or benchmarks you read, not from memory.
- **Found one:** neither use it silently nor stay silently on the weaker one. Propose it with evidence (what, why it is better for this need, cost of moving, affected projects) on the one open airuleset ticket labelled `stack-proposal` + `needs-decision`. If none is open, file it: `gh issue create -R zbynekdrlik/airuleset -l stack-proposal -l needs-decision` with the lines `Scope-gate: needs-user-decision`, `Dedup-checked: label stack-proposal` and `Requested by <owner>/<repo>#N`, then `peer_send` it to airuleset. An app-token stream files it through `python3 ~/devel/airuleset/airuleset.py gk-request --repo zbynekdrlik/airuleset`. Your design ticket links it and goes on with the current row; the owner decides.
- **Approved:** airuleset updates the row and its "Last reviewed" cell, and each affected project gets an upgrade ticket.
- **Rejected:** airuleset adds a line with the reason under Considered; propose it again only with new evidence.

**Considered (rejected, with reason):** none yet.

#### Web UI

Every web UI of a house app is Leptos compiled to WASM and served by axum: the wiring is checked at compile time, there is one language and no npm, and the logic is tested with `cargo test`. That excludes plain HTML/JS/CSS, React, Vue, Svelte, Angular, Yew, Dioxus, Sycamore, server-side templates (Tera, Askama, Maud) and htmx. A small or simple dashboard is no exception.

- **CSR** is the default: `trunk build --release` gives a static `dist/`.
- **SSR** (cargo-leptos on axum) only when the project needs server functions or server-side HTML; write the reason down.
- Integration tests of a crate are one program: `tests/<name>/main.rs` with the test files as its modules. Every file directly in `tests/` links the whole crate again, and each version bump builds them all once more (vstack: 164 programs to 53, a clean test build from 7 to 4 GB). A test that needs its own process stays a separate file.
- Every UI feature has three tiers of tests: business logic in plain Rust types with `cargo test`, component behaviour with `wasm-bindgen-test`, and the user's workflow with Playwright against the running app, with zero console errors.

#### Tray

Every Rust app that serves a web UI and runs on a desktop machine (Windows or Linux) has a tray that starts at the desktop user's logon, next to the service. Both variants from the table are accepted. It has:

- **Status:** the service state, in the tooltip or the menu.
- **Open <app>:** opens the local web UI in the browser.
- **Copy URL:** copies its URL to the clipboard.
- **Exit:** ends the tray only; the service keeps running.

The tray counts as present with one of the crates `tray-icon`, `tray-item`, `ksni`, `trayicon`, `systray`, with `tauri` and its feature `tray-icon` or `system-tray`, or with a `*-tray` crate. Otherwise `onboard-project` files a foundation ticket and `--audit` reports `missing-tray`. An app that never runs on a desktop (a VPS) opts out in its `CLAUDE.md` with `<!-- airuleset:tray=n/a <reason> -->`.
