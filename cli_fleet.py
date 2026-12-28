"""airuleset fleet constants — cluster L-E (#433).

Constants-only leaf promoted VERBATIM out of airuleset.py (#404 point 3 module
split; #433 cluster L, binding sub-split decision 1). Holds the two large,
widely-shared deploy/authority DATA registries — with their infra-rationale
doc-comments intact — so a self-contained CLI leaf can own them and airuleset.py
keeps a facade re-export at each original definition site. Existing readers do
NOT change: resident airuleset.py functions and shipped leaves alike keep
reading ``airuleset.REMOTE_HOSTS`` / ``airuleset.AUTHORITY_BY_USER`` (both stay
test-patchable on airuleset via that facade re-export); a genuinely NEW leaf may
import ``cli_fleet`` directly.

ZERO imports by design — this is pure data (a list of host dicts, a profiles
tuple, a user->profile map) plus a couple of trivial dict-accessor helpers
(``is_paused``/``paused_reason``, #851) kept next to the table they read. No
``import airuleset`` anywhere: this leaf has no outbound couplings, it is a
pure leaf of the dependency DAG.
"""

# #870 F3: controller cutover flag. When False (the dev1-safe default), all
# cutover code is DORMANT — zero runtime change. Commit B (the first push
# FROM the controller box) flips this to True.
CONTROLLER_CUTOVER_DONE = True

# #975: the minimum Claude CLI version every fleet target must run.
# The API floor quoted in the 400 error: "Claude Code 2.1.236 does not support
# this model; version 2.1.251 or newer is required." Bump this deliberately
# when Anthropic raises the floor again.
# #1121: the floor covers every MANAGED model (MANAGED_MODEL): claude-opus-5-5 is
# refused by the API from a CLI < 2.1.280. A managed-lineup swap adds its id here and
# raises the floor in the same commit (tests/test_claude_version_floor_975.py). The
# allowed-only claude-sonnet-5-5 (#1173) needs no entry: CC 2.1.283 already served it
# (warning only, controller probe on #1173). #1504: 2.1.280 serves claude-opus-5-6[1m] (1M window, warning only).
MODEL_MIN_CLAUDE_VERSION = {"claude-opus-5-5": "2.1.280", "claude-opus-5-6": "2.1.280"}
FLEET_CLAUDE_MIN_VERSION = "2.1.280"

