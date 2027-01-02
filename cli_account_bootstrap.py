"""Project-account declaration + root bootstrap renderer (#960, #1184).

#1184 (owner ROZHODNUTÉ 2026-09-29): every project and its Claude session run in
a DEDICATED unix account named after the project, never under the shared
``newlevel`` account (weak shared password, NOPASSWD sudo, every fleet key in
its home). ``SERVICE_ACCOUNTS`` below is THE declaration of those project
accounts: for each one, its host, whether it has sudo (default NO), which
named credentials it receives (default none) and which humans get a webterm tab
to it. ``validate_account`` refuses anything the declaration does not state
explicitly. sudo is ENFORCED by the bootstrap (``cli_account_hardening``);
``secrets`` is a declarative inventory (nothing here provisions a credential,
so none arrives undeclared through this path).

#1232 (owner ruling 14.10.2026): there is NO network reach rule. The #1184/#1186
per-uid ssh egress table was routed around through any reachable host and
pushed a session to a riskier detour (a router changed through its web admin);
the bootstrap now only TEARS DOWN a table an earlier render installed. The
isolation that holds is the account itself: own home, secrets, sudo scope,
su/polkit lockout. ``sudo`` may be ``"commands"`` (#1186): ``sudo_commands``
then lists exact ``/usr/local/sbin/<account>-<name>`` scripts, and the bootstrap
proves each one root-owned and account-unwritable before the rule lands.

``render_root_bootstrap`` renders an IDEMPOTENT bash script that root runs ONCE
on the declared host. It creates the unix user, sets permissions, and installs
authorized_keys: the fleet push keys, the owner keys, and one forced-command
line per declared webterm human (``restrict,pty,command=`` attaching the
project's tmux session, nothing else). It enables loginctl linger. It installs
the privilege boundary (``cli_account_hardening``): the declared sudo policy
(none, failing LOUD on any route, or ONE scoped visudo-checked rule), the
teardown of a pre-#1232 ssh reach rule, and a su/polkit lockout — so the uid cannot become ``newlevel`` via its shared password.
Only then does it clone the project repo and create the project tmux session.

Module-level imports are stdlib plus the pure-render sibling
``cli_account_hardening`` (the L-E leaf convention); fleet/webterm constants
are imported LAZILY inside functions so the module loads with no side effects.
"""

import copy
import re
import shlex
import sys
import textwrap

import cli_account_hardening as hardening
from cli_account_packages import (  # noqa: F401  #973 steps, re-exported (#1401)
    _PACKAGE_NAME_RE, _render_system_packages_readback, _render_system_packages_step,
    _validate_package_names)
import cli_account_policy as policy
import cli_account_remote_writer as remote_writer
import cli_project_toolchain as toolchain


# #1184 declaration grammar — every value the renderer interpolates into a root
# script is validated against one of these first, ALWAYS with `fullmatch` (a
# `$` anchor would accept a trailing newline and split an authorized_keys or
# sudoers line).
_ACCOUNT_RE = hardening.ACCOUNT_RE
_TOKEN_RE = policy.TOKEN_RE
_SESSION_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")   # tmux rewrites '.'
_REPO_RE = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
_REL_DIR_RE = re.compile(r"(?!/)(?!.*(^|/)\.\.(/|$))[A-Za-z0-9_./-]+")
# (a scoped sudo command is checked by cli_account_hardening.sudo_command_problem)
_ONE_LINE_RE = policy.ONE_LINE_RE
# (sudo is cli_account_policy's)

# Accounts that are NEVER a project account: the shared legacy account, root,
# and the control/maintainer accounts.
_NEVER_PROJECT_ACCOUNTS = frozenset({"newlevel", "root", "airuleset",
                                     "gatekeeper"})

_ALLOWED_KEYS = frozenset({
    "host", "sudo", "sudo_reason", "sudo_commands",
    "secrets", "webterm_sessions", "system_packages", "repo",
    "project_dir", "tmux_session", "role", "github_app", "repo_secrets", "tools", "code_only", "handover", "statuses_write", "extra_repos", "former_repos", "release_reads", "starts_runs_in", "rtprio", "devices", "nic_noqueue", "target_cap_gb", "userns", "builtin_plugins_off", "repo_less", "memory_max_pct", "toolchain", "remote_writers",
})

# The defaults every declaration inherits. They are the SAFE direction: no
# sudo, no secrets. `host` defaults to the controller, where the
# pre-#1184 renderer ran.
_DEFAULTS = {
    "host": "controller",
    "sudo": False,
    "secrets": (),
    "webterm_sessions": {},
}


# ---------------------------------------------------------------------------
# THE project-account declaration (#960 claudy, #1184 policy)
# ---------------------------------------------------------------------------

# Each entry declares ONE project account. `webterm_sessions` maps each human
# whose webterm key gets a forced-command line in authorized_keys to the tmux
# session (`preferred`) and start dir chain that forced command targets.
SERVICE_ACCOUNTS = {
    "claudy": {
        "host": "controller",
        "sudo": False, "memory_max_pct": 80,   # #1316: peak 2.58 GB = 66 % of 3.8 GB (5.12.); the 40 % default throttles it
        "secrets": ["claudy-vault"],   # the credential vault it manages (vault.py)
        # #1207: the repo venv's playwright 1.62.0 (chromium 1234), in /opt
        "tools": ["playwright:1.62.0/chromium"],
        "repo": "zbynekdrlik/claudy", "github_app": True, "repo_secrets": [],   # #1316: App token, not the owner's gh
        "project_dir": "devel/claudy", "tmux_session": "claudy",   # #1316: ONE shared session, never per human
        "webterm_sessions": {
            human: {"preferred": "claudy", "start_dir_chain": ["devel/claudy"]}
            for human in ("zbynek", "marek")
        },
        # Playwright chromium headless shell deps for the claudy-controller
        # runner (#973).  Without these the E2E test job cannot launch
        # chromium and claudy#239 is blocked.
        "system_packages": [
            "libnss3", "libnspr4", "libatk1.0-0t64", "libatk-bridge2.0-0t64",
            "libatspi2.0-0t64", "libgbm1", "libasound2t64", "libxcomposite1",
            "libxdamage1", "libxext6", "libxfixes3", "libxrandr2",
            # Playwright E2E glyph metrics — without these, DejaVu Sans
            # replaces Liberation Sans and wider glyphs overflow tables
            # (#973 reopen).
            "fonts-liberation", "fontconfig",
        ],
    },
    # #1183: the first project account built on the #1184 policy. The owner
    # and Marek (the timo tab left with its lane, #1426) share ONE project tmux
    # session (owner ROZHODNUTÉ 2026-09-29: the account is per PROJECT and
    # people share the project's session — never a per-person account).
    "fohmixer": {
        "host": "dev1",
        "sudo": False,
        "secrets": ["fohmixer-engineer-pin", "cloudflare-fohmixer-analytics",   # #1206
                    "cloudflare-fohmixer-access-audit", "cloudflared-fohmixer-token",
                    "cloudflare-fohmixer-acme-dns", "fohmixer-happening-token"],   # the last one: smixer has the same (#1595)
        "repo": "zbynekdrlik/fohmixer",
        # #1190: a 1-hour token scoped to this repo, minted on the controller
        # by the newlevel-project-accounts App (cli_project_gh_token).
        "github_app": True,
        "repo_secrets": ["DENYLIST"],   # CI secrets it may sync (#1199)
        # #1201: its repo's pins (rust-toolchain.toml, CI ruff, the e2e lockfile)
        "tools": ["rust-toolchain:1.98.1",
                  "rust-target:wasm32-unknown-unknown", "pipx:ruff==0.16.2",
                  "playwright:1.58.2/chromium", "playwright:1.58.2/webkit"],
        "project_dir": "devel/fohmixer",
        "tmux_session": "fohmixer",
        "webterm_sessions": {
            human: {"preferred": "fohmixer", "start_dir_chain": ["devel/fohmixer"]}
            for human in ("zbynek", "marek")
        },
    },
    # #1186: the first project with LAN hardware (the stream rig). Its sudo is
    # exactly two root-owned dev1 installer scripts the live migration installs
    # (main's design, #1186 issuecomment-5894645187: a narrow rule, never an
    # admin account); webterm is the owner. (#1232: no network reach rule.)
    "mediabox": {   # camera-box in `newlevel` until 29.12.2026 (#1187, mediabox#1599)
        "host": "dev1",
        "sudo": False,   # dev1's own dantesync and log receiver are airuleset's (#1187)
        # the first six live in ~/.config/camera-box/ (its inventory of 23.12., #1187)
        "secrets": ["av-soak.env", "dantesync-fleet.env", "netcfg-drift.env", "interkom-public",
                    "obs-ws-pass", "rig-lease-token", "pp-mikrotik-ro", "rig-wifi-ssid", "rig-wifi-password",
                    "rig-wifi-ssid-new", "rig-wifi-password-new", "rustdesk-permanent-password", "fohmixer-happening-token"],   # the last one: #1616
        "github_app": True, "repo_secrets": [], "tools": [],
        "repo": "zbynekdrlik/mediabox", "former_repos": ["zbynekdrlik/camera-box"],
        "release_reads": ["zbynekdrlik/nstack"],   # #1546
        "starts_runs_in": ["zbynekdrlik/dcontroller"],   # #1608: its release test
        "project_dir": "devel/mediabox",
        "tmux_session": "mediabox",
        "webterm_sessions": {
            "zbynek": {"preferred": "mediabox",
                       "start_dir_chain": ["devel/mediabox"]},
        },
    },
    # #1220 (owner 8.10.: its own account, `z1`): Varos East accounting. Bank
    # data never in `newlevel`; outbound HTTPS only (Fio API, mail). The repo is
    # PRIVATE, CODE ONLY (documents gitignored); the App lacks administration.
    "varos": {
        "host": "dev1",   # from dev2 on 24.12. (#1187, owner)
        "sudo": False,
        "secrets": ["fio-token-varos", "gmail-app-password-varos"],  # Fio, Gmail IMAP
        "repo": "zbynekdrlik/varos",
        "github_app": True, "repo_secrets": [], "code_only": True,   # gates.codeonly
        "project_dir": "devel/varos/uctovnictvo",
        "tmux_session": "varos",
        # owner 2026-10-09: a tab on his dashboard AND on marek's (the varos
        # Claude ran in newlevel@dev2's marek group before the migration)
        "webterm_sessions": {
            human: {"preferred": "varos",
                    "start_dir_chain": ["devel/varos/uctovnictvo"]}
            for human in ("zbynek", "marek")
        },
    },
    # #1267 (owner 29.10.): the SNV LED wall Spout bridge, a Windows binary
    # cross-built on dev1 (mingw is system-wide; no rust-toolchain.toml).
    "wall-bridge": {
        "host": "dev1",
        "sudo": False,
        "repo": "zbynekdrlik/wall-bridge", "release_reads": ["zbynekdrlik/nstack"],   # public: no paid Actions minutes; #1565: ndi_watch.py
        "github_app": True, "repo_secrets": [], "secrets": ["cloudflare-wbridgesnv-acme"],   # #1654: its certificate
        "tools": ["rust-target:x86_64-pc-windows-gnu"],
        "project_dir": "devel/wall-bridge",
        "tmux_session": "wall-bridge",
        "webterm_sessions": {     # owner 30.10.: marek too
            human: {"preferred": "wall-bridge", "start_dir_chain": ["devel/wall-bridge"]}
            for human in ("zbynek", "marek")
        },
    },
    # #1270 (owner 30.10.): the Dante family. dstack is the one expert for
    # all Dante code; dasio its first consumer (created outside airuleset
    # by the iemmixer session); iemmixer migrates out of `newlevel`.
    "dstack": {
        "host": "dev1",
        "rtprio": 49, "devices": ["cpu_dma_latency"], "nic_noqueue": "dante-vlan", **policy.DSTACK_NMCLI_SUDO,   # #1281 + #1282 + dstack #155
        "repo": "zbynekdrlik/dstack",   # public: iemmixer's CI fetches it keyless
        "github_app": True, "secrets": ["rig-lease-token"], "repo_secrets": [], "target_cap_gb": 60,   # #1318: 43 G stays after a 40 G pass (32 G used in 24 h, dev1 15.11.)
        "tools": ["rust-toolchain:1.98.1", "pipx:netaudio", "cargo:cargo-mutants@27.1.0", "cargo:cargo-nextest@0.9.150", "rust-target:x86_64-pc-windows-gnu"],
        "system_packages": ["tshark", "gcc-mingw-w64-x86-64"],
        "project_dir": "devel/dstack",
        "tmux_session": "dstack",
        "handover": "docs/HANDOVER.md",
        "webterm_sessions": {
            human: {"preferred": "dstack", "start_dir_chain": ["devel/dstack"]}
            for human in ("zbynek", "marek")
        },
    },
    "dasio": {
        "host": "dev1", "devices": ["kvm"], **policy.WINCI_SUDO["dasio"],   # its own small Linux, in real time (#1664); #1662
        "repo": "zbynekdrlik/dasio", "extra_repos": ["zbynekdrlik/sgstack"],   # a private stack it works on (#1660)
        "github_app": True, "repo_secrets": [],
        "tools": ["rust-toolchain:1.98.1", "pipx:netaudio"],
        "project_dir": "devel/dasio",
        "tmux_session": "dasio",
        "handover": "docs/HANDOVER.md",
        "webterm_sessions": {
            human: {"preferred": "dasio", "start_dir_chain": ["devel/dasio"]}
            for human in ("zbynek", "marek")
        },
    },
    # #1273 (owner 31.10.): a web Dante controller, an application on dstack.
    "dcontroller": {
        "host": "dev1",
        "sudo": False,
        "repo": "zbynekdrlik/dcontroller",   # public: site facts stay out of git
        "github_app": True, "repo_secrets": [],
        "tools": ["rust-toolchain:1.98.1", "rust-target:wasm32-unknown-unknown", "cargo:trunk",
                  "playwright:1.64.1/chromium"], "secrets": ["cloudflared-dcontroller-token", "cloudflared-dcontroller-pp-token", "cloudflare-dcontroller-acme", "rig-obs-websocket.env", "rig-lease-token", "rig-cam-login", "pp-mikrotik-ro"],   # #1366, #1476, #1485 (pp-mikrotik-ro: a copy, camera-box keeps its own)
        "project_dir": "devel/dcontroller", "tmux_session": "dcontroller",
        "userns": True,   # #1337: E2E inside a private user+net namespace (dcontroller #95); dev1's sysctl stays 1
        "handover": "docs/HANDOVER.md", "system_packages": ["python3-websocket"],   # #1485: rig test drives OBS
        "webterm_sessions": {
            human: {"preferred": "dcontroller", "start_dir_chain": ["devel/dcontroller"]}
            for human in ("zbynek", "marek")
        },
    },
    # #1280 (owner 1.11.): the Dante clock, a part of dstack. Only dstack and airuleset reach it.
    "dsync": {
        "host": "dev1",
        "sudo": False,
        "repo": "zbynekdrlik/dsync",
        "github_app": True, "repo_secrets": [],
        "tools": ["rust-toolchain:1.98.1"],
        "project_dir": "devel/dsync",
        "tmux_session": "dsync",
        "handover": "docs/HANDOVER.md",
        "webterm_sessions": {
            human: {"preferred": "dsync", "start_dir_chain": ["devel/dsync"]}
            for human in ("zbynek", "marek")
        },
    },
    # #1280 (owner 1.11.): the intercom hub, VBAN codec and PWA, split from camera-box.
    "intercom": {
        "host": "dev1",
        "sudo": False,
        "repo": "zbynekdrlik/intercom",   # public: camera-box pins it keyless
        "github_app": True, "repo_secrets": [],
        "tools": ["rust-toolchain:1.98.1", "playwright:1.49.1/chromium"],
        "project_dir": "devel/intercom",
        "tmux_session": "intercom",
        "handover": "docs/HANDOVER.md",
        "webterm_sessions": {
            human: {"preferred": "intercom", "start_dir_chain": ["devel/intercom"]}
            for human in ("zbynek", "marek")
        },
    },
    # #1280 (owner 2.11.): the forked OBS and the Dante OBS source, split from camera-box.
    # songplayer, restreamer and others reach it only through camera-box.
    "obs": {
        "host": "dev1",
        "sudo": False,
        "repo": "zbynekdrlik/obs",   # public: OBS is GPL and was public in camera-box
        "github_app": True, "repo_secrets": [],
        "tools": ["rust-toolchain:1.98.1"],
        "project_dir": "devel/obs",
        "tmux_session": "obs",
        "handover": "docs/HANDOVER.md",
        "webterm_sessions": {
            human: {"preferred": "obs", "start_dir_chain": ["devel/obs"]}
            for human in ("zbynek", "marek")
        },
    },
    # #1280 (owner 2.11.): shading (bkshading), split from camera-box.
    "shading": {
        "host": "dev1",
        "sudo": False,
        "secrets": ["cloudflare-shading-acme"],   # #1439: DNS-01 for its own :443
        "repo":"zbynekdrlik/shading",   # public: camera-box pins it keyless
        "github_app": True, "repo_secrets": [], "release_reads": ["zbynekdrlik/nstack"],   # #1554: its previews
        "tools": ["rust-toolchain:1.98.1", "playwright:pinned/webkit"],   # #1369 (Safari review)
        "project_dir": "devel/shading",
        "tmux_session": "shading",
        "handover": "docs/HANDOVER.md",
        "webterm_sessions": {
            human: {"preferred": "shading", "start_dir_chain": ["devel/shading"]}
            for human in ("zbynek", "marek", "stepan")   # stepan: #1638
        },
    },
    # #1280 (owner 2.11.): shared Rust video libraries, the model of dstack.
    "vstack": {
        "host": "dev1",
        "sudo": False,
        "repo": "zbynekdrlik/vstack",   # public: obs and camera-box pin its tags keyless
        "github_app": True, "secrets": ["rig-lease-token"], "repo_secrets": [], "rtprio": 10,   # its NDI test sender; next: #131, the card
        "release_reads": ["zbynekdrlik/nstack"],   # #1546: installs the private libnstack.so
        "devices": ["renderD128"], "system_packages": ["vulkan-validationlayers"],
        # #1440: CI's toolchain + its coverage gate (cargo llvm-cov nextest) run locally
        "tools": ["rust-toolchain:1.99.1", "cargo:cargo-llvm-cov@0.9.3",
                  "cargo:cargo-nextest@0.9.150"], "project_dir": "devel/vstack",
        "tmux_session": "vstack",
        "handover": "docs/HANDOVER.md",
        "webterm_sessions": {
            human: {"preferred": "vstack", "start_dir_chain": ["devel/vstack"]}
            for human in ("zbynek", "marek")
        },
    },
    # #1295 (owner 10.11.): the SNV church finances web app (Fio bank, Discord
    # bot, its own tunnel and deploy runner) leaves `newlevel`. Owner tab only.
    "nlch-finances": {   # renamed from finances the same day (owner)
        "host": "dev1",
        "sudo": False,
        "repo": "zbynekdrlik/nlch-finances",   # private
        "github_app": True, "repo_secrets": [],
        "tools": ["pipx:uv==0.9.18", "playwright:1.63.0/chromium"],   # deploy.sh + postdeploy suite
        "secrets": ["cloudflared-finances-token", "gmail_app_password_varos"],   # + finances.env; Gmail = varos's (owner 10.11.)
        "project_dir": "devel/nlch-finances",
        "tmux_session": "nlch-finances",
        "webterm_sessions": {h: {"preferred": "nlch-finances", "start_dir_chain": ["devel/nlch-finances"]} for h in ("zbynek", "marek")},
    },
    # #1296 (owner 10.11.): Marek's TUKE studies leave `newlevel`: the coursework
    # (dev1 ~/devel/skola) and the class assistant (dev2 tuke/meetings, NVENC on
    # dev1's RTX 2070 SUPER after the owner-timed reboot). Pulse for its sinks.
    "tuke": {
        "host": "dev1",
        "sudo": False,
        "repo": "zbynekdrlik/tuke",   # private, code only
        "github_app": True, "repo_secrets": [],
        "system_packages": ["pulseaudio", "pulseaudio-utils"], "devices": ["kvm"],   # the OS lab VM (owner 10.11.)
        "secrets": ["tuke-calendar-ics", "tuke-gcal-sa.json", "tuke-email", "tuke-password",
                    "tuke-moodle-user", "tuke-moodle-password"],   # + ~/.soniox.env, ~/.ssh/id_ed25519_tuke
        "project_dir": "devel/tuke",
        "tmux_session": "tuke",
        "webterm_sessions": {h: {"preferred": "tuke", "start_dir_chain": ["devel/tuke"]} for h in ("zbynek", "marek")},
    },
    # #1310 (owner 12.11.): a Claude manager for the MikroTik router at slovnormal's
    # PZ site, one account per manager. No device or sudo grant until it asks.
    "mikrotik-pz": {
        "host": "dev1",
        "sudo": False,
        "repo": "zbynekdrlik/mikrotik-pz",   # private
        "github_app": True, "repo_secrets": [],
        "secrets": [],
        "project_dir": "devel/mikrotik-pz",
        "tmux_session": "mikrotik-pz",
        "webterm_sessions": {h: {"preferred": "mikrotik-pz", "start_dir_chain": ["devel/mikrotik-pz"]} for h in ("zbynek", "marek")},
    },
    # #1401: the SNV/PZ MikroTik network work leaves newlevel; one root tool, no raw nmcli/tcpdump.
    "mikrotik-nlm": {
        "host": "dev1", **policy.MIKROTIK_NLM_NET_SUDO,
        "repo": "zbynekdrlik/mikrotik-nlm", "extra_repos": ["zbynekdrlik/network"], "github_app": True, "repo_secrets": [],   # its tickets, private since 27.12. (#1582)
        "secrets": ["pp-mikrotik-ro"],   # shared with camera-box: a copy
        "project_dir": "devel/mikrotik", "tmux_session": "mikrotik-nlm",
        "webterm_sessions": {h: {"preferred": "mikrotik-nlm", "start_dir_chain": ["devel/mikrotik"]} for h in ("zbynek", "marek")},
    },
    # #1320 (owner 13.11.): devbridge (Worldline TIM SDK bridge) leaves `newlevel`
    # for its own account, so it can get a peer bridge to david3 on subdev.
    "devbridge": {
        "host": "dev1",
        **policy.DEVBRIDGE_VIRSH_SUDO,   # #1325: the on-demand Windows CI VM
        "repo": "zbynekdrlik/devbridge", "extra_repos": ["zbynekdrlik/devbridge-releases"],  # devbridge#123
        "github_app": True, "repo_secrets": [],
        "secrets": ["cloudflare-devbridge-acme"], "tools": ["cargo:cargo-audit@0.23.0", "cargo:cargo-deny@0.20.2", "playwright:1.59.1/chromium", "cargo:wasm-bindgen-cli@0.2.117", "binaryen:version_131"],  # +#1328 trunk
        "project_dir": "devel/devbridge",
        "tmux_session": "devbridge",
        "webterm_sessions": {h: {"preferred": "devbridge", "start_dir_chain": ["devel/devbridge"]} for h in ("zbynek", "marek")},
    },
    # #1339 (owner 16.11.): the fleet backup manager (restic + Hetzner Storage Box) leaves
    # `newlevel`, so only its own account reads the Storage Box keys and host credentials.
    "fleet-backup": {
        "host": "dev1", **policy.WINCI_SUDO["fleet-backup"],
        "repo": "zbynekdrlik/fleet-backup",   # private
        "github_app": True, "repo_secrets": [],
        "tools": ["pipx:uv==0.9.18"], "secrets": ["hetzner-api-token", "hetzner-storagebox-main-password"],
        "project_dir": "devel/fleet-backup", "tmux_session": "fleet-backup",
        "webterm_sessions": {h: {"preferred": "fleet-backup", "start_dir_chain": ["devel/fleet-backup"]} for h in ("zbynek", "marek")},
    },
    # #1363 (owner 18.11.): the Companion module updater (bkshading-simple deploys to
    # the SNV and PP Companions) leaves `newlevel`; only it holds the rigs' root pass.
    "companion-updater": {
        "host": "dev1", "sudo": False,
        "repo": "zbynekdrlik/companion-updater",   # public
        "github_app": True, "repo_secrets": [],
        "secrets": ["companion-pass", "rig-lease-token"],   # COMPANION_PASS for module/deploy.sh; the rig's booking key (#1570)
        "project_dir": "devel/companion-updater", "tmux_session": "companion-updater",
        "webterm_sessions": {h: {"preferred": "companion-updater", "start_dir_chain": ["devel/companion-updater"]} for h in ("zbynek", "marek")},
    },
    # #1373 (owner 19.11.): restreamer leaves `newlevel` so its camera-box peer link goes live. No nextest/
    # wasm-bindgen pin: CI's differ from dstack's/devbridge's on the shared cargo bin. Playwright = its untracked lock.
    "restreamer": {
        "host": "dev1", "sudo": False, "repo": "zbynekdrlik/restreamer",   # public
        "github_app": True, "repo_secrets": ["HETZNER_API_TOKEN", "S3_ACCESS_KEY_ID", "S3_SECRET_ACCESS_KEY"],   # #1618; the rest is set
        "starts_runs_in": ["zbynekdrlik/dcontroller"],   # #1608: the rig's release test
        "tools": ["rust-target:wasm32-unknown-unknown", "cargo:trunk", "cargo:cargo-mutants@27.1.0",
                  "cargo:cargo-audit", "binaryen:version_131", "playwright:1.58.2/chromium"],
        "secrets": ["stream-lan.env", "manager-server.env",   # in ~/.restreamer-secrets/
                    "cloudflare-restreamer-acme"],   # #1444, the vault dir: DNS-01 for its :443
        "project_dir": "devel/restreamer", "tmux_session": "restreamer",
        "webterm_sessions": {h: {"preferred": "restreamer", "start_dir_chain": ["devel/restreamer"]} for h in ("zbynek", "marek")},
    },
    # #1430 (owner 4.12.): akcie (WORSHIP events web :8790 + Discord bot) leaves `newlevel`. CI runs on
    # dev2's own runner; the pins are its CI ruff and pip playwright 1.62.0 (bazos's build).
    "akcie": {
        "host": "dev1", "sudo": False, "repo": "zbynekdrlik/akcie",   # private
        "github_app": True, "repo_secrets": [], "tools": ["pipx:ruff==0.16.2", "playwright:1.62.0/chromium"],
        "secrets": ["discord-worship-bot", "cloudflared-akcie-token"],   # worship-bot, cloudflared-akcie
        "project_dir": "devel/akcie", "tmux_session": "akcie",
        "webterm_sessions": {h: {"preferred": "akcie", "start_dir_chain": ["devel/akcie"]} for h in ("zbynek", "marek")},
    },
    # #1431: the remoteos-mcp MCP gateway leaves `newlevel`. CI on GitHub runners; its gateway state
    # (registry, machines, enroll, masters) is copied as data at cutover, never declared secrets.
    "remoteos-mcp": {
        "host": "dev1", "sudo": False, "repo": "zbynekdrlik/remoteos-mcp",   # public
        "github_app": True, "repo_secrets": [], "tools": [], "secrets": [],
        "project_dir": "devel/remoteos-mcp", "tmux_session": "remoteos-mcp",
        "webterm_sessions": {h: {"preferred": "remoteos-mcp", "start_dir_chain": ["devel/remoteos-mcp"]} for h in ("zbynek", "marek")},
    },
    # New private repos, baseline tools, owner tab only: #1458 blinderkitten, #1482 tally (camera tally
    # lights; arduino-cli only in GitHub CI). #1411 rig was retired 21.12.2026 (the rig went to dcontroller).
    **{a: {"host": "dev1", "sudo": False, **policy.WINCI_SUDO.get(a, {}), "repo": "zbynekdrlik/" + a,
           "github_app": True, "repo_secrets": [], "secrets": {"smixer": ["fohmixer-happening-token", "rig-lease-token", "cloudflare-smixersnv-acme"], "master-mixer": ["rig-lease-token"], "streamer": ["rig-lease-token", "streamer_cf_service_token.json"], "autofocus": ["fohmixer-happening-token"],
                       "content-creator": ["presenter-transcripts-key"]}.get(a, []),   # #1595, #1614, #1615, #1624, #1643 (its tests behind the login, until 31.12.2027)
           "tools": ["playwright:1.66.1/chromium", "playwright:1.66.1/webkit"] if a in ("vswitcher", "smixer", "wstack", "streamer", "master-mixer") else [],   # #1532
           "release_reads": ["zbynekdrlik/nstack"] if a in ("vswitcher", "streamer") else [],   # #1555, #1622
           "project_dir": "devel/" + a, "tmux_session": a,
           "webterm_sessions": {"zbynek": {"preferred": a, "start_dir_chain": ["devel/" + a]}}}
       for a in ("blinderkitten", "tally", "autofocus", "dfb", "vswitcher", "nlvpn", "resolume", "nstack", "smixer", "astack", "wstack", "content-creator", "streamer", "master-mixer")},   # #1652 (owner 1.1.2027), #1622 (owner 28.12.), #1600 (owner 27.12.), #1568 (owner 25.12.), #1542, #1548 (owner 24.12.), #1495, #1496 (owner 18.12.), #1508 (owner 22.12.), #1187 (nlvpn: keys in its `state/`)
    # #1488 (owner 16.12.): eft5000, fiscal terminal (GitLab code) out of `newlevel`; issues-only App token.
    "eft5000": {"host": "dev1", "sudo": False, "repo_less": True, "github_app": True, "secrets": ["gitlab_token", "clickup_api_token", "gitlab_api_token", "gitlab_com_token", "gh_gist_token"],
                "project_dir": "devel/varos/eft5000", "tmux_session": "eft5000",
                "webterm_sessions": {"zbynek": {"preferred": "eft5000", "start_dir_chain": ["devel/varos/eft5000"]}}},
    # #1390 (owner 21.11.): wall-songs replaces Resolume on the SNV songs PC (LED-wall visuals for
    # the live band during songs). A new repo that pins nothing yet: the baseline toolchain only.
    "wall-songs": {
        "host": "dev1", "sudo": False, "repo": "zbynekdrlik/wall-songs",   # public
        "github_app": True, "repo_secrets": [], "release_reads": ["zbynekdrlik/nstack"], "tools": [],
        "secrets": ["cloudflare-wsongssnv-acme", "wsongssnv_cf_service_token.json"],   # #1539: its certificate, its check behind the login (until 24.12.2027)
        "project_dir": "devel/wall-songs", "tmux_session": "wall-songs",
        "webterm_sessions": {h: {"preferred": "wall-songs", "start_dir_chain": ["devel/wall-songs"]} for h in ("zbynek", "marek", "alex")},   # alex: #1583
    },
    # #1394 (owner 23.11.): the owner's private Bazos/Bazar sales scripts move from newlevel@dev2
    # to dev1, with the privacy plugin off for this account only. No repo: the ads stay off GitHub;
    # its App tokens are issues-only (airuleset + peers, #1199).
    "bazos": {
        "host": "dev1", "secrets": [], "builtin_plugins_off": ["cc-plugin-privacy"], **policy.BAZOS_USB_SUDO,
        "repo_less": True, "github_app": True,
        "tools": ["playwright:1.62.0/chromium"],   # the scripts' pip playwright 1.62.0 (chromium 1234)
        "project_dir": "devel/bazos", "tmux_session": "bazos",
        "webterm_sessions": {h: {"preferred": "bazos", "start_dir_chain": ["devel/bazos"]} for h in ("zbynek", "marek")},
    },
    # #1348 (owner 17.11.): pz-server leaves `newlevel`. On subdev (owner 21.12., #1501).
    # pz_forecast stays in newlevel@dev1 (owner 4.12., not separated).
    "pz-server": {
        "host": "subdev", "sudo": False, "secrets": [],
        "repo": "zbynekdrlik/pz-server", "repo_secrets": [], "github_app": True,   # private (#1513)
        "toolchain": False,   # #1432: skip root step 12 (shared rust/Playwright/ruff)
        "project_dir": "devel/pz-server", "tmux_session": "pz-server",
        # owner 4.12. (answer "1"): remoteos-mcp sync-configs (newlevel@dev1) reads/writes the MCP config only
        "remote_writers": [{"key": policy.REMOTEOS_GATEWAY_DEV1_KEY, "path": "~/.claude/mcp-configs/pz-server.mcp.json"}],
        "webterm_sessions": {h: {"preferred": "pz-server", "start_dir_chain": ["devel/pz-server"]} for h in ("zbynek", "marek")},
    },
    # #1432 (owner 4.12.): Slovnormal store manager / CEO. Claude works in Odoo through the
    # Slovnormal Odoo MCP under the person's own Odoo user. No repo, sudo or secrets; the App
    # tokens are issues-only. Tabs (patrik lane, david lane, owner) ride the pending->live flip.
    "sn-patrik": {"host": "subdev", "role": "roles/sn-patrik.md", "sudo": False, "secrets": [], "repo_less": True, "github_app": True, "toolchain": False,
                  "project_dir": "devel/sn-patrik", "tmux_session": "sn-patrik",
                  "webterm_sessions": {h: {"preferred": "sn-patrik", "start_dir_chain": ["devel/sn-patrik"]} for h in ("zbynek", "david", "patrik")}},
    "sn-david": {"host": "subdev", "role": "roles/sn-david.md", "sudo": False, "secrets": [], "repo_less": True, "github_app": True, "toolchain": False,
                 "project_dir": "devel/sn-david", "tmux_session": "sn-david",
                 "webterm_sessions": {h: {"preferred": "sn-david", "start_dir_chain": ["devel/sn-david"]} for h in ("zbynek", "david")}},
    "iemmixer": {
        "host": "dev1",
        "sudo": False,
        "secrets": ["cloudflare-iemmixer"], "statuses_write": True,   # #1272, owner 31.10.
        "repo": "zbynekdrlik/iemmixer",
        "extra_repos": ["zbynekdrlik/iemmixer-ops"],   # private site data, its own repo
        "github_app": True, "repo_secrets": ["DENYLIST"],
        "tools": ["rust-toolchain:1.98.1",
                  "rust-target:wasm32-unknown-unknown", "playwright:1.58.2/chromium",
                  "pipx:netaudio"],
        "project_dir": "devel/iemmixer",
        "tmux_session": "iemmixer",
        "webterm_sessions": {
            human: {"preferred": "iemmixer", "start_dir_chain": ["devel/iemmixer"]}
            for human in ("zbynek", "marek")
        },
    },
    # #1267 (migrate-on-touch): SongPlayer, out of `newlevel`. Pins from its CI
    # (stable + wasm32) and e2e lockfile; no ruff pin: CI's 0.5.7 would clash
    # with fohmixer's on the box's one shared venv (open question on #1267).
    "songplayer": {
        "host": "dev1",
        "sudo": False,
        "secrets": ["songplayer_peer_api_key", "songplayer_pp_cf_service_token.json", "soniox-api-key", "cloudflare-spsnv-acme", "cloudflare-sppp-acme"],   # #1392, #1489 (ACME per box)
        "repo": "zbynekdrlik/songplayer",
        "github_app": True, "repo_secrets": [], "release_reads": ["zbynekdrlik/nstack"],   # GEMINI_API_KEY is set already
        "tools": ["rust-target:wasm32-unknown-unknown", "playwright:1.59.1/chromium"],
        "project_dir": "devel/songplayer",
        "tmux_session": "songplayer",
        "webterm_sessions": {     # owner 30.10.: marek too
            human: {"preferred": "songplayer", "start_dir_chain": ["devel/songplayer"]}
            for human in ("zbynek", "marek")
        },
    },
}
policy.add_remoteos_gateway_writers(SERVICE_ACCOUNTS)   # #1431: remoteos-mcp@dev1's forced writer per consumer
policy.add_derived_webterm_sessions(SERVICE_ACCOUNTS)   # #1457: marek gets every owner tab