# Remote machines that should receive airuleset updates.
# host = the TAILSCALE IP (stable across LAN switches; see #1). Was 10.77.8.134.
REMOTE_HOSTS = [
    {
        "name": "dev2",
        "host": "100.82.64.27",
        "user": "newlevel",
        "repo_path": "~/devel/airuleset",
        # #451: dev2 is a managed deploy target whose `newlevel` user is NOT
        # a sub-dev stream account (not in AUTHORITY_BY_USER), so it was
        # filtered OUT of the meeting-analysis Soniox key delivery -- yet a
        # meeting-analysis session can run here (a montalu session on dev2,
        # 2026-08-13) and the skill greps ~/.soniox.env FIRST (SKILL.md:123).
        # This flag admits dev2 into provision_subdev_soniox_key's target set
        # WITHOUT touching the merge-authority map (AUTHORITY_BY_USER is about
        # merge rights, not meeting-analysis usage). Any future non-subdev
        # meeting-analysis box gets the key the same way -- one line, no
        # parallel mechanism.
        "soniox": True,
        # #1005 — dev2 reaches both venues (SNV is LAN-only, PP over tailscale), so
        # its watchdog job 47 (watchdog/healthz_probe.py, the probe kinds) runs these.
        # `owner` gets the alarm. A declaration runs only on the box whose hostname
        # equals this entry's `name` (box_health_probes).
        "health_probes": [
            {"name": "presenter-snv", "url": "http://presenter.lan/healthz",
             "path": ".ai", "owner": "zbynek", "box": "companion-snv"},
            {"name": "presenter-pp", "url": "http://100.101.72.101/healthz",
             "path": ".ai", "owner": "zbynek", "box": "companion-pp"},
            # #1391: dev1 unreachable on tailnet AND LAN for 4 samples (~15-20 min,
            # longer than a hung-task panic + reboot) -> owner
            {"name": "dev1", "ssh": "100.104.8.125:22,10.77.9.11:22", "down_samples": 4,
             "owner": "zbynek"},
            # #1507: the venue boxes judge the production's failures and dev1's
            # rig-alarm-watch (every 30 s) tells them; here their own death is seen
            {"name": "companion-snv", "ssh": "10.77.9.25:22,100.122.204.47:22",
             "down_samples": 4, "owner": "zbynek"},
            {"name": "companion-pp", "ssh": "100.101.72.101:22", "down_samples": 4, "owner": "zbynek"},
            {"name": "rig-alarm-watch-dev1", "max_age_s": 600, "owner": "zbynek", "box": "dev1",
             "file": "newlevel@100.104.8.125:/home/dcontroller/.local/state/rig-alarm-watch/state.json"},
        ],
    },
    {
        # odoo-gatekeeper VPS (prod merge/deploy + hotfix box). Key-based SSH,
        # NOT the shared "newlevel" password — it is a prod-critical host.
        # Migrated 2026-07-07 to Hetzner cx23 "gk.newlevel.media": tailscale
        # IP 100.90.94.41 (node "gatekeeper-cx23", public 88.99.170.148 =
        # gk.newlevel.media). Do NOT use the MagicDNS name "odoo-gatekeeper"
        # — it resolves to a RETIRED node; the previous HostKey box
        # (100.77.52.43 / 202.148.55.31) is retired too.
        "name": "gatekeeper",
        "host": "100.90.94.41",
        "user": "gatekeeper",
        "repo_path": "~/devel/airuleset",
        "identity": "~/.secrets/gatekeeper_access_ed25519",
        # #998 — DECLARED managed tmux windows (owner directive 2026-09-12).
        # ONE declaration drives everything: role resolution
        # (cli_concurrency.resolve_role), idempotent reboot-safe window
        # creation (cli_tmux_provisioning._managed_windows_create_body, wired
        # into the session-created hook + provisioning-time live-apply, #998
        # item 1(a)), the infra clone as a managed checkout
        # (session-start-fetch.sh). #1137 (owner
        # 25.10.2026) removed the window `mode`: Claude Code decides its own
        # dispatch, the windows keep their names and roles.
        "windows": [
            {"name": "gk", "cwd": "~/devel/odoo/odoo-erp",
             "role": "review"},
            # #1108: gk-infra/gk-quality declare their managed checkout so the
            # install PROVISIONS it (clone when absent — `ensure_declared_
            # checkouts`), never touching an existing tree. The FLOW primary
            # window (gk) carries NO repo: it is the box's own existing
            # checkout, left as-is.
            {"name": "gk-infra", "cwd": "~/devel/odoo/odoo-erp-infra",
             "repo": "zbynekdrlik/odoo-erp", "branch": "develop",
             "role": "infra"},
            # #1074 — the THIRD gk window `gk-quality` (owner directive 18.9.,
            # escalated 21.9.): its own managed odoo-erp checkout. Owns subdev
            # delivery QUALITY end-to-end (review lenses + hand-off gate
            # promotions, root-causing every bounce/release-break into a
            # mechanical guard, fresh-prod-copy + E2E evidence at hand-off, a
            # read-only prod fact source). Provisioned by the SAME data-driven
            # declared-window mechanism as gk-infra (session-created create
            # body, session-start-fetch FF of its own cwd) — no hardcoded
            # install step.
            # #1163 — steered by a WATCH (Job 52, watchdog/watch_triggers.py),
            # never a /goal: scheduled work, owner cadence 25.9. (odoo-erp 7924).
            {"name": "gk-quality", "cwd": "~/devel/odoo/odoo-erp-quality",
             "repo": "zbynekdrlik/odoo-erp", "branch": "develop",
             "role": "quality",
             "steer": "watch", "tz": "Europe/Bratislava", "triggers": [
                 {"name": "watch", "cron": "17 7,19 * * *",
                  "prompt": "Spusti gk-quality watch: prejdi nové bounce, "
                  "fix-forward a release triedy od posledného behu a každú "
                  "novú triedu zapíš ako jednu jednotku na odoo-erp 7924 "
                  "(dizajn → worker → review → merge); bez novej triedy "
                  "nerob nič."},
                 {"name": "weekly-review", "cron": "17 8 * * 1",
                  "prompt": "Spusti týždenný post-release review: `python3 "
                  "~/devel/airuleset/airuleset.py core-quals --post-release "
                  "7` a výsledok zverejni do odoo-erp ops kanála podľa "
                  "odoo-erp 8376 (aj odoo-erp 6383)."}]},
        ],
        # #999 — attached-but-unmounted 20 GB Hetzner volume gk-vol1 (id
        # 106853757, ext4, /dev/disk/by-id/scsi-0HC_Volume_106853757). The
        # managed `volume` provisioning step (cli_disk_guard_root.provision_
        # volume) mounts it and RELOCATES the near-full 38 GB root disk's big
        # tenants onto it to free space (owner 2026-09-12, instead of paying
        # for a bigger VPS). Applied on gk by the gk-infra window
        # (odoo-erp#6989, owner present). No `volume` key = no-op. #1393: + the
        # session transcripts (moved only while no claude session of the account runs).
        "volume": {
            "by_id": "scsi-0HC_Volume_106853757",
            "mount": "/mnt/gk-vol1",
            "relocate": ["/home/gh-runner", "/var/lib/docker", "~/.cache", "~/.claude/projects"],
        },
    },
    # montalu1..8@subdev were removed with the montalu client (#1306, owner
    # 16.11.2026: the accounts and their homes are deleted on subdev).
    {
        # marek@subdev — webterm OBSERVER lane account (#882 scope correction,
        # 2026-09-05: DEV STREAM cancelled but webterm dashboard survives per
        # owner ruling "potrebujem aby marek mal prístup aj k m1"). NOT a dev
        # stream: no stream:marek slice, no tmux stream session, no soniox;
        # registered here so `push` reaches the account and runs
        # `maybe_setup_webterm`. Shell restored from nologin for the lane.
        "name": "marek@subdev",
        "host": "100.118.174.27",
        "user": "marek",
        "repo_path": "~/devel/airuleset",
        "identity": "~/.secrets/gatekeeper_access_ed25519",
    },
    {
        # dominika -- former webterm OBSERVER account (airuleset#867). Her webterm
        # lane was RETIRED (#1426, owner 3.12.2026: never used); the OS account
        # stays until the owner approves deleting it. Kept here so `push` keeps
        # managing its authorized_keys (webterm-only: push + owner keys, no lane
        # key) and the observer exclusions keep it inert (no tmux/Claude, no
        # soniox, no stream sweeps, no generated drop lane; filedrop installs).
        # Classified reduced `fork-no-merge` (the LEAST-privilege profile) in
        # AUTHORITY_BY_USER below, NEVER full: an observe-only account must never
        # merge/deploy/close (see that row).
        "name": "dominika@subdev",
        "host": "100.118.174.27",
        "user": "dominika",
        "repo_path": "~/devel/airuleset",
        "identity": "~/.secrets/gatekeeper_access_ed25519",
        "drop": {"disabled": "#1426: webterm lane retired, no Claude runs here"},
    },
    {
        # miva1 -- 5th sub-dev stream, phase-1 isolated, on the same subdev
        # VPS as david/simap (airuleset#300; tracking ticket for the
        # account itself is odoo-erp#3223). Built by gatekeeper: bare linux
        # user + own SSH keypair, read-only GitHub deploy key, `develop`
        # checkout, empty tmux session -- but no airuleset config until this
        # entry lands. Registered with the SAME operator gatekeeper_access
        # identity requirement as david/simap (never montalu's
        # default-key path), matching this ticket's own "same phase-1
        # isolated shape as simap" framing.
        "name": "miva1@subdev",
        "host": "100.118.174.27",
        "user": "miva1",
        "repo_path": "~/devel/airuleset",
        "identity": "~/.secrets/gatekeeper_access_ed25519",
        # The declared window names the box's tmux window (added 2026-09-21 for
        # the since-removed sequential mode, #1137).
        "windows": [
            {"name": "miva", "cwd": "~/devel/odoo/odoo-erp",
             "role": None},
        ],
    },
    {
        # david2 -- 6th/7th/8th sub-dev streams (airuleset#326, 2026-08-08):
        # THREE MORE parallel david streams, additional capacity for the
        # SAME external slovnormal odoo developer (fork-based, no sudo, no
        # prod keys), provisioned by gatekeeper on the SAME subdev VPS as
        # david1 itself (the renamed base david, #537; odoo-erp#3282).
        # Registered here as a data-only mirror of david1's own entry (host +
        # identity requirement) -- the identity ASSUMPTION is unverified for
        # these specific accounts (mirroring david1's shape is the
        # registration; it does not confirm
        # THIS account's authorized_keys accepts the same operator key --
        # #300's own precedent for this exact caveat). No ssh was attempted
        # from this worktree to verify it (fail2ban risk, #300).
        "name": "david2@subdev",
        "host": "100.118.174.27",
        "user": "david2",
        "repo_path": "~/devel/airuleset",
        "identity": "~/.secrets/gatekeeper_access_ed25519",
        # The declared window names the box's tmux window (added 2026-09-21 for
        # the since-removed sequential mode, #1137).
        "windows": [
            {"name": "d2", "cwd": "~/devel/odoo/odoo-erp",
             "role": None},
        ],
    },
    {
        "name": "david3@subdev",
        "host": "100.118.174.27",
        "user": "david3",
        "repo_path": "~/devel/airuleset",
        "identity": "~/.secrets/gatekeeper_access_ed25519",
        # The declared window names the box's tmux window (added 2026-09-21 for
        # the since-removed sequential mode, #1137).
        "windows": [
            {"name": "d3", "cwd": "~/devel/odoo/odoo-erp",
             "role": None},
        ],
    },
    {
        "name": "david4@subdev",
        "host": "100.118.174.27",
        "user": "david4",
        "repo_path": "~/devel/airuleset",
        "identity": "~/.secrets/gatekeeper_access_ed25519",
        # The declared window names the box's tmux window (added 2026-09-21 for
        # the since-removed sequential mode, #1137).
        "windows": [
            {"name": "d4", "cwd": "~/devel/odoo/odoo-erp",
             "role": None},
        ],
    },
    # david5@subdev, david6@subdev, david7@subdev, david8@subdev (#1341): the
    # david2-4 shape. Gatekeeper's `/new-subdev` created the accounts on
    # 17.11.2026 (odoo-erp#10214); the controller key was verified on each.
    *({"name": "%s@subdev" % _u,
        "host": "100.118.174.27",
        "user": _u,
        "repo_path": "~/devel/airuleset",
        "identity": "~/.secrets/gatekeeper_access_ed25519",
        "windows": [
            {"name": "d" + _u[5:], "cwd": "~/devel/odoo/odoo-erp",
             "role": None},
        ],
    } for _u in ("david5", "david6", "david7", "david8")),
    {
        # forestshop-dev (airuleset#406, 2026-08-12): owner-dedicated Hetzner
        # Nbg1 cx23 box for zbynekdrlik/forestshop-app. No tailscale -- the
        # owner explicitly declined it -- so it is addressed by its own
        # public DNS name (the ticket's own literal ssh address for BOTH
        # accounts), not the raw IP 178.105.89.168; the DNS name is already
        # the address used everywhere (the ticket text, and
        # forestshop_app's own .claude/rules/deploy.md, which shows
        # `ssh admin@forestshop-dev.newlevel.media` in routine use). No
        # `identity` pinned: that same deploy.md file shows the ssh command
        # already working with NO -i flag from dev1 -- i.e. dev1's own
        # default key (~/.ssh/id_ed25519) is already authorized there, the
        # same "default newlevel key, no identity" shape montalu1@subdev
        # already uses. Deliberately NOT the ~/.ssh/forestshop_dev_backup_pull
        # key found on dev1's disk -- its own comment
        # (forestshop-dev-backup-pull@dev1) marks it single-purpose for a
        # backup-pull flow, never general shell access. Full authority
        # (not registered in AUTHORITY_BY_USER below) per the ticket's own
        # explicit ask -- this is the owner's own trusted box, not an
        # external sub-dev stream.
        "name": "admin@forestshop-dev",
        "host": "forestshop-dev.newlevel.media",
        "user": "admin",
        "repo_path": "~/devel/airuleset",
        # #679: pinned PUBLIC ssh host keys for this public-DNS target. Same
        # public-internet threat class as spinbike-vps (#669) and WORSE: this
        # entry carries no `identity`, so the deploy loop takes the no-identity
        # `sshpass -f <password file>` branch -- under StrictHostKeyChecking=no a MITM
        # on the path to forestshop-dev.newlevel.media (or a DNS hijack) would
        # get ANY host key accepted AND receive the fleet-shared password. The
        # pin verifies the host key STRICTLY (cli_remote.host_key_check_opts),
        # so a MITM's key fails BEFORE any auth -- the password can never be
        # handed over. PUBLIC key material -- safe to commit, exactly like
        # cli_owner_keys.OWNER_PUBKEYS. Each line is `<type> <base64>` WITHOUT
        # the address; cli_remote materializes them into a known_hosts file
        # keyed to `host` (the DNS name ssh connects by -- CheckHostIP defaults
        # to no, so no HostKeyAlias is needed). Captured on dev1 (the maintainer
        # box) with auth-less `ssh-keyscan`, cross-verified byte-for-byte
        # against dev1's existing authenticated-deploy known_hosts entries (the
        # DNS-name line + the raw-IP 178.105.89.168 lines) AND one authenticated
        # `ssh admin@forestshop-dev.newlevel.media` connection over the
        # documented default-key path (rc 0, hostname forestshop-dev, repo
        # present); ed25519 fingerprint
        # SHA256:sP+uKY/5B+85xQoNUs+RfJ5SwMozoQWUWNi/EouGZI8. Both this and the
        # stepan@ entry below are the SAME physical box, so they carry the SAME
        # pin. A genuine host-key rotation will hard-fail the deploy LOUDLY
        # until these are re-captured + re-committed -- the intended fail-safe
        # direction. (An `identity` to leave the shared-password branch is a
        # separate decision the ticket explicitly defers -- pinning alone fully
        # closes the exposure this ticket names.)
        "host_keys": [
            "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIF0hQYw2+OticG0PVhzzDeJzghERkK7g+WkqpDihlbiI",
            "ecdsa-sha2-nistp256 AAAAE2VjZHNhLXNoYTItbmlzdHAyNTYAAAAIbmlzdHAyNTYAAABBBHpFPlgqeS8+KP2L9KrlVSKqezEK19l8IgdDCubJPxISCF8L4X7TO/TkOkBXoYVKPgaLyEV2rva6zlihdef4h9o=",
            "ssh-rsa AAAAB3NzaC1yc2EAAAADAQABAAABgQCM20xevli5Jj4pdx3m0lQs7m81ZMY6+b20kIwrtM1hLjbEV9JOW7G2P15zcCEeHwtkqn36BSERbkKVX9tf8aXy7TD+Wh80o70cUhh77r2janngtCGkHNWbag/Q9mvOrIos6f1BQjkMlH77g6O5Fav5ZaOADzKPlyP9EqYc++ZIrGkaoqeJUirFGVVY7OhdF5Zx2g4UUfEv92SxvAB9W6mWVabotoFdEh2qlY0iX8o7uL0vTim63E82E1dxU2QkYH6mtMimn8rU1oNfg3IM5N2ZzIar3U6XwlcQmNkNm7Xjj2Fl95F1r6s4V363b3UrnDeK+qf1EtJMv9bOILDIJgqGDU+OQBEfvA/Y9jfeaC4LxO4JeniRcgJVIH8gyPhmOUJ7/RSp/R+7394KXo1ueKv1DVZKN0V99GLmUUwHjT8Eh6tg+Ma5tOoj81jHrRyJ07qYOC34ERvfTeH6bctKmCA73wsTXTbOVq6lPL9X6w/Disnfu6EBLPFLSiwFEHbNnLk=",
        ],
    },
    {
        # stepan@forestshop-dev -- StepanDK's own isolated dev account on
        # the SAME box (see the admin@forestshop-dev entry above for the
        # host/identity rationale -- same shape). No independent evidence
        # was found confirming this SPECIFIC account's default-key auth
        # (the deploy.md evidence only ever shows the admin@ account) -- the
        # supervisor's first live push is the first real proof this
        # account's default-key auth actually works; a failure here is a
        # one-line fix (add "identity": "<path>") once the correct key is
        # known, not a redesign.
        "name": "stepan@forestshop-dev",
        "host": "forestshop-dev.newlevel.media",
        "user": "stepan",
        "repo_path": "~/devel/airuleset",
        # #679: same physical box as admin@forestshop-dev above -> the SAME
        # committed PUBLIC host-key pin (see that entry for the full provenance
        # + rationale). Both accounts connect by the same DNS name, so
        # cli_remote materializes ONE shared known_hosts pin for both.
        "host_keys": [
            "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIF0hQYw2+OticG0PVhzzDeJzghERkK7g+WkqpDihlbiI",
            "ecdsa-sha2-nistp256 AAAAE2VjZHNhLXNoYTItbmlzdHAyNTYAAAAIbmlzdHAyNTYAAABBBHpFPlgqeS8+KP2L9KrlVSKqezEK19l8IgdDCubJPxISCF8L4X7TO/TkOkBXoYVKPgaLyEV2rva6zlihdef4h9o=",
            "ssh-rsa AAAAB3NzaC1yc2EAAAADAQABAAABgQCM20xevli5Jj4pdx3m0lQs7m81ZMY6+b20kIwrtM1hLjbEV9JOW7G2P15zcCEeHwtkqn36BSERbkKVX9tf8aXy7TD+Wh80o70cUhh77r2janngtCGkHNWbag/Q9mvOrIos6f1BQjkMlH77g6O5Fav5ZaOADzKPlyP9EqYc++ZIrGkaoqeJUirFGVVY7OhdF5Zx2g4UUfEv92SxvAB9W6mWVabotoFdEh2qlY0iX8o7uL0vTim63E82E1dxU2QkYH6mtMimn8rU1oNfg3IM5N2ZzIar3U6XwlcQmNkNm7Xjj2Fl95F1r6s4V363b3UrnDeK+qf1EtJMv9bOILDIJgqGDU+OQBEfvA/Y9jfeaC4LxO4JeniRcgJVIH8gyPhmOUJ7/RSp/R+7394KXo1ueKv1DVZKN0V99GLmUUwHjT8Eh6tg+Ma5tOoj81jHrRyJ07qYOC34ERvfTeH6bctKmCA73wsTXTbOVq6lPL9X6w/Disnfu6EBLPFLSiwFEHbNnLk=",
        ],
    },
    {
        # SpinBike Hetzner VPS (airuleset#408, 2026-08-12): no tailscale --
        # the owner explicitly declined it (spinbike#350) -- so this is
        # addressed by its raw public IPv4 with an explicit pinned
        # identity, the first managed target that cannot use a MagicDNS
        # name. Shape given verbatim by the maintainer's own comment on the
        # ticket (issuecomment-5268350062): REMOTE_HOSTS already supports a
        # keyed public-IP target (see the gatekeeper entry above), no push
        # code change needed. `identity` is REQUIRED here (unlike
        # forestshop-dev) because there is no derivable evidence of a
        # working default-key path, and the ticket explicitly states this
        # key was freshly generated "for this box only, not shared" --
        # falling back to no-identity here would silently attempt the
        # shared dev1/dev2 sshpass password against an account that is NOT
        # part of that shared-password convention. Full authority (not
        # registered in AUTHORITY_BY_USER below), same reasoning as
        # forestshop-dev.
        "name": "spinbike-vps",
        "host": "167.233.245.147",
        "user": "newlevel",
        "repo_path": "~/devel/airuleset",
        "identity": "~/.ssh/spinbike_vps",
        # #669: pinned PUBLIC ssh host keys for this raw-public-IP target.
        # Every OTHER managed host is a private tailscale/subdev address where a
        # StrictHostKeyChecking=no (TOFU) posture is acceptable; spinbike-vps is
        # the FIRST target reached over the public internet by raw IP, so its
        # push-path ssh legs must verify the host key STRICTLY (see
        # cli_remote.host_key_check_opts). PUBLIC key material -- safe to commit,
        # exactly like cli_owner_keys.OWNER_PUBKEYS. Each line is `<type>
        # <base64>` WITHOUT the address; cli_remote materializes them into a
        # known_hosts file keyed to `host` for `-o UserKnownHostsFile`.
        # Captured on dev1 (the maintainer box) with auth-less `ssh-keyscan`,
        # cross-verified byte-for-byte against dev1's existing authenticated-
        # deploy known_hosts entries AND an authenticated `ssh -i
        # ~/.ssh/spinbike_vps` connection (ed25519 fingerprint
        # SHA256:biFKgHhb7NP//kfDbvUzEe1R/ZDJkKhRe7hTy7CmS6c). A genuine host-key
        # rotation on spinbike will hard-fail the deploy LOUDLY until these are
        # re-captured + re-committed -- the intended fail-safe direction.
        "host_keys": [
            "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIJ4gdjBncONNRHmRw+W8hNFBDkkvEORFWLBxXUWS2r7g",
            "ecdsa-sha2-nistp256 AAAAE2VjZHNhLXNoYTItbmlzdHAyNTYAAAAIbmlzdHAyNTYAAABBBOGOPIXqySpMtYUHf3LOdpOWUwhUqxQb6tPwohllTPO0jtjF7YgTw7BKT+NQlFL2QapbGET925FaO/ZIPamFFm8=",
            "ssh-rsa AAAAB3NzaC1yc2EAAAADAQABAAABgQDJdt/emE+jSbKDUgS2WBAPicPNJaVGFSPZ2svAtkfzDWxTS3duvDNR/i9S1D9Rv1VWbAzBrBFyXDZG/UmblLatzozd+DJjl7lf2/5opuW4qrtyqwNqr6rpyClo2U5xH3ftR6atZu+T4uJnAWBjasH9WLD7TvV/IU0m/627tEkwOJollYKdEz1bEVcYW697CHFROAmEehgThm8Ikio0vBPhUHG7POigquZS/ZDgJNqcaBPpeWgni0NRRcn/pmoKwEywUJx4DgKw6Okulan27Scx3K2E7luRa6xZsEbtQWTNiNOoBQM2+MyFwLxZwi3P+CiINcrYeactngnmSrwtH6tcNlGUmqHp8zF7rEZESpAlvwoErK7XjAO8ML76JuwwDmAcOXDwfUKJzWO6tNYjMeaEQOdEVNodpyesRFM2qvBAzn8FQWeoGRoBEPDAVNTpRzv6jmMgkXeB0Lu3TwqlZ3bhSn1vXdxbTXMinTNXp0lcsmLGz9g78VXCvybUj52LFYE=",
        ],
        # #659: a VPS-class OWNER target (the owner's own box, full authority).
        # This flag gates the owner-VPS-only provisioning: the deploy loop sets
        # AIRULESET_OWNER_VPS=1 for this host so cmd_install's
        # provision_owner_sudo() installs NOPASSWD sudo for the owner user.
        # (#669: the #659 headless CLAUDE_CODE_OAUTH_TOKEN delivery was REMOVED
        # -- login/auth on a target is the PROJECT claudy's job, airuleset never
        # touches auth; owner ROZHODNUTÉ #659.) Sub-dev stream accounts carry NO
        # such flag (they stay sudo-less), so this is per-target, never a
        # blanket rule.
        "owner_vps": True,
    },
    {
        # david1 (#537): the renamed base david stream (was `david`; #537 live
        # rename 2026-08-21: in-place usermod on subdev, uid 1000 kept, home
        # moved to /home/david1, primary group renamed, linger re-enabled,
        # CC per-project state migrated, stale /home/david symlinks repointed,
        # session relaunched, token delivery `delivered: stream=david1`
        # verified). Identity mirrors the base: the operator gatekeeper_access
        # identity. David's isolated external-dev user (slovnormal odoo dev
        # stream: no sudo, no prod keys, can't read other homes).
        "name": "david1@subdev",
        "host": "100.118.174.27",
        "user": "david1",
        "repo_path": "~/devel/airuleset",
        "identity": "~/.secrets/gatekeeper_access_ed25519",
        # The declared window names the box's tmux window (added 2026-09-21 for
        # the since-removed sequential mode, #1137).
        "windows": [
            {"name": "d1", "cwd": "~/devel/odoo/odoo-erp",
             "role": None},
        ],
    },
    {
        # simap1 — the renamed 4th sub-dev stream (was `simap`; #537 live
        # rename 2026-08-18: in-place usermod on subdev, uid 1003 kept,
        # home moved to /home/simap1, linger re-enabled; the old
        # `simap@subdev` entry + its AUTHORITY_BY_USER row are GONE — the
        # OS account no longer exists). Original build history: airuleset#143
        # (Odoo 19 demo, gatekeeper_access identity, operator keys).
        "name": "simap1@subdev",
        "host": "100.118.174.27",
        "user": "simap1",
        "repo_path": "~/devel/airuleset",
        "identity": "~/.secrets/gatekeeper_access_ed25519",
        # #851 owner directive 2026-09-02: simap is a PAUSED stream until the
        # customer decides — never re-heal, never deploy, never contact it.
        # Resume = delete this key (the ONLY resume mechanism, #851 design
        # point 5) — no separate flag, no `--skip` invocation option.
        "paused": ("owner 2026-09-02: simap pozastavený, kým sa zákazník "
                    "nevyjadrí (odoo-erp stream simap1); gk mu obmedzil "
                    "prístup — NEliečiť, NEdeployovať"),
    },
]