def _fleet_account_conflict(account, host):
    """Why ``account`` may not be declared as a NEW project account, or None:
    a stream / webterm-only / reduced-authority account, or a REMOTE_HOSTS
    account on another box, already belongs to someone — rendering a bootstrap
    for it would replace that account's authorized_keys."""
    import cli_fleet
    if account in cli_fleet.AUTHORITY_BY_USER or account in cli_fleet.WEBTERM_ONLY_USERS:
        return "%r is an existing stream/webterm account" % account
    for h in cli_fleet.REMOTE_HOSTS:
        if h.get("user") == account and h["name"].split("@")[-1] != host:
            return "%r is an existing fleet account on %r" % (
                account, h["name"].split("@")[-1])
    return None


def account_spec(account):
    """The declaration of ``account`` with every default filled in. Raises
    ValueError for an unknown account."""
    if account not in SERVICE_ACCOUNTS:
        raise ValueError("unknown project account: %r" % account)
    spec = copy.deepcopy(_DEFAULTS)
    spec.update(copy.deepcopy(SERVICE_ACCOUNTS[account]))
    return spec


def fleet_boxes():
    """{box: address} for every box the fleet knows — the namespace a
    declaration's ``host`` must live in. Derived from the ONE
    fleet source (``cli_fleet.REMOTE_HOSTS``): a ``<user>@<box>`` entry names
    ``<box>``, a bare entry name IS the box (dev1, dev2, gatekeeper, ...)."""
    import cli_fleet
    boxes = {}
    for h in cli_fleet.REMOTE_HOSTS:
        box = h["name"].split("@")[-1]
        boxes.setdefault(box, h["host"])
    return boxes


def account_remote(account):
    """The ``cli_fleet.REMOTE_HOSTS`` entry that is the declared ``account`` on
    its declared host, or None (also for an undeclared account)."""
    import cli_fleet
    if account not in SERVICE_ACCOUNTS:
        return None
    host = account_spec(account)["host"]
    return next((h for h in cli_fleet.REMOTE_HOSTS if h.get("user") == account
                 and h["name"].split("@")[-1] == host), None)


def is_pending(account):
    """True when ``account``'s own entry is ``pending`` (no root bootstrap yet)
    or ``paused`` (#851): no unattended job may contact or name it (the minter
    timer, the CI secret sync, the peer root leg; #1267). Undeclared accounts
    (``newlevel``) and declared ones without an entry are never pending."""
    remote = account_remote(account)
    return bool(remote and (remote.get("pending") or remote.get("paused")))


def _webterm_humans():
    from cli_webterm_profiles import LANE_HOST
    return frozenset(LANE_HOST)


def _validate_webterm(sessions):
    errs = []
    if not isinstance(sessions, dict):
        return ["webterm_sessions must be a dict"]
    humans = _webterm_humans()
    for human, sess in sessions.items():
        if human not in humans:
            errs.append("webterm human %r is not a webterm lane (known: %s)"
                        % (human, ", ".join(sorted(humans))))
            continue
        if not isinstance(sess, dict) or not _SESSION_RE.fullmatch(
                str(sess.get("preferred") or "")):
            errs.append("webterm_sessions[%r] needs a plain `preferred` "
                        "session name" % human)
            continue
        for rel in sess.get("start_dir_chain") or []:
            if not isinstance(rel, str) or not _REL_DIR_RE.fullmatch(rel):
                errs.append("webterm_sessions[%r] start dir %r is not a "
                            "HOME-relative path" % (human, rel))
    return errs