def _append_dev1_if_cutover():
    """Conditionally add dev1 as a deploy TARGET when the cutover is done.

    Called at module-load time AND available for tests to re-invoke after
    patching CONTROLLER_CUTOVER_DONE. When False, a no-op."""
    if CONTROLLER_CUTOVER_DONE and not any(
            h.get("name") == "dev1" for h in REMOTE_HOSTS):
        REMOTE_HOSTS.append({
            "name": "dev1",
            "host": "100.104.8.125",
            "user": "newlevel",
            "repo_path": "~/devel/airuleset",
            "identity": "~/.secrets/airuleset_push_ed25519",
            # NOT owner_vps: that flag drives sudoers NOPASSWD provisioning
            # (provision_owner_sudo) — dev1's sudo state is the owner's own,
            # never fleet-provisioned (Fable review YELLOW-2).
            # dev_workstation: the owner still runs live dev sessions here, so
            # the watchdog conformance drift dimension stays skipped for it
            # (_watchdog_is_deploy_target) until dev1 becomes a pure target.
            "dev_workstation": True,
            "soniox": True,
        })


_append_dev1_if_cutover()

# claudy@controller (#960): the claudy project (zbynekdrlik/claudy — read-only
# dashboard over Claude account fleet) migrated from dev1 to the controller as
# a standalone managed target (owner directive on #954, 2026-09-08). The
# `claudy` unix account is a service account on the controller box, separate
# from `airuleset` (own repo, own systemd units, own secrets, own tmux
# sessions). Push deploys via SSH loopback (tailscale IP, same box) with the
# push key. The `"pending": True` flag keeps _deployable_hosts from contacting
# the account until the owner runs the root bootstrap + initial clone + first
# manual install (R2 Fable review finding: a live entry before the account
# exists = DEPLOY FAILED on the next push).
REMOTE_HOSTS.append({
    "name": "claudy@controller",
    "host": "100.101.214.103",
    "user": "claudy",
    "repo_path": "~/devel/airuleset",
    "identity": "~/.secrets/airuleset_push_ed25519",
    "pending": False,
})