def validate_account(account, raw):
    """Every problem with one declaration, as a list of strings ([] = valid).
    Fail-closed on every axis: an unknown host, sudo without a reason or
    without scoped commands, a malformed
    secret name, an unknown webterm human or an unknown key is an ERROR —
    nothing the declaration does not state explicitly is ever rendered."""
    errs = []
    if not _ACCOUNT_RE.fullmatch(account or "") or account in _NEVER_PROJECT_ACCOUNTS:
        errs.append("%r is not a valid project account name (shared/control "
                    "accounts are never a project account)" % (account,))
    if not isinstance(raw, dict):
        return errs + ["declaration must be a dict"]
    handover = raw.get("handover")
    if handover is not None and not (isinstance(handover, str) and handover.endswith(".md")
                                     and not handover.startswith("/")
                                     and ".." not in handover.split("/")):
        errs.append("handover must be a relative .md path in the repo")
    for key in sorted(set(raw) - _ALLOWED_KEYS):
        errs.append("unknown declaration key %r" % key)
    spec = copy.deepcopy(_DEFAULTS)
    spec.update(raw)
    conflict = _fleet_account_conflict(account, spec["host"])
    if conflict:
        errs.append(conflict)
    boxes = fleet_boxes()
    if spec["host"] not in boxes:
        errs.append("host %r is not a fleet box (known: %s)"
                    % (spec["host"], ", ".join(sorted(boxes))))
    errs += policy.validate_sudo(spec, account, declared=SERVICE_ACCOUNTS) + policy.validate_rtprio(spec) + policy.validate_memory(spec) + policy.validate_host_grants(spec) + policy.validate_build_budget(spec) + policy.validate_userns(spec) + policy.validate_builtin_plugins_off(spec) + policy.validate_repo_less(spec) + policy.validate_toolchain(spec) + policy.validate_remote_writers(spec) + policy.validate_role(spec)
    secrets = spec["secrets"]
    if not isinstance(secrets, (list, tuple)):
        errs.append("secrets must be a list")
    else:
        errs += ["secrets entry %r is not a plain credential name" % (s,)
                 for s in secrets
                 if not isinstance(s, str) or not _TOKEN_RE.fullmatch(s)]
    errs += _validate_webterm(spec["webterm_sessions"])
    if "repo" in spec and not _REPO_RE.fullmatch(str(spec["repo"])):
        errs.append("repo %r is not owner/name" % (spec["repo"],))
    if "project_dir" in spec and not _REL_DIR_RE.fullmatch(str(spec["project_dir"])):
        errs.append("project_dir %r is not a HOME-relative path"
                    % (spec["project_dir"],))
    if "repo" in spec and "project_dir" not in spec:
        errs.append("repo declared without project_dir")
    errs += policy.validate_github_app(spec, account, SERVICE_ACCOUNTS)
    errs += toolchain.validate_tools(spec, account, SERVICE_ACCOUNTS)   # #1201
    if "tmux_session" in spec and not _SESSION_RE.fullmatch(str(spec["tmux_session"])):
        errs.append("tmux_session %r is not a plain name" % (spec["tmux_session"],))
    elif "tmux_session" in spec and isinstance(spec["webterm_sessions"], dict):
        # a declared project session is THE session every tab attaches
        for human, sess in spec["webterm_sessions"].items():
            if isinstance(sess, dict) and sess.get("preferred") != spec["tmux_session"]:
                errs.append("webterm_sessions[%r] preferred %r is not the declared "
                            "tmux_session %r" % (human, sess.get("preferred"),
                                                 spec["tmux_session"]))
    return errs