# #1184 PROJECT accounts (declared in cli_account_bootstrap.SERVICE_ACCOUNTS):
# push manages each one's airuleset over the push key its root bootstrap
# installed, and each keeps a generated drop lane (#1237; share from push 2,
# #1238). `pending` until that root bootstrap ran: no ssh to it from push, the
# minter timer, the CI secret sync or the peer root leg (#1267,
# `bootstrap.is_pending`); its drop lane's DNS/Access still go live (varos too).
REMOTE_HOSTS += [
    {"name": "%s@%s" % (user, box), "host": address, "user": user,
     "repo_path": "~/devel/airuleset",
     "identity": "~/.secrets/airuleset_push_ed25519", "pending": pending}
    for user, box, address, pending in (
        ("fohmixer", "dev1", "100.104.8.125", False),      # #1183, live 29.9.
        ("varos", "dev1", "100.104.8.125", False),         # #1220, on dev1 since 24.12. (#1187)
        ("wall-bridge", "dev1", "100.104.8.125", False),   # #1267, live 29.10.
        ("songplayer", "dev1", "100.104.8.125", False),    # #1267, live 29.10.
        ("dstack", "dev1", "100.104.8.125", False),   # #1270, live 30.10.
        ("dasio", "dev1", "100.104.8.125", False),    # #1270, live 30.10.
        ("iemmixer", "dev1", "100.104.8.125", False),      # #1270, live 30.10.
        ("dcontroller", "dev1", "100.104.8.125", False),   # #1273, live 31.10.
        ("dsync", "dev1", "100.104.8.125", False),         # #1280
        ("intercom", "dev1", "100.104.8.125", False),      # #1280
        ("obs", "dev1", "100.104.8.125", False),           # #1280
        ("shading", "dev1", "100.104.8.125", False),       # #1280
        ("vstack", "dev1", "100.104.8.125", False),        # #1280
        ("nlch-finances", "dev1", "100.104.8.125", False),  # #1295
        ("tuke", "dev1", "100.104.8.125", False),           # #1296
        ("mikrotik-pz", "dev1", "100.104.8.125", False),    # #1310
        ("devbridge", "dev1", "100.104.8.125", False),     # #1320, live 14.11.
        ("fleet-backup", "dev1", "100.104.8.125", False),  # #1339, live 16.11.
        ("companion-updater", "dev1", "100.104.8.125", False),  # #1363
        ("restreamer", "dev1", "100.104.8.125", False),  # #1373, live 19.11.
        ("wall-songs", "dev1", "100.104.8.125", False),  # #1390, live 21.11.
        ("bazos", "dev1", "100.104.8.125", False),  # #1394, live 23.11.
        ("mikrotik-nlm", "dev1", "100.104.8.125", False),  # #1401, live 27.11.
        ("akcie", "dev1", "100.104.8.125", False),  # #1430, live 4.12.
        ("remoteos-mcp", "dev1", "100.104.8.125", False),  # #1431, live 5.12.
        ("blinderkitten", "dev1", "100.104.8.125", False),  # #1458, live 8.12.
        ("tally", "dev1", "100.104.8.125", False),  # #1482, live 14.12.
        ("autofocus", "dev1", "100.104.8.125", False), ("dfb", "dev1", "100.104.8.125", False),  # #1495, #1496, live 18.12.
        ("nlvpn", "dev1", "100.104.8.125", False), ("resolume", "dev1", "100.104.8.125", False), ("nstack", "dev1", "100.104.8.125", False), ("smixer", "dev1", "100.104.8.125", False), ("astack", "dev1", "100.104.8.125", False), ("wstack", "dev1", "100.104.8.125", False), ("content-creator", "dev1", "100.104.8.125", False), ("streamer", "dev1", "100.104.8.125", False),  # #1187, #1542 live 23.12., #1548 live 24.12.
        ("vswitcher", "dev1", "100.104.8.125", False),  # #1508, live 22.12.
        ("eft5000", "dev1", "100.104.8.125", False),  # #1488, live 16.12.
        ("mediabox", "dev1", "100.104.8.125", False),  # #1187, prepared 23.12.; the project runs as newlevel/camera-box until the cutover
        # #1348/#1432 (owner 4.12.: dev1 is private): the Slovnormal accounts live on subdev.
        ("pz-server", "subdev", "100.118.174.27", False),  # #1348, live 4.12.
        ("sn-patrik", "subdev", "100.118.174.27", False), ("sn-david", "subdev", "100.118.174.27", False),
    )
]


def is_paused(remote):
    """True if a REMOTE_HOSTS entry carries a `"paused": "<why + date>"`
    marker (#851) -- an account the owner has frozen (a customer/access
    dispute) that must NEVER be auto-contacted (no deploy, no re-heal, no
    ssh of any kind) until the owner deletes the flag. Zero imports, zero
    outbound coupling -- a one-line accessor kept next to the table it
    reads, consistent with this leaf's own "pure data, no logic" design."""
    return bool(remote.get("paused"))


def paused_reason(remote):
    """The `paused` string itself (why + date), or `""` when the entry is
    not paused -- never `None`, so a caller can always format it safely
    (e.g. an f-string SKIPPED line) without an extra None-check."""
    return remote.get("paused") or ""


def is_unreachable(remote):
    """True for a `pending` entry (the OS account does not exist yet) or a
    `paused` one (#851) -- THE predicate every unattended ssh loop over
    REMOTE_HOSTS honours (`cli_remote._deployable_hosts`, `nudges --fleet`)."""
    return bool(remote.get("pending")) or is_paused(remote)


def unreachable_accounts():
    """`(user, host)` of every `is_unreachable` REMOTE_HOSTS entry, read at
    call time so a test's patch is honoured. A consumer with its own
    declarative target list (the webterm inventories) filters through this
    (#1341: pending david5-8 tabs made the U collectors ssh missing users and
    subdev fail2ban banned the controller)."""
    return frozenset((r.get("user"), r.get("host")) for r in REMOTE_HOSTS
                     if is_unreachable(r))


def _box_self_entry(user, hostname=None):
    """The REMOTE_HOSTS entry for the box THIS process runs on -- matched by
    unix account ``user`` AND this box's own name (#1032). Sibling of
    ``box_windows`` / ``box_health_probes``, but with the #1005 hostname
    scoping EXTENDED to the ``<user>@<box>`` sub-dev naming: the ``simap1@
    subdev`` entry's ``name`` is ``"simap1@subdev"``, NOT the bare OS hostname
    ``"subdev"``, so ``box_health_probes``'s strict ``name == host_label``
    would MISS it.

    A ``user`` unique in the table (every sub-dev stream -- simap1/montalu1/
    ...) is returned directly (the only paused entries are these unique-user
    streams). A ``user`` shared by several entries (the ``newlevel``
    workstations dev1/dev2/spinbike) is disambiguated by this box's name --
    the bare ``name`` (``dev2``) or the box-part of a ``<user>@<box>`` name.
    ``hostname`` is injectable for tests; ``None`` resolves it lazily via
    ``socket.gethostname()`` (the zero-top-import leaf idiom
    ``box_health_probes`` uses). Returns ``None`` when no entry matches -- the
    deploy SOURCE (dev1, not in REMOTE_HOSTS) and any unknown account/box, so a
    paused decision built on this FAILS SAFE to not-paused (alerts keep
    flowing) rather than to a wrong silence."""
    if not user:
        return None
    matches = [r for r in REMOTE_HOSTS if r.get("user") == user]
    if not matches:
        return None
    if len(matches) == 1:
        return matches[0]
    if hostname is None:
        import socket
        try:
            hostname = socket.gethostname()
        except Exception:
            hostname = ""
    host_label = (hostname or "").split(".")[0]
    for r in matches:
        if str(r.get("name") or "").split("@")[-1] == host_label:
            return r
    return None


def box_is_paused(user, hostname=None):
    """True iff the fleet entry for the box THIS watchdog runs on carries a
    ``paused`` marker (#851/#1032) -- an account the owner froze (a customer/
    access dispute). On such a box ``run_once`` suppresses its OWNER-ALERTING
    jobs (a frozen stream's drift is EXPECTED and the owner can act on none of
    it), while recovery + local-hygiene jobs keep running. Entry resolved by
    ``_box_self_entry`` (user + this box). Fail direction: an unmatched box is
    NOT paused -- a paused box is always a unique-``user`` sub-dev stream, so it
    is never missed, and a false silence is never introduced."""
    remote = _box_self_entry(user, hostname)
    return is_paused(remote) if remote else False


def box_paused_reason(user, hostname=None):
    """The ``paused`` reason (why + date) for the box THIS watchdog runs on, or
    ``""`` when it is not paused (#851/#1032) -- so ``cmd_status`` can render a
    ``paused: <reason>`` row on the box itself. Never ``None`` (safe to
    format)."""
    remote = _box_self_entry(user, hostname)
    return paused_reason(remote) if remote else ""


# #1174 — DECLARED machine-nudge PROFILES per box type (owner 28.9.2026). The
# baseline = each type's LIVE set read on 28.9 (the rollout changes nothing).
# cli_nudge_profiles resolves a box's profile (an entry's `nudge_profile` wins).
_NUDGE_CORE = ("goal-guard", "partition-audit", "queue-arrival", "release-gap",
               "u-freshness", "w-triage")   # w-triage: #1404, every project session
# B9 fix (26.10.2026): job 4's `working-stall` stuck-check joins gk + stream.
NUDGE_PROFILES = {
    "gk": frozenset(_NUDGE_CORE + ("infra-priority", "watch-trigger",
                                   "working-stall")),
    "stream": frozenset(_NUDGE_CORE + ("bounce", "checkout-lag",   # + #1176 census
                                       "working-stall")),
    "controller": frozenset({"queue-arrival", "w-triage"}),
    "workstation": frozenset({"w-triage"}),
}


# ---------------------------------------------------------------------------
# #998 — DECLARED managed windows (owner directive 2026-09-12)
# ---------------------------------------------------------------------------

#: The valid values for a declared window's ``role`` (``None`` = no role).
#: ``resolve_role`` (cli_concurrency) is the single consumer; kept here next to
#: the data it validates.
WINDOW_ROLES = ("review", "infra", "quality")  # #1074 — the gk-quality window


def _window_name_ok(name):
    """Token-safe window name: ASCII alnum start, then ASCII alnum / . _ -
    only (the tmux argv-injection guard the #656 owner-VPS block applies). No
    regex / no char-literal table — this leaf is pure-data, zero-imports by
    design, so a per-char ``isascii()``/``isalnum()`` check keeps it so."""
    s = str(name)
    if not s or not (s[0].isascii() and s[0].isalnum()):
        return False
    return all((c.isascii() and c.isalnum()) or c in "._-" for c in s)


def _repo_ok(s):
    """#1108: a declared window's ``repo`` — ``owner/name`` where each side is
    ASCII alnum / ``.`` ``_`` ``-`` only, exactly one slash (the same
    ``^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$`` shape, as a per-char check to keep
    this leaf zero-import). The value is baked into a ``git clone
    https://github.com/<repo>.git`` URL + a ``gh repo set-default <repo>``
    argv, so it must carry no shell/URL metachar AND (review F2) neither
    segment may START with ``-`` — a leading dash is an argv-flag token to
    ``gh repo set-default <repo>``, exactly what ``_branch_ok`` bars for
    ``git clone -b <branch>``."""
    s = str(s)
    if s.count("/") != 1:
        return False
    owner, _, name = s.partition("/")
    if not owner or not name:
        return False
    if not (owner[0].isascii() and owner[0].isalnum()):
        return False
    if not (name[0].isascii() and name[0].isalnum()):
        return False
    return all((c.isascii() and c.isalnum()) or c in "._-"
               for c in owner + name)


def _branch_ok(s):
    """#1108: a declared window's ``branch`` — a safe git ref token: ASCII
    alnum start, then ASCII alnum / ``.`` ``_`` ``-`` ``/``, no ``..``, no
    leading/trailing ``/``. Baked as the value of ``git clone -b <branch>``, so
    a leading ``-`` (argv-flag injection) and any shell metachar are barred."""
    s = str(s)
    if not s or ".." in s or s.startswith("/") or s.endswith("/"):
        return False
    if not (s[0].isascii() and s[0].isalnum()):
        return False
    return all((c.isascii() and c.isalnum()) or c in "._-/" for c in s)


def managed_windows(remote):
    """The DECLARED managed tmux windows for a REMOTE_HOSTS entry (#998), or
    ``[]`` when the entry declares none — an empty list means "one default
    window, today's behaviour, byte-identical", the state of every target but
    gk. Each window is ``{"name", "cwd", "role"}``; ``role`` may be ``None``
    (no role). Pure accessor, no logic, kept next to
    the table it reads (the ``is_paused``/``paused_reason`` shape)."""
    return list(remote.get("windows") or [])


def validate_windows(windows):
    """Return a list of human-readable error strings for a ``windows``
    declaration (``[]`` == valid). A shape check only — name/cwd must be
    present + token-safe (the tmux argv-injection guard the #656 owner-VPS
    block already applies), ``role`` ∈ WINDOW_ROLES or None. Used by the fleet-symmetry test + any provisioning
    that bakes a window name/cwd into a tmux command."""
    errs = []
    if not isinstance(windows, list):
        return ["windows is %s, not a list" % type(windows).__name__]
    seen = set()
    for i, w in enumerate(windows):
        if not isinstance(w, dict):
            errs.append("window[%d] is %s, not a dict" % (i, type(w).__name__))
            continue
        name = w.get("name")
        if not name or not _window_name_ok(name):
            errs.append("window[%d] name %r is missing or not token-safe" % (i, name))
        elif name in seen:
            errs.append("window[%d] duplicate name %r" % (i, name))
        else:
            seen.add(name)
        cwd = w.get("cwd")
        if not cwd or not isinstance(cwd, str) or cwd.startswith("/") or ".." in cwd:
            errs.append("window[%d] cwd %r is missing, absolute, or contains .." % (i, cwd))
        role = w.get("role")
        if role is not None and role not in WINDOW_ROLES:
            errs.append("window[%d] role %r not in %s" % (i, role, WINDOW_ROLES))
        # #1108: OPTIONAL repo/branch — a declared window's managed checkout the
        # install clones when absent (`ensure_declared_checkouts`). Absent ==
        # today (a window with no clone step, byte-identical). When present they
        # are baked into a clone URL/argv, so the shape must be token-safe.
        repo = w.get("repo")
        if repo is not None and not _repo_ok(repo):
            errs.append("window[%d] repo %r is not owner/name token-safe"
                        % (i, repo))
        branch = w.get("branch")
        if branch is not None and not _branch_ok(branch):
            errs.append("window[%d] branch %r is not a safe ref token"
                        % (i, branch))
        # #1163 OPTIONAL steer=watch + its triggers (contents: watch_triggers.validate_watch)
        steer, trigs = w.get("steer"), w.get("triggers")
        if steer not in (None, "watch") or (steer == "watch") != bool(
                isinstance(trigs, list) and trigs):
            errs.append("window[%d] steer %r needs non-empty triggers iff 'watch'" % (i, steer))
    return errs


def box_windows(user):
    """The declared managed windows for the box whose unix account is
    ``user`` (#998) — the FIRST REMOTE_HOSTS entry with ``user == <user>``
    that declares ``windows``, else ``[]``. This is how a box finds its OWN
    window declaration (role resolution scopes to the box's own entry, so
    a montalu box at ``~/devel/odoo/odoo-erp`` is never mis-classified as the
    gk review window). Pure lookup over the facade table."""
    if not user:
        return []
    for remote in REMOTE_HOSTS:
        if remote.get("user") == user:
            w = managed_windows(remote)
            if w:
                return w
    return []


def managed_health_probes(remote):
    """The DECLARED external /healthz probes for a REMOTE_HOSTS entry (#1005),
    or ``[]`` when the entry declares none — the sibling of ``managed_windows``.
    Each probe is ``{"name", "url", "path", ("owner")}``: ``path`` is a dotted
    JSON path into the /healthz body (``.ai``) whose ``connected``/``error``
    fields the watchdog job reads; ``owner`` (optional) routes the outage alert
    to a specific owner surface (#710), else the box owner. Pure accessor, no
    logic, kept next to the table it reads."""
    return list(remote.get("health_probes") or [])