def validate_all():
    """{account: [errors]} for every INVALID declaration ({} = all clean)."""
    out = {}
    for account, raw in SERVICE_ACCOUNTS.items():
        errs = validate_account(account, raw)
        if errs:
            out[account] = errs
    return out


def _checked_spec(account):
    """The filled-in declaration, or ValueError naming every problem."""
    spec = account_spec(account)
    errs = validate_account(account, SERVICE_ACCOUNTS[account])
    if errs:
        raise ValueError("invalid declaration for %r: %s"
                         % (account, "; ".join(errs)))
    return spec


def _forced_command_key_line(preferred, pubkey, start_dir_chain=None, account=None):
    """Build a ``restrict,pty,command="..."`` authorized_keys line that
    attaches the named tmux session.  Delegates to the SINGLE source
    ``_controller_lane_key_line`` in ``cli_webterm_only.py`` — Y1 Fable
    review: two copies of authorized_keys escaping = drift hazard.

    #960+#961: ``start_dir_chain`` threads to the forced command so the
    tab opens in the project dir (``devel/claudy``); #1202: ``account`` keys windows."""
    from cli_webterm_only import _controller_lane_key_line
    return _controller_lane_key_line(preferred, pubkey,
                                     start_dir_chain=start_dir_chain, account=account)