def validate_health_probes(probes):
    """Human-readable errors of a ``health_probes`` declaration (``[]`` == valid), the
    sibling of ``validate_windows``. A SHAPE check only. Used by the fleet-symmetry
    test + the watchdog wiring that hands these to a network GET."""
    import re
    errs = []
    if not isinstance(probes, list):
        return ["health_probes is %s, not a list" % type(probes).__name__]
    seen = set()
    for i, p in enumerate(probes):
        if not isinstance(p, dict):
            errs.append("health_probe[%d] is %s, not a dict" % (i, type(p).__name__))
            continue
        name = p.get("name")
        if not name or not _window_name_ok(name):
            errs.append("health_probe[%d] name %r is missing or not token-safe" % (i, name))
        elif name in seen:
            errs.append("health_probe[%d] duplicate name %r" % (i, name))
        else:
            seen.add(name)
        url = p.get("url")
        if "file" in p:         # #1507: {"file": "<user>@<ipv4>:</path>", "max_age_s"}
            age = p.get("max_age_s")
            if not re.fullmatch(r"[a-z][a-z0-9-]*@\d{1,3}(?:\.\d{1,3}){3}:/[\w./-]+", str(p["file"])):
                errs.append("health_probe[%d] file %r is not <user>@<ipv4>:</path>" % (i, p["file"]))
            if not isinstance(age, int) or isinstance(age, bool) or age < 1 or set(p) & {"url", "path", "ssh"}:
                errs.append("health_probe[%d] needs max_age_s and no url/path/ssh" % i)
        elif "ssh" in p:          # #1391: {"ssh": "<ipv4>:<port>[,...]", "down_samples"?}
            for t in str(p.get("ssh")).split(","):
                m = re.fullmatch(r"([0-9]{1,3})\.([0-9]{1,3})\.([0-9]{1,3})\.([0-9]{1,3}):([0-9]{1,5})", t)
                if not m or max(map(int, m.groups()[:4])) > 255 or not 0 < int(m.group(5)) < 65536:
                    errs.append("health_probe[%d] ssh %r is not <ipv4>:<port>" % (i, t))
            if url is not None or p.get("path") is not None:
                errs.append("health_probe[%d] mixes ssh with url/path" % i)
        else:
            if not url or not isinstance(url, str) or not (
                    url.startswith("http://") or url.startswith("https://")):
                errs.append("health_probe[%d] url %r is missing or not http(s)" % (i, url))
            path = p.get("path")
            if not path or not isinstance(path, str) or not path.startswith(".") or ".." in path:
                errs.append(
                    "health_probe[%d] path %r is missing, not dotted, or contains .." % (i, path))
        ds = p.get("down_samples", 2)
        if not isinstance(ds, int) or isinstance(ds, bool) or ds < 1:
            errs.append("health_probe[%d] down_samples %r is not a positive int" % (i, ds))
        owner = p.get("owner")
        if owner is not None and (not isinstance(owner, str) or not _window_name_ok(owner)):
            errs.append("health_probe[%d] owner %r is not token-safe" % (i, owner))
        if "box" in p and p["box"] not in [q.get("name") for q in probes if isinstance(q, dict) and "ssh" in q]:
            errs.append("health_probe[%d] box %r is no ssh probe of this list" % (i, p["box"]))
    return errs


def box_health_probes(user, hostname=None):
    """The declared external /healthz probes for the box THIS is running on
    (#1005) — the REMOTE_HOSTS entry that BOTH belongs to unix account ``user``
    AND names THIS box (``name`` == the first label of ``hostname``) and declares
    ``health_probes``, else ``[]``. Sibling of ``box_windows`` with ONE added
    guard: the unix account is NOT a unique box id. ``newlevel`` is shared by
    dev2 (which declares the presenter probes), dev1 (appended at controller
    cutover) and spinbike-vps, and EVERY managed box runs the api-watchdog — so a
    by-``user``-only match would hand dev2's probes to dev1/spinbike, double-
    alerting the owner on a PP outage (PP is tailscale-reachable from dev1) and
    issuing needless 5-min prod GETs from boxes that were never meant to probe.
    Scoping by HOSTNAME closes that: dev2's entry ``name`` is ``dev2`` and its OS
    hostname is ``dev2``, so only dev2 matches; dev1/spinbike get ``[]``. This
    does NOT reintroduce the hostname-identity the fleet rejects for the SUBDEV
    box (whose N stream users share ONE hostname): those are DIFFERENT unix users
    and never reach a ``newlevel`` entry — the hostname here only disambiguates
    the distinct-hostname workstations that genuinely share the ``newlevel``
    account. ``hostname`` is injectable for tests; when None it is resolved
    lazily via ``socket.gethostname()`` (a lazy stdlib call inside the accessor,
    NOT a module-top import — the leaf keeps its zero-top-import purity, the same
    pattern ``airuleset._current_user`` uses for ``os``/``pwd``). Fail direction:
    an unresolvable/empty hostname scopes to ``[]`` (no probe rather than a
    wrong-box probe) — the supervisor's post-deploy LIVE probe on dev2 is the net
    that catches a false-negative before it is a silent outage."""
    if not user:
        return []
    if hostname is None:
        import socket
        try:
            hostname = socket.gethostname()
        except Exception:
            hostname = ""
    host_label = (hostname or "").split(".")[0]
    for remote in REMOTE_HOSTS:
        if (remote.get("user") == user
                and remote.get("name") == host_label):
            p = managed_health_probes(remote)
            if p:
                return p
    return []


# Autopilot authority profiles (issue #16, 2026-07-09). A stream's authority is a
# property of its LINUX USER (streams are separate users by construction: david1 /
# montalu1 / miva1), resolved at RUNTIME — no per-box state to lose on a home-dir
# migration (the AIRULESET_NOTIFY_OWNER loss pattern), and every push carries the
# map to every managed target. Profiles:
#   full          — merge PR to main + main green + deploy verified (default)
#   branch-merge  — own PR merged into the project INTEGRATION branch (develop),
#                   THEN the same ready-for-review hand-off comment fork-no-merge
#                   uses (#349: a merge alone does NOT close the ticket, and
#                   skipping the comment leaves it invisible to the gatekeeper's
#                   review queue); never staging/main promotion, never deploy,
#                   never closes the issue itself
#   fork-no-merge — fork branch pushed + local verification green + ready-for-review
#                   hand-off on the issue; never opens/merges a PR, never closes
#                   the issue itself (the maintainer does, at merge)
# A project CLAUDE.md marker `airuleset:authority=<profile>` can only LOWER the
# per-user default (a CAP, never a raise — airuleset#828, `_authority_decision`);
# `full` is granted ONLY via the registries below. Only the user adds markers.
AUTHORITY_PROFILES = ("full", "branch-merge", "fork-no-merge")
AUTHORITY_BY_USER = {
    # marek — DEV STREAM cancelled (#882, odoo-erp#6257) but webterm OBSERVER
    # lane survives (owner scope correction 2026-09-05). Least-privilege
    # fork-no-merge (dominika model #867): he is not a real hand-off stream,
    # so WEBTERM_OBSERVER_USERS excludes him from stream provisioning consumers.
    "marek": "fork-no-merge",
    # david (airuleset#23) was renamed to david1 (#537, 2026-08-21) — its row
    # moved to the numbered block below; the OS account `david` is gone.
    # simap (airuleset#143) was renamed to simap1 (#537, 2026-08-18) — its
    # row moved to the numbered block below; the OS account `simap` is gone.
    # montalu1..8 were removed with the montalu client (#1306, 16.11.2026);
    # their old `stream:` labels stay out of the core via
    # RETIRED_STREAM_LABELS below.
    # miva1 (airuleset#300, 2026-08-07): activated phase-1 isolated (fork-no-merge).
    # PROMOTED to branch-merge (airuleset#821, 2026-09-01): odoo-erp CLAUDE.md
    # phase-2 (#3244, 2026-08-14) made miva1 a full write stream "in the montalu
    # mould" -- it pushes miva1/<topic> directly, opens+merges its own PR into
    # develop, then the ready-for-review hand-off ("branch-merge authority (like
    # montalu)", odoo-erp CLAUDE.md). odoo-erp states this in PROSE, not the
    # <!-- airuleset:authority=... --> HTML-comment marker (and MUST stay
    # marker-free: it is a MULTI-STREAM repo where a project marker would beat the
    # table for EVERY user and DOWNGRADE the gatekeeper's `full`), so this per-user
    # table row is the effective source. The stale fork-no-merge value armed the
    # wrong (never-open/merge-a-PR) /goal template on 2026-09-01. miva1 is an
    # odoo-erp-only single-client (MIVA) stream, so a per-USER branch-merge default
    # is correct even though the table is per-user, not per-repo.
    "miva1": "branch-merge",
    # david2/david3/david4 (airuleset#326, 2026-08-08): three MORE clones of
    # the david external-developer fork stream (additional capacity for the
    # same slovnormal odoo developer) -- same authority as david1 (the renamed
    # base david, #537).
    "david2": "fork-no-merge",
    "david3": "fork-no-merge",
    "david4": "fork-no-merge",
    # david5-david8 (#1341): four more clones of the same family.
    "david5": "fork-no-merge",
    "david6": "fork-no-merge",
    "david7": "fork-no-merge",
    "david8": "fork-no-merge",
    # david1/simap1 (#537): the NUMBERED names for the base-stream rename
    # (owner directive on #532 — david->david1, simap->simap1; marek was
    # un-renamed but is now decommissioned #882). Both renames are LIVE
    # (simap1 2026-08-18, david1 2026-08-21) — each runs as the new OS account,
    # so every base row above is gone. Each keeps its base's authority profile.
    # STREAM_RENAME_ALIASES (below) is KEPT so old `stream:<base>` tickets still
    # resolve via `_stream_rename_equivalents`, in BOTH directions, until no
    # open `stream:<base>` ticket remains.
    "david1": "fork-no-merge",
    "simap1": "fork-no-merge",
    # dominika (airuleset#867, 2026-09-04): a webterm OBSERVER, NOT a dev stream —
    # she works no tickets, merges/deploys/closes nothing. But
    # `test_every_remote_hosts_user_is_classified` requires every REMOTE_HOSTS user
    # to sit in EXACTLY ONE registry: FULL_AUTHORITY_USERS (merge-to-main + deploy +
    # close) is WRONG for an observer, so she goes here with the LEAST-privilege
    # reduced profile `fork-no-merge` (the safe fail-direction — never full). She is
    # not a real hand-off stream, so the `_own_handoff_label`/`_ticket_is_stream_
    # labeled` "AUTHORITY_BY_USER == is-a-stream" consumers may see her as a stream
    # — harmless, because she never authors/works a ticket, so those paths never
    # fire for her; and `fork-no-merge` (not `full`) keeps this row consistent with
    # the "no `full` value in AUTHORITY_BY_USER" invariant
    # (test_authority_profiles.py). She gets NO full-authority/maintainer skills
    # (not in FULL_AUTHORITY_USERS/MAINTAINER_USERS) and NO dev-stream extras (not
    # in SKILLS_EXTRA_BY_USER) — skill_names_for_user gates all of those.
    "dominika": "fork-no-merge",
}