def desired_keys_for_service_account(account):
    """Return the list of authorized_keys lines for a project account.
    Raises ValueError for an unknown/invalid account, or when a declared
    webterm human has no controller lane key yet (#1184: a declared tab is
    never dropped silently — mint the key first)."""
    spec = _checked_spec(account)

    from cli_webterm_only import FLEET_PUSH_PUBKEYS, WEBTERM_CONTROLLER_LANE_PUBKEYS
    from cli_owner_keys import OWNER_PUBKEYS

    keys = list(FLEET_PUSH_PUBKEYS)
    keys.extend([*OWNER_PUBKEYS, *remote_writer.key_lines(account, spec)])   # #1348 forced writers

    # Per-human webterm forced-command keys
    for human in sorted(spec["webterm_sessions"]):
        sess = spec["webterm_sessions"][human]
        pubkey = WEBTERM_CONTROLLER_LANE_PUBKEYS.get(human)
        if not pubkey:
            raise ValueError(
                "declared webterm human %r of account %r has no controller "
                "lane pubkey — mint ~/.secrets/webterm_%s_ed25519 on the "
                "controller and add it to WEBTERM_CONTROLLER_LANE_PUBKEYS "
                "before rendering" % (human, account, human))
        keys.append(_forced_command_key_line(
            sess["preferred"], pubkey, start_dir_chain=sess.get("start_dir_chain"), account=account))

    return keys


def render_authorized_keys(account):
    """Render the full authorized_keys content for a project account."""
    header = (
        "# airuleset:managed — project account %s (#960/#1184); "
        "re-run bootstrap to refresh\n" % account
    )
    lines = desired_keys_for_service_account(account)
    return header + "".join(line.rstrip("\n") + "\n" for line in lines)


def _render_project_step(spec):
    """#1184 steps 10-11: clone the project repo (idempotent — an existing
    checkout is left alone) and create the project tmux session, both AS the
    account. Returns '' for a declaration with neither."""
    out = ""
    if spec.get("repo"):
        url = "https://github.com/%s.git" % spec["repo"]
        dest = "$HOME/" + spec["project_dir"]
        # #1220: a private repo cannot be cloned before the controller delivered
        # the App token, so a failed clone DEFERS (dir created, loud) instead
        # of aborting the whole render; the re-run after the mint clones.
        clone = ("if [ -d %s/.git ]; then echo \"  checkout exists — skipping "
                 "clone\"; elif GIT_TERMINAL_PROMPT=0 git clone %s %s; then :; "
                 "else mkdir -p %s; echo \"  clone deferred: %s needs the "
                 "account's App token; re-run this render after: airuleset.py "
                 "project-gh-token mint $(id -un)\"; fi"
                 % (dest, shlex.quote(url), dest, dest, spec["repo"]))
        out += ("\n# 9. Project checkout (idempotent, as the account) — #1184\n"
                "runuser -l \"$ACCOUNT\" -c %s\n" % shlex.quote(clone))
    elif spec.get("project_dir"):   # #1348: tmux -c on a missing dir falls back to ~
        mk = 'mkdir -p "$HOME/%s"' % spec["project_dir"]
        out += ("\n# 9. Project dir (repo-less, as the account) — #1348\n"
                "runuser -l \"$ACCOUNT\" -c %s\n" % shlex.quote(mk))
    if spec.get("tmux_session"):
        sess = spec["tmux_session"]
        start = "$HOME/" + spec["project_dir"] if spec.get("project_dir") else "$HOME"
        tmux = ("tmux has-session -t =%s 2>/dev/null || tmux new-session -d -s %s -c "
                "%s %s" % (sess, sess, start, toolchain.TMUX_LOGIN_SHELL))  # #1201
        out += ("\n# 10. Project tmux session (idempotent, as the account) — #1184\n"
                # #1558: in the account's own slice, else all of it counts for the caller's memory limit
                "systemd-run --quiet --collect --scope --slice=\"user-$(id -u \"$ACCOUNT\").slice\" "
                "--property=OOMPolicy=continue runuser -l \"$ACCOUNT\" -c %s\n" % shlex.quote(tmux))
    return out


# Steps 4-7 (rendered AFTER the 3a-3d boundary): ssh dir, authorized_keys (an
# atomic write), and the .claude / devel dirs.
_KEYS_TEMPLATE = """\
        # 4. SSH directory
        install -d -m 0700 -o "$ACCOUNT" -g "$ACCOUNT" "/home/$ACCOUNT/.ssh"

        # 5. authorized_keys (atomic write)
        AK_TEMP=$(mktemp "/home/$ACCOUNT/.ssh/authorized_keys.XXXXXX")
        cat > "$AK_TEMP" << 'AUTHORIZED_KEYS_EOF'
        {ak_content}AUTHORIZED_KEYS_EOF
        chmod 0600 "$AK_TEMP"
        chown "$ACCOUNT":"$ACCOUNT" "$AK_TEMP"
        mv "$AK_TEMP" "/home/$ACCOUNT/.ssh/authorized_keys"
        echo "  authorized_keys: $(wc -l < /home/$ACCOUNT/.ssh/authorized_keys) lines"

        # 6. Create .claude directory for airuleset markers
        install -d -m 0755 -o "$ACCOUNT" -g "$ACCOUNT" "/home/$ACCOUNT/.claude"

        # 7. Create devel directory for the repo clone
        install -d -m 0755 -o "$ACCOUNT" -g "$ACCOUNT" "/home/$ACCOUNT/devel"
"""