# Explicit FULL-authority account allow-list (airuleset#827, 2026-09-02). The
# unix accounts that legitimately resolve `full` (merge to main + deploy + close
# issues) and are DELIBERATELY NOT in AUTHORITY_BY_USER above — that table is the
# REDUCED-authority sub-dev stream registry, and two consumers key on membership
# as "is a sub-dev stream" WITHOUT a profile filter (`_own_handoff_label`,
# `_ticket_is_stream_labeled`), so a `full` account there would misclassify the
# maintainer/gatekeeper boxes as streams everywhere downstream. This mirrors the
# `SSH_ATTACH_EXTRA_USERS` idiom (#562/#563) for exactly that non-stream-account
# class. Members (every REMOTE_HOSTS `user` not in AUTHORITY_BY_USER, all
# documented/intended full): `newlevel` = dev1/dev2 maintainer + spinbike-vps;
# `gatekeeper` = gk box; `admin` + `stepan` = the owner's own trusted forestshop-dev
# box (cli_fleet REMOTE_HOSTS: "the owner's own trusted box, not an external
# sub-dev stream"). Before #827 these relied on the fail-OPEN `full` default in
# `_authority_decision`; that default now fails SAFE to `fork-no-merge`, so the
# legitimate full accounts MUST be enumerated here or they regress.
#
# HAND-MAINTAINED, never derived (e.g. "REMOTE_HOSTS users minus
# AUTHORITY_BY_USER") — a derived full-set would re-open the fail-open bug: a
# future REDUCED stream added to REMOTE_HOSTS but forgotten in AUTHORITY_BY_USER
# would auto-classify `full`. Kept DISJOINT from AUTHORITY_BY_USER
# (`test_full_authority_users_disjoint_from_stream_table`); a genuinely-unknown
# user (in neither registry) fails SAFE to `fork-no-merge`. Every REMOTE_HOSTS
# user must appear in one registry or the other
# (`test_every_remote_hosts_user_is_classified`) — a new provisioned box that is
# neither is a RED test, forcing an explicit decision, never a silent grant.
# ONE unmapped->full path survives, narrow and deliberate: the GITHUB-HOSTED CI
# runner (`_is_github_ci_runner`: unix `runner` OR uid 0 — a container job — AND
# GITHUB_ACTIONS AND RUNNER_ENVIRONMENT=github-hosted, airuleset#839) — a
# legitimate full context for THIS repo's own CI, un-spoofable by a stream
# (uid-derived pw_name; a stream can never be uid 0; no fleet box has a `runner`
# account) and gated off a self-hosted runner. A project CLAUDE.md
# `authority=full` marker does NOT elevate an unmapped user: airuleset#828 (owner
# decision A) made the marker a CAP that can only LOWER, never raise. Everything
# ELSE in neither registry still fails SAFE to `fork-no-merge`.
# `airuleset` = the controller/control-plane account (#870 F3 commit B): the box
# that authors and gates every push post-cutover — the same maintainer class as
# `gatekeeper`, deliberately NOT in AUTHORITY_BY_USER (a stream-registry row
# would misclassify the controller as a sub-dev stream downstream).
# #1432: sn-patrik/sn-david are FULL, not streams: a project account may not be a stream key (stream provisioning).
FULL_AUTHORITY_USERS = frozenset(
    {"newlevel", "gatekeeper", "admin", "stepan", "airuleset", "claudy",
     "fohmixer", "varos", "mediabox", "wall-bridge", "songplayer",
     "dstack", "dasio", "iemmixer", "dcontroller", "dsync", "intercom", "obs", "shading", "vstack", "nlch-finances", "tuke", "mikrotik-pz", "devbridge", "fleet-backup", "companion-updater", "restreamer", "wall-songs", "bazos", "mikrotik-nlm", "pz-server", "sn-patrik", "sn-david", "akcie", "remoteos-mcp", "blinderkitten", "tally", "eft5000", "autofocus", "dfb", "vswitcher", "nlvpn", "resolume", "nstack", "smixer", "astack", "wstack", "content-creator", "streamer"})


# Webterm OBSERVER accounts (airuleset#867). An account that exists ONLY to run a
# webterm gateway (maybe_setup_webterm) and VIEW other streams, never to run a
# Claude stream of its own. It MUST still be classified
# (test_every_remote_hosts_user_is_classified), and full is wrong for an observer,
# so it sits in AUTHORITY_BY_USER at fork-no-merge — but AUTHORITY_BY_USER
# membership ALSO means "is a reduced sub-dev stream" to install/push-time
# provisioning consumers: ensure_stream_tmux_session (types `claude` into an
# auto-created tmux session — an unwanted Claude session burning tokens on a viewer
# account), report_stream_dev_env (dev-env/TODO-PROVISIONING gap noise),
# provision_subdev_soniox_key (writes ~/.soniox.env — a needless credential
# footprint), is_single_session_box_user (ssh-auto-attach + per-window naming), and
# _REDUCED_STREAM_USERS (bounce/gkreq cross-stream sweeps). An observer wants NONE
# of those — only the webterm gateway. This HAND-MAINTAINED set (never derived) is
# the ONE exclusion those consumers honour. Kept a strict SUBSET of
# AUTHORITY_BY_USER (test-locked): an observer is a classified reduced account
# MINUS stream provisioning, not a third authority tier — resolve_authority still
# returns its fork-no-merge (harmless: an observer authors/works no ticket).
WEBTERM_OBSERVER_USERS = frozenset({"dominika", "marek"})


# Webterm-ONLY accounts (#869, owner directive 2026-09-04): these users access
# their streams EXCLUSIVELY via the webterm gateway (david.newlevel.media;
# dominika's lane was retired, #1426) — no personal SSH key, no password login.  Direct
# SSH is a fallback for the owner (zbynek) ONLY (#882: marek decommissioned).
#
# DISTINCT from WEBTERM_OBSERVER_USERS: observer = provisioning PROFILE
# (no Claude stream — dominika, her lane retired #1426); webterm-only = SSH ACCESS POLICY
# (no personal key / password — david1-4 are full streams yet webterm-only;
# dominika is in both).
#
# Managed by cli_webterm_only.py: authorized_keys rendered exactly (foreign
# keys quarantined), sshd Match drop-in disables password auth.
# Test-locked: subset of subdev REMOTE_HOSTS users.
WEBTERM_ONLY_USERS = frozenset({
    "david1", "david2", "david3", "david4", "dominika",
    "david5", "david6", "david7", "david8",   # #1341
})


def is_webterm_observer(user):
    """True iff `user` is a webterm OBSERVER account (#867) — provisioned with a
    webterm gateway only, excluded from every stream-provisioning side effect of
    AUTHORITY_BY_USER membership. See WEBTERM_OBSERVER_USERS for the full rationale."""
    return user in WEBTERM_OBSERVER_USERS