def render_root_bootstrap(account):
    """Render an idempotent bash script for root that creates the project
    account on its DECLARED host.  Returns the script as a string."""
    spec = _checked_spec(account)
    host = spec["host"]
    address = fleet_boxes()[host]

    ak_content = render_authorized_keys(account)
    packages = spec.get("system_packages", [])

    # Shell-escape the authorized_keys content for a heredoc
    # Using a quoted heredoc delimiter so no shell expansion happens
    script = textwrap.dedent("""\
        #!/usr/bin/env bash
        set -euo pipefail

        # airuleset root bootstrap for project account '{account}' (#960/#1184)
        # Generated by: python3 airuleset.py account-bootstrap --render {account}
        # Run as root on {host}. Idempotent.
        # Declared: sudo={sudo} rtprio={rtprio} devices={devices} noqueue={noqueue} secrets={secrets}

        ACCOUNT='{account}'

        echo "=== airuleset root bootstrap: $ACCOUNT on {host} ==="

        # 1. Create user (idempotent)
        CREATED=0
        if id "$ACCOUNT" &>/dev/null; then
            echo "  user $ACCOUNT already exists — skipping useradd"
        else
            if getent group "$ACCOUNT" >/dev/null; then
                useradd -m -s /bin/bash -g "$ACCOUNT" "$ACCOUNT"
            else
                useradd -m -s /bin/bash -U "$ACCOUNT"
            fi
            CREATED=1
            echo "  created user $ACCOUNT"
        fi

        {marker}

        # 2. Home permissions
        chmod 0750 "/home/$ACCOUNT"
        echo "  home permissions: $(stat -c '%a' /home/$ACCOUNT)"

        # 3. Enable loginctl linger (reboot-durable user services)
        loginctl enable-linger "$ACCOUNT"
        echo "  linger: $(loginctl show-user "$ACCOUNT" -p Linger --value 2>/dev/null || echo 'enabled')"

    """).format(account=account, host=host,
                marker=hardening.render_account_marker_step().strip("\n"),
                sudo=policy.sudo_label(spec["sudo"]), rtprio=spec.get("rtprio", "none"), devices=",".join(spec.get("devices", [])) or "none", noqueue=spec.get("nic_noqueue", "none"),
                secrets=",".join(spec["secrets"]) or "none")

    # 3a-3d: the privilege boundary (#1184, cli_account_hardening) lands
    # BEFORE step 5 installs any key, so a failed step never leaves a
    # loginable, unbounded account.
    script += hardening.render_sudo_step(account, spec)
    script += hardening.render_reach_teardown_step(account)
    script += hardening.render_lockout_step()
    script += hardening.render_isolation_check_step() + hardening.render_retired_grants_step(a for a in SERVICE_ACCOUNTS if account_spec(a)["host"] == host) + hardening.render_rtprio_step(account, spec) + hardening.render_memory_step(account, spec) + hardening.render_measure_step() + hardening.render_userns_step(account, spec) + hardening.render_host_grants_step(account, spec)
    script += remote_writer.render_step(account, spec, remote_writer.keep_accounts(host, (a for a in SERVICE_ACCOUNTS if account_spec(a)["host"] == host and account_spec(a).get("remote_writers"))))   # 3d-rw: #1348, #1431 newlevel
    # 4-7: keys + dirs (4 space-indented template → dedent)
    script += "\n" + textwrap.dedent(_KEYS_TEMPLATE).format(ak_content=ak_content)
    # 8. System packages — only when the account declares them (#973)
    script += _render_system_packages_step(packages)
    script += toolchain.render_account_env_step(spec)   # 8b: #1201
    # 11 + 11c BEFORE 9-10 (#1220): credential helper + code-only hooks first
    import cli_account_codeonly
    import cli_project_gh_token
    script += cli_project_gh_token.render_bootstrap_step(spec) + cli_account_codeonly.render_step(spec)
    # 9-10: the project checkout + its tmux session (#1184)
    script += _render_project_step(spec)
    script += toolchain.render_system_step(spec)   # 12 (LAST): #1201

    # Read-back section
    readback = textwrap.dedent("""\

        echo ""
        echo "=== Read-back ==="
        echo "  user: $(id $ACCOUNT)"
        echo "  home: $(ls -ld /home/$ACCOUNT)"
        echo "  linger: $(loginctl show-user $ACCOUNT -p Linger --value 2>/dev/null || echo 'check manually')"
        echo "  ssh dir: $(ls -ld /home/$ACCOUNT/.ssh)"
        echo "  authorized_keys: $(wc -l < /home/$ACCOUNT/.ssh/authorized_keys) lines"
        echo "  key fingerprints:"
        ssh-keygen -lf "/home/$ACCOUNT/.ssh/authorized_keys" 2>/dev/null || echo "    (ssh-keygen failed)"
    """)
    readback += _render_system_packages_readback(packages)
    readback += textwrap.dedent("""\
        echo ""
        echo "=== Next steps (as $ACCOUNT) ==="
        echo "  1. git clone https://github.com/zbynekdrlik/airuleset.git ~/devel/airuleset"
        echo "  2. python3 ~/devel/airuleset/airuleset.py install"
        echo "  3. Verify: ssh -i ~/.secrets/airuleset_push_ed25519 $ACCOUNT@{address} true"
    """).format(address=address) + cli_project_gh_token.render_next_steps(spec)
    script += readback + toolchain.render_next_steps(spec)   # #1201: verify is LAST
    return script


def cmd_account_bootstrap(args):
    """CLI entry point: ``airuleset.py account-bootstrap --render <account>``."""
    # Support both argparse Namespace (from main() argparse) and raw list
    # (from legacy callers).
    if hasattr(args, "render"):
        account = args.render
    elif isinstance(args, (list, tuple)):
        if len(args) < 2 or args[0] != "--render":
            print("Usage: airuleset.py account-bootstrap --render <account>",
                  file=sys.stderr)
            print("Known accounts: %s" % ", ".join(sorted(SERVICE_ACCOUNTS)),
                  file=sys.stderr)
            return 1
        account = args[1]
    else:
        print("Usage: airuleset.py account-bootstrap --render <account>",
              file=sys.stderr)
        return 1
    if not account:
        print("Usage: airuleset.py account-bootstrap --render <account>",
              file=sys.stderr)
        print("Known accounts: %s" % ", ".join(sorted(SERVICE_ACCOUNTS)),
              file=sys.stderr)
        return 1
    try:
        script = render_root_bootstrap(account)
    except ValueError as e:
        print("ERROR: %s" % e, file=sys.stderr)
        return 1
    print(script)
    return 0