def _github_ci_runner_source(user):
    """The `--explain` `source` string IF this process is the GITHUB-HOSTED CI
    runner for airuleset's own CI, else None (airuleset#839). Named DISTINCTLY
    per arm so the printed decision log stays consistent with the resolved
    profile: `ci-runner (GitHub-hosted, container)` when the uid-0 CONTAINER arm
    matched, `ci-runner (GitHub-hosted)` for the `runner` arm.

    The runner is in neither authority registry, so #827's fail-safe resolves it
    `fork-no-merge`, which broke ~33 tests that shell out to the FULL-authority-
    gated `core-quals` / `tickets-status --refresh` / run-card backlog count (all
    of which silently assumed the box was full). The hosted runner IS a
    legitimate full-authority context for THIS repo's OWN CI.

    Recognition needs BOTH hosted-CI env conjuncts (`GITHUB_ACTIONS=true` AND
    `RUNNER_ENVIRONMENT=github-hosted`) PLUS an UNSPOOFABLE identity signal —
    either the unix account `runner` OR uid 0 (`root`). Two identity arms because
    the `gate` job runs its pytest step INSIDE a `container: python:3.12`, where
    the process is uid 0 / `pw_name = root`, NEVER `runner` (attempt 1's
    `pw_name == "runner"`-only recognition never fired on CI). Both are
    un-spoofable by a stream: a stream can never be uid 0 (that needs root), and
    no fleet box has a `runner` unix user (creating one needs root) — a stream
    controls its env and its repo files, NEVER its uid. Root on a fleet box is
    already all-powerful, so recognising it under the hosted-CI env grants
    nothing new; and a plain root shell WITHOUT the env stays `fork-no-merge`
    (root is in NO registry).

    The conjunction is load-bearing and un-spoofable in EVERY direction: an
    identity signal WITHOUT `GITHUB_ACTIONS`/`RUNNER_ENVIRONMENT` stays reduced (a
    real `runner`/`root` box — #827 preserved, constraint 4); the env WITHOUT
    `runner`/uid-0 elevates nobody (a stream setting the env vars can never make
    its uid 0 or its pw_name `runner`); and `RUNNER_ENVIRONMENT == "github-hosted"`
    distinguishes the GitHub-HOSTED runner from a SELF-HOSTED actions runner (the
    runner app sets it `github-hosted`/`self-hosted`), so a self-hosted runner
    provisioned under a `runner` unix account — the one non-stream actor that
    could carry that pw_name (owner misconfig, needs root) — is NOT elevated.
    Fail-safe: were GitHub ever to drop `RUNNER_ENVIRONMENT`, airuleset's own CI
    would go visibly RED (a stream can never reach full by it), never
    silently-full. `user` is the already-resolved `_current_user()` pw_name — an
    env-spoofable `getpass.getuser()` would defeat the whole point, so this MUST
    be fed the hardened identity.

    Fork-PR CI resolving `full` is harmless: the profile only unblocks CLI
    *behavior*; all real power lives in credentials the hosted runner does not
    hold.

    INVARIANT (airuleset#839): neither `runner` nor `root` may ever appear in
    `AUTHORITY_BY_USER` or `FULL_AUTHORITY_USERS` (lock-tested), so this predicate
    is the ONLY path that recognises them — a self-hosted `runner`, or a plain
    root shell, stays reduced by the `github-hosted` / env terms above.
    """
    import os
    if (os.environ.get("GITHUB_ACTIONS") != "true"
            or os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted"):
        return None
    # uid-0 CONTAINER arm checked FIRST so a container job (the real CI shape)
    # is named as such; a hosted runner outside a container (uid != 0) is named
    # by the `runner` arm. The container arm requires BOTH the real uid to be 0
    # AND the RESOLVED identity to be `root` (`user`, the hardened
    # `_current_user()` pw_name). In the real container both hold together
    # (`pwd.getpwuid(0).pw_name == "root"`), so it fires; and keying on the
    # resolved identity — exactly as the `runner` arm does — means a test (or
    # any process) whose `_current_user()` is patched/derived to a NON-root
    # value never trips this arm merely because it happens to run as uid 0
    # (e.g. the CI container itself running the hermetic suite). Without the
    # `user == "root"` half, the ambient uid-0 would elevate EVERY
    # authority-resolving test on CI to `full`, breaking the ones that assert a
    # reduced result while patching only `_current_user` (found by running the
    # hermetic subset in the real `python:3.12` container as root, airuleset#839
    # attempt 2). Still un-spoofable: a stream can never be uid 0 AND can never
    # carry the `root` pw_name.
    if os.getuid() == 0 and user == "root":
        return "ci-runner (GitHub-hosted, container)"
    if user == "runner":
        return "ci-runner (GitHub-hosted)"
    return None


def _is_github_ci_runner(user) -> bool:
    """True when THIS process is the GITHUB-HOSTED CI runner for airuleset's own
    CI (airuleset#839). Thin bool over `_github_ci_runner_source` — the ONE
    definition point of the recognition — so `_authority_decision`'s hot-path
    check and its `--explain` `map_val` annotation can never disagree with the
    named source.
    """
    return _github_ci_runner_source(user) is not None


# Base-stream rename map (#537): old base name -> new numbered name. The SINGLE
# explicit source of truth for the in-progress rename, so `cli_quals`'
# `_stream_rename_equivalents()` (the alias primitive that `_slice_quals` and
# `_ticket_is_stream_labeled` both consume) has one table to read, never a
# scattered set of literals. `marek` was deliberately absent (un-renamed) and
# is now decommissioned (#882). Read via `airuleset.STREAM_RENAME_ALIASES` (the facade
# re-export), NEVER `cli_fleet.STREAM_RENAME_ALIASES` directly, so a
# `patch.object(airuleset, "STREAM_RENAME_ALIASES", ...)` in a test is honoured
# (the same L-E rule AUTHORITY_BY_USER above follows).
STREAM_RENAME_ALIASES = {"david": "david1", "simap": "simap1"}

# Retired streams (#1306): a stream whose accounts are gone but whose
# `stream:<name>` labels still sit on open tickets of another repo (the
# montalu client left 11.11.2026; odoo-erp still holds its tickets, that
# repo's call). These labels stay OUT of the full-authority core exactly as
# while the accounts existed (`cli_quals._core_search_excl`,
# `_ticket_is_stream_labeled`), so removing the accounts moves no ticket
# into the gatekeeper's counts. Read via the `airuleset` facade (L-E rule).
RETIRED_STREAM_LABELS = frozenset(
    ["montalu"] + ["montalu%d" % i for i in range(1, 9)])


# --- #775: shared-stream resource-guard apply targets ----------------------
# The box(es) that run N isolated reduced-authority Claude stream users
# (`AUTHORITY_BY_USER`) and therefore need per-user systemd cgroup ceilings so a
# single stream can never OOM-collapse the whole box (subdev incident
# 2026-08-31). DATA-ONLY, like REMOTE_HOSTS above.
#
# `admin_user`/`identity` = the ROOT apply path: stream accounts are sudo-less,
# so the guardrail drop-ins (which live in /etc/systemd/system) can only be
# installed over `ssh root@<host>` — a DIFFERENT connection from the per-user
# deploy loop. The identity is the SAME pinned operator key the gatekeeper VPS
# uses; the dev1→root@subdev authorization for it is a one-time GATEKEEPER-ACTION
# bootstrap (until it lands, `provision_shared_stream_guards` is a fail-loud
# no-op and the `watchdog.resource_guard` verify job is the backstop).
#
# `host` is subdev's TAILSCALE IP (the same 100.118.174.27 the montalu*/david*/
# simap1/miva1 REMOTE_HOSTS entries above all share) — stable across LAN
# switches (#1). Every reduced-authority stream in AUTHORITY_BY_USER lives on
# THIS box, so this single entry covers the whole shared-stream fleet;
# `tests/test_resource_guards.py` drift-locks that (a new shared-stream host
# cannot be added to REMOTE_HOSTS without a matching guard entry here).
SHARED_STREAM_GUARD_HOSTS = [
    {"name": "subdev", "host": "100.118.174.27", "admin_user": "root",
     "identity": "~/.secrets/gatekeeper_access_ed25519"},
]


# --- #841: disk-guard ROOT/system-level apply targets ----------------------
# Boxes whose root-owned classes (btmp/wtmp/auth.log, system journal, apt
# cache, other users' /tmp) no per-USER watchdog can reach (#834 root cause).
# DELIBERATELY SEPARATE from SHARED_STREAM_GUARD_HOSTS (that list would apply
# the #775 cgroup drop-ins to gk). `admin_user:root` = root-ssh apply (stream
# accounts are sudo-less). #1223: the workstations are reached as `newlevel`
# with `sudo -n` (`sudo`), journal cap 2G, and get no #895 drain (`drain` False,
# owner ROZHODNUTÉ 14.10.2026 on #1223: its rung (d) deletes a *.tgz under /home)
# but the NARROW #1456 /tmp scratch rung (`tmp_scratch`, cli_disk_guard_tmp_scratch).
# `host` is each box's TAILSCALE IP (stable across LAN switches, #1).
DISK_GUARD_ROOT_HOSTS = [
    {"name": "dev1", "host": "100.104.8.125", "admin_user": "newlevel",
     "sudo": True, "drain": False, "journal_max": "2G", "tmp_scratch": True, "memory_guard": True,
     "syslog_quiet": True, "cargo_jobs": 6, "identity": "~/.secrets/airuleset_push_ed25519"},
    {"name": "dev2", "host": "100.82.64.27", "admin_user": "newlevel",
     "sudo": True, "drain": False, "journal_max": "2G", "tmp_scratch": True, "memory_guard": 75, "memory_swap": "8G",
     "syslog_quiet": True, "cargo_jobs": 3, "identity": "~/.secrets/airuleset_push_ed25519"},
    {"name": "subdev", "host": "100.118.174.27", "admin_user": "root",
     "identity": "~/.secrets/gatekeeper_access_ed25519"},
    {"name": "gatekeeper", "host": "100.90.94.41", "admin_user": "root",
     "identity": "~/.secrets/gatekeeper_access_ed25519"},
]

# #982: owner break-glass SSH access to the controller — specific device IPs
# whitelisted in fail2ban on the controller ONLY (the `60-airuleset-owner-
# ignoreip.conf` drop-in, higher priority than the fleet-wide
# `50-airuleset-hardening.conf`). NEVER the whole 100.64.0.0/10 CGNAT range —
# that covers every tailscale node, which is too broad for a break-glass path
# (the fleet-wide hardening already carries the CGNAT range for the recidive
# jail, but the owner ignoreip is deliberately narrow).
OWNER_BREAK_GLASS_IPS = ("100.118.105.43",)  # zbynek-nb tailscale

# #982: owner break-glass public keys whose presence on the controller's
# `~airuleset/.ssh/authorized_keys` is ASSERTED by install + status. PUBLIC
# key material only (safe to commit), matched by the base64 blob — same
# convention as cli_owner_keys.OWNER_PUBKEYS. Each entry is a full
# authorized_keys line (`<type> <base64> <comment>`).
OWNER_BREAK_GLASS_KEYS = (
    "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIDXysBDPzwyPUO"
    "+7hs4u0P/0Ef0kx4MEd+uenFPTjgnk zbynek-windows",
)
