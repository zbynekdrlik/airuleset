"""airuleset webterm PROFILES (#612) — doména → (session set + auth realm).

Rozširuje JEDNONÁJOMNÚ webterm mašinériu (#555/#584/#586) o per-developer
profily. Doména sa mapuje na (session set + auth realm):

  * ``owner`` — dev1, zbynek.newlevel.media, CELÝ fleet inventár, login
    ``zbynek``. Session set je byte-identický s pred-#612 správaním. EXPONOVANIE
    brány sa mení (#635, owner ROZHODNUTÉ 2026-08-22): owner prechádza z
    tailnet-only na Cloudflare Access (email OTP, ako David), gated cez
    ``OWNER_GATEWAY_ACCESS_MODE`` v cli_webterm.py — session set + login sa
    nemenia, mení sa len front (cloudflared tunel + Access namiesto tailnet+hesla).
  * ``david`` — subdev, VEREJNÝ HTTPS front (david.newlevel.media, Cloudflare),
    session set = david1..8 (subdev) + codex-bridge (dev2), login ``david``.
  * ``marek`` — subdev (marek účet), VEREJNÝ HTTPS front (marek.newlevel.media,
    Cloudflare). Session set (#1457, owner 8.12.2026) = ODVODENÝ z ownerovho
    (``DASHBOARD_DERIVED_FROM``): všetky ownerove taby (dev1/dev2 v jeho
    `marek` tmux skupine) + jeho forestshop VPS (admin@forestshop-dev) — ssh
    entries VŽDY cez dedikovaný
    ``WEBTERM_MAREK_IDENTITY`` kľúč, nikdy gatekeeper kľúč, nikdy sshpass vetva.

Bezpečnostné invarianty (celé v tomto leaf + connect allowliste v cli_webterm):
  1. Davidov inventár = { david1..8, codex-bridge } IBA. Jeho ttyd child dostane
     TENTO inventár cez ``WEBTERM_INVENTORY`` env premennú, ktorú launcher
     EXPORTUJE — NIE cez klientsky argv flag (ttyd ``-a`` pridáva klientom
     kontrolované ``?arg=`` hodnoty do argv, takže argv ``--inventory`` by bol
     injectovateľný; env sa cez ttyd url-args injectovať nedá — #612 review).
     Preto ``connect_main`` allowlist NIKDY nevie resolvnúť owner-fleet id
     (dev1/gk/marek/montalu…) → refused. Session set je KONFIG brány, nie
     klientská voľba.
  2. david1..8 sa dosahujú DEDIKOVANÝM kľúčom (``WEBTERM_DAVID_IDENTITY``)
     authorized VÝHRADNE na david1-8 — NIKDY fleet gatekeeper kľúč (ten dosiahne
     marek/montalu/simap/miva). Server-side reprezentácia Davidovho vlastného
     4-účtového setu; nerozširuje jeho dosah (na svoje 4 účty sa dostane už dnes).
  3. codex-bridge tab ZRKADLÍ Davidov EXISTUJÚCI dev2 prístup (owner ruling
     2026-08-21): presne ``newlevel@dev2`` cez ``~/.ssh/id_ed25519`` (david1-ov
     vlastný kľúč, frontline #4253), existujúci tmux group ``david``. ŽIADNY
     dedikovaný účet, ŽIADNY nový kľúč, ŽIADNA forced-command — trvalá izolácia
     (dedikovaný obmedzený dev2 účet) je owner-DEFERRED (viď telo #612), aplikuje
     sa keď owner dočasnú akceptáciu ukončí.
  4. Brána beží ako ``david1`` na subdev, takže ``~/.ssh/id_ed25519`` JE reálny
     david1 dev2 kľúč — mirror, nie eskalácia.

Deliberately stdlib-only (``re``/``os``), zero ``import airuleset`` / žiadny iný
airuleset modul — leaf ako ``cli_aliases.py``, drží connect cestu ľahkú.
"""
import copy

OWNER = "owner"
DAVID = "david"
MAREK = "marek"
PATRIK = "patrik"   # #1432
DOMINIKA = "dominika"   # #1553
ALEX = "alex"   # #1583
STEPAN = "stepan"   # #1638

# --------------------------------------------------------------------------- #
# Box -> profile mapping (provisioning selects the profile by hostname + the
# install ACCOUNT). subdev hosts MORE THAN ONE per-developer gateway (david as
# david1, marek as marek), so the account disambiguates which one this install
# provisions.
# --------------------------------------------------------------------------- #

# #870 F4a D2: which box HOSTS each human's lane. Flipped one human at a time
# during F4c migration (dominika -> marek -> david -> zbynek LAST; the dominika
# and timo lanes were retired by the owner, #1426). A post-F4
# push reads this table on BOTH the controller AND dev1, so a retired lane is
# never re-installed. Values: "controller" or "subdev" (or "dev1" pre-cutover).
LANE_HOST = {
    "zbynek": "controller",     # F4c step 4: flipped from "dev1" (LAST)
    "david": "controller",      # F4c step 3: flipped from "subdev"
    "marek": "controller",      # F4c step 2: flipped from "subdev"
    "patrik": "controller",     # #1432: born on the controller (never subdev)
    "dominika": "controller",   # #1553: a new lane, not the one #1426 retired
    "alex": "controller",       # #1583
    "stepan": "controller",     # #1638
}


def profile_for_host(nodename, account=None):
    """Which webterm profile a box provisions, by its ``os.uname().nodename`` and
    the install ``account`` (``_whoami()``): dev1 -> owner (the single gateway,
    unchanged, account-independent); subdev -> marek when the install runs as the
    ``marek`` account, else david (its own account david1, and the safe default —
    each provisioner ALSO prereq-gates on its own account, so a non-matching
    account is a no-op there anyway). Any other box -> None (webterm is not a
    service there). ``account`` defaults to None so the pre-#612-scope-add call
    ``profile_for_host(nodename)`` is byte-identical (subdev -> david).

    subdev is a MULTI-developer box (#612 marek scope-add 2026-08-24): david and
    marek each run their OWN gateway as their OWN unix account, so the security
    boundary is per-account (a separate scoped inventory + Access realm + tunnel
    each). The hostnames are the fleet's real, stable node names
    (machine-identities: dev1/dev2/subdev == hostname == MagicDNS)."""
    if nodename == "dev1":
        # #870 F4a-live Y5: when LANE_HOST["zbynek"] moves off dev1 (to
        # "controller"), dev1 stops reinstalling the old owner gateway.
        if LANE_HOST.get("zbynek") != "dev1":
            return None
        return OWNER
    if nodename == "subdev":
        # #870 F4c: gate each lane on LANE_HOST — when a human's lane moves
        # to "controller", subdev stops reinstalling it (the dev1/zbynek Y5
        # pattern applied to subdev lanes).
        if account == MAREK_GATEWAY_USER:
            if LANE_HOST.get("marek") != "subdev":
                return None
            return MAREK
        # david is the default for non-marek accounts
        if LANE_HOST.get("david") != "subdev":
            return None
        return DAVID
    return None


def profile_for_host_set(box_class, account=None):
    """#870 F4a D2: which lane SET a box provisions. Returns a frozenset of
    profile constants.

    Controller (box-class 'controller', user 'airuleset'): EVERY lane.
    dev1: owner only (via LANE_HOST — only lanes hosted on dev1).
    subdev: the lane for the current account (via LANE_HOST — only lanes
    hosted on subdev).
    Other: empty set.

    Both dev1 and controller branches read LANE_HOST, so a post-F4 push
    that flips a human from subdev to controller cannot re-install a retired
    lane on the old host."""
    _HUMAN_TO_PROFILE = {
        "zbynek": OWNER, "david": DAVID, "marek": MAREK, "patrik": PATRIK,
        "dominika": DOMINIKA, "alex": ALEX, "stepan": STEPAN,
    }
    if box_class == "controller":
        return frozenset(_HUMAN_TO_PROFILE.values())
    # Non-controller: return the profiles whose LANE_HOST matches this box
    hosted = set()
    nodename = box_class  # for non-controller, box_class == nodename
    for human, host_box in LANE_HOST.items():
        if host_box == nodename:
            profile = _HUMAN_TO_PROFILE.get(human)
            if profile is not None:
                # On subdev, also check account match
                if nodename == "subdev":
                    if human == "marek" and account != MAREK_GATEWAY_USER:
                        continue
                    if human == "david" and account not in (None, DAVID_GATEWAY_USER):
                        # david is the default for non-marek accounts
                        continue
                hosted.add(profile)
    return frozenset(hosted)


# --------------------------------------------------------------------------- #
# david profile — session set + connect shapes.
# --------------------------------------------------------------------------- #

# The david gateway runs as this account on subdev, so ``~/.ssh/id_ed25519``
# resolves to david1's REAL dev2 key — the codex-bridge tab then mirrors his
# existing access with zero new authorization (owner ruling 2026-08-21).
DAVID_GATEWAY_USER = "david1"

# Dedicated key for the david1-8 tabs, authorized ONLY on david1-8. NEVER the
# fleet gatekeeper key (`~/.secrets/gatekeeper_access_ed25519`), which reaches
# marek/montalu/simap/miva — that would be a cross-stream escalation. Its pubkey
# distribution to david1-8 authorized_keys is needs-owner-action.
WEBTERM_DAVID_IDENTITY = "~/.secrets/webterm_david_ed25519"

# david1-8 are local unix accounts on the subdev gateway box; the gateway ssh's
# them over loopback with the dedicated key (uniform for all four, so the
# gateway user is irrelevant to correctness — it only needs the private key).
SUBDEV_LOCAL = "127.0.0.1"

# #870 F4c: when a lane runs on the CONTROLLER (not on subdev), its subdev-
# targeted inventory entries must ssh the subdev box over the tailnet, not
# loopback. Duplicated VERBATIM from cli_fleet.REMOTE_HOSTS subdev entries
# (this leaf imports no airuleset module — the CODEX_HOST/MAREK_DEV1_HOST
# precedent); a drift-lock test ties it to the ONE fleet source. No #680
# host_keys pin — subdev is a private tailscale address (cli_fleet line 302).
SUBDEV_TAILSCALE_HOST = "100.118.174.27"


def _subdev_target_host(human):
    """#870 F4c: the ssh host for subdev-targeted entries in ``human``'s
    inventory. When the lane runs ON subdev (``LANE_HOST[human]=="subdev"``),
    the entries use loopback (same box). When the lane runs on the CONTROLLER,
    they reach subdev over the tailnet."""
    if LANE_HOST.get(human) == "controller":
        return SUBDEV_TAILSCALE_HOST
    return SUBDEV_LOCAL
# #1341 (owner 16.11.2026): the four streams added after david4 — tabs on the
# david, zbynek and marek dashboards.
DAVID_STREAMS_5_8 = ("david5", "david6", "david7", "david8")
DAVID_ACCOUNTS = ("david1", "david2", "david3", "david4") + DAVID_STREAMS_5_8

# codex-bridge tab — David's dev2 ssh tab. Connects as newlevel@dev2 via the
# dedicated david webterm key (WEBTERM_DAVID_IDENTITY), the existing `david`
# tmux group. #870 F4c: after the lane moved to controller, the old
# ~/.ssh/id_ed25519 resolved to the airuleset account's unrestricted key —
# uniform identity via the dedicated key (#661 transitive-reach honesty).
# Go-live: the key must be authorized on newlevel@dev2 with restrict,pty,
# command="..." (the supervisor's F4c-codex go-live checklist).
CODEX_ID = "codex-bridge"
CODEX_USER = "newlevel"
CODEX_HOST = "100.82.64.27"           # dev2 tailscale IP
CODEX_PREFERRED = "david"             # the existing dev2 tmux group


def david_inventory():
    """David's SCOPED session set as webterm inventory entries (the exact shape
    ``cli_webterm.build_connect_argv`` consumes): david1..8 over loopback with
    the dedicated identity, then codex-bridge mirroring the existing dev2
    access. This — and ONLY this — is what david's ttyd is launched against, so
    it is his full connect allowlist."""
    host = _subdev_target_host("david")
    entries = []
    for user in DAVID_ACCOUNTS:
        entries.append({
            "id": user,
            "label": user,
            "kind": "stream",
            "local": False,
            "host": host,
            "user": user,
            "identity": WEBTERM_DAVID_IDENTITY,
            "preferred": user,
            # #703: David's OWN account — its tickets-status caches are his
            # tenant's, so his lane gateway's scoped collector may read them
            # (u_tenant_entries below).
            "u_tenant": True,
        })
    # #1432 (owner 4.12.): the Slovnormal business users' accounts on subdev
    entries += [subdev_project_entry(a, WEBTERM_DAVID_IDENTITY) for a in ("sn-david", "sn-patrik")]
    entries.append({
        "id": CODEX_ID,
        "label": "codex-bridge (dev2)",
        "kind": "stream",
        "local": False,
        "host": CODEX_HOST,
        "user": CODEX_USER,
        "identity": WEBTERM_DAVID_IDENTITY,
        "preferred": CODEX_PREFERRED,
        # #703: NO u_tenant — the target ACCOUNT is the OWNER's (newlevel@dev2);
        # its per-cwd tickets-status caches aggregate the OWNER's sessions, so a
        # lane U read there would be cross-tenant (#677/#684 boundary).
    })
    return entries


# --------------------------------------------------------------------------- #
# marek profile — session set (#612 scope-add 2026-08-24; #661 rework
# 2026-08-25: the owner REJECTED the single-member set as incomplete).
# --------------------------------------------------------------------------- #

# marek's gateway runs AS this account on subdev; his own primary session is a
# LOCAL tmux attach (no ssh, no key). #661 rework: the owner explicitly granted
# marek FOUR MORE tabs (montalu4, his dev1/dev2 tmux sessions, his forestshop
# VPS); #787 added a FIFTH (montalu2, mirroring montalu4); the owner request
# 2026-09-03 added two OBSERVE tabs (miva1 loopback + gatekeeper tailscale) — so
# the lane is no longer "zero ssh capability". #1457: its ssh reach is every
# ssh tab of the owner's dashboard plus forestshop (marek_inventory below),
# always via the DEDICATED marek key.
MAREK_GATEWAY_USER = "marek"

# marek's own scoped session id — first member of the owner-defined #661 tab
# policy WEBTERM_DASHBOARD_TABS["marek"] (cli_webterm.py), which the marek lane
# render consumes (LaneSpec.dashboard_human="marek").
MAREK_ID = "marek-subdev"

# Dedicated key for the marek lane's ssh tabs — the WEBTERM_DAVID_IDENTITY
# shape: authorized ONLY on the targets below (montalu2@subdev + miva1@subdev +
# montalu4@subdev over loopback, newlevel@dev1, newlevel@dev2, gatekeeper@gk over
# tailscale, admin@forestshop-dev — #787 added montalu2, the owner request
# 2026-09-03 added miva1 + gatekeeper), NEVER the fleet gatekeeper key
# (`~/.secrets/gatekeeper_access_ed25519`, which reaches every stream — a
# cross-stream escalation). A live #661 probe showed marek@subdev holds NO key
# for any of these targets, so a codex-bridge-style "mirror existing access" is
# impossible — the key + its authorized_keys distribution is a provisioning
# step (owner-action, see _MAREK_GO_LIVE in cli_webterm_marek.py); until it
# lands the ssh tabs fail VISIBLY while the local marek-subdev tab keeps
# working.
WEBTERM_MAREK_IDENTITY = "~/.secrets/webterm_marek_ed25519"

# marek's dev-box tabs ssh the boxes' tailscale IPs (subdev is on the tailnet;
# machine-identities: address by tailscale, never the drifting LAN IPs) as the
# `newlevel` account and attach the `marek` tmux session group — the SAME
# owner-group session mechanism (notify/statusbar grouping: zbynek/marek) the
# owner's own tabs use with `zbynek`, never a hardcoded session list.
MAREK_DEV1_HOST = "100.104.8.125"   # dev1 tailscale IP
MAREK_DEV2_HOST = CODEX_HOST        # dev2 tailscale IP — same box as codex-bridge

# marek's gk OBSERVE tab (owner request 2026-09-03 — "aby videl ... gk"). The
# gatekeeper box's tailscale IP, DUPLICATED verbatim from cli_fleet.py's
# `gatekeeper` REMOTE_HOSTS entry (this leaf imports no airuleset module — the
# CODEX_HOST/MAREK_DEV1_HOST precedent); a drift-lock test
# (test_webterm_marek.test_gatekeeper_host_matches_the_fleet_host) ties the copy
# to the ONE fleet source. Like dev1/dev2 it is a tailscale IP with NO #680
# host-key pin (subdev/tailnet hosts stay =no). The tab attaches the OWNER's gk
# session group (preferred=OWNER_GROUP "zbynek"), so marek OBSERVES the gk work,
# never a `marek` group on gk (gatekeeper is an owner-realm, non-stream account).
MAREK_GK_HOST = "100.90.94.41"      # gatekeeper (gk.newlevel.media) tailscale IP

# marek's forestshop VPS tab (#661 DOPLNENIE — handled like the owner's
# spinbike `sb` tab). The fleet's ONE forestshop box (cli_fleet.py): the tab
# connects as `admin`, the box's PRINCIPAL account (the forestshop-app deploy
# account; notify #572 routes the whole box to marek's realm) — NEVER `stepan`,
# StepanDK's own isolated personal account (a third person's account on
# Marek's dashboard would repeat the original #661 sin).
MAREK_FORESTSHOP_ID = "forestshop"
MAREK_FORESTSHOP_HOST = "forestshop-dev.newlevel.media"
MAREK_FORESTSHOP_USER = "admin"
# #679/#680: the box is public-DNS (no tailscale), so the connect child must
# verify its host key STRICTLY against the committed pin. Duplicated VERBATIM
# from cli_fleet.py's admin@forestshop-dev entry (this leaf imports no other
# airuleset module — the CODEX_HOST precedent); a drift-lock test
# (test_webterm_marek.test_forestshop_host_keys_match_the_fleet_pin) ties the
# copies together. PUBLIC key material, safe to commit.
MAREK_FORESTSHOP_HOST_KEYS = [
    "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIF0hQYw2+OticG0PVhzzDeJzghERkK7g+WkqpDihlbiI",
    "ecdsa-sha2-nistp256 AAAAE2VjZHNhLXNoYTItbmlzdHAyNTYAAAAIbmlzdHAyNTYAAABBBHpFPlgqeS8+KP2L9KrlVSKqezEK19l8IgdDCubJPxISCF8L4X7TO/TkOkBXoYVKPgaLyEV2rva6zlihdef4h9o=",
    "ssh-rsa AAAAB3NzaC1yc2EAAAADAQABAAABgQCM20xevli5Jj4pdx3m0lQs7m81ZMY6+b20kIwrtM1hLjbEV9JOW7G2P15zcCEeHwtkqn36BSERbkKVX9tf8aXy7TD+Wh80o70cUhh77r2janngtCGkHNWbag/Q9mvOrIos6f1BQjkMlH77g6O5Fav5ZaOADzKPlyP9EqYc++ZIrGkaoqeJUirFGVVY7OhdF5Zx2g4UUfEv92SxvAB9W6mWVabotoFdEh2qlY0iX8o7uL0vTim63E82E1dxU2QkYH6mtMimn8rU1oNfg3IM5N2ZzIar3U6XwlcQmNkNm7Xjj2Fl95F1r6s4V363b3UrnDeK+qf1EtJMv9bOILDIJgqGDU+OQBEfvA/Y9jfeaC4LxO4JeniRcgJVIH8gyPhmOUJ7/RSp/R+7394KXo1ueKv1DVZKN0V99GLmUUwHjT8Eh6tg+Ma5tOoj81jHrRyJ07qYOC34ERvfTeH6bctKmCA73wsTXTbOVq6lPL9X6w/Disnfu6EBLPFLSiwFEHbNnLk=",
]


# #1457 (owner ROZHODNUTÉ 8.12.2026, answer "1"): a human whose dashboard is
# DERIVED from another's -- the same tabs in the same order, plus the human's
# own extras. THE one statement of that decision: cli_webterm's tab policy,
# cli_webterm_only's webterm-only targets and the project accounts'
# webterm_sessions (cli_account_policy) all read this map, so a project added
# for the owner lands on Marek's dashboard with no second edit.
DASHBOARD_DERIVED_FROM = {"marek": "zbynek"}

# Marek's own tabs beyond the owner's set, appended after the owner's order.
MAREK_EXTRA_TAB_IDS = (MAREK_FORESTSHOP_ID,)

# Owner entries Marek opens in HIS OWN tmux session group (his dev-box work),
# not the owner's: the dev1/dev2 boxes (#661). Every other derived tab attaches
# the same session the owner's tab does (project accounts share one session;
# gk/spinbike are OBSERVE tabs of the owner's group).
_MAREK_OWN_GROUP_IDS = ("dev1", "dev2")


def _marek_entry(owner_entry):
    """The owner's tab as Marek's: HIS dedicated key on every ssh entry (never
    the owner key, never None -- None takes the sshpass branch), no U
    collection (the owner's david/miva tenants are not Marek's, #703; the push
    collect key is the owner's), the pin and the session otherwise unchanged."""
    e = copy.deepcopy(owner_entry)   # never share host_keys/start_dir_chain
    e["kind"] = "stream"
    e.pop("u_tenant", None)
    e.pop("collect_identity", None)
    if not e.get("local"):
        e["identity"] = WEBTERM_MAREK_IDENTITY
        if e.get("host") == _subdev_target_host("zbynek"):
            e["host"] = _subdev_target_host("marek")
    if e["id"] in _MAREK_OWN_GROUP_IDS:
        e["label"] = "%s (marek sessions)" % e["id"]
        e["preferred"] = MAREK_GATEWAY_USER
    return e


def marek_inventory():
    """marek's SCOPED OBSERVER session set (#882: the dev stream was cancelled,
    the dashboard stays). #1457: DERIVED from the owner's -- every
    ``zbynek_inventory()`` entry mapped by ``_marek_entry``, then his extras
    (forestshop). Never hand-copy an owner tab here.

    This -- and ONLY this -- is what marek's ttyd is launched against, so it is
    his full connect allowlist. Every ssh entry carries WEBTERM_MAREK_IDENTITY
    explicitly, so the connect child never takes the sshpass shared-password
    branch and never touches the owner or gatekeeper key."""
    return [_marek_entry(e) for e in zbynek_inventory()] + [{
        "id": MAREK_FORESTSHOP_ID,
        "label": "forestshop (admin@forestshop-dev)",
        "kind": "stream",
        "local": False,
        "host": MAREK_FORESTSHOP_HOST,
        "user": MAREK_FORESTSHOP_USER,
        "identity": WEBTERM_MAREK_IDENTITY,
        "host_keys": MAREK_FORESTSHOP_HOST_KEYS,   # #680 strict pin
        "preferred": MAREK_GATEWAY_USER,
        # #703: marek's realm box (notify #572 routes it to his realm),
        # principal account -- within-tenant; the U read honors the #680
        # host-key pin (cli_webterm._ssh_read_prefix).
        "u_tenant": True,
    }]


# --------------------------------------------------------------------------- #
# #1183 fohmixer@dev1 project account (#1184 policy).
# --------------------------------------------------------------------------- #

# dev1's tailscale IP, DUPLICATED from cli_fleet's `dev1` REMOTE_HOSTS entry
# (zero-import leaf); drift-locked by tests/test_webterm_fohmixer_tabs_1183.py.
FOHMIXER_HOST = "100.104.8.125"


def project_account_entry(account, host, box, project_dir, identity, kind="stream"):
    """#1183/#1220: the tab to a PROJECT account — the SAME entry for every
    human that the ONE declaration (cli_account_bootstrap
    SERVICE_ACCOUNTS[account]) grants, differing only in the human's own
    dedicated lane key. Everyone attaches the ONE shared project session named
    after the account (owner: people share the project's session). NO
    u_tenant: the project account is not any lane's own tenant (#703), and its
    forced-command key could not run the U reader anyway."""
    return {
        "id": account,
        "label": "%s (%s)" % (account, box),
        "kind": kind,
        "local": False,
        "host": host,
        "user": account,
        "identity": identity,
        "preferred": account,
        "start_dir_chain": [project_dir],
    }


def dev1_project_entry(account, identity, kind="stream"):
    """#1183/#1267: a dev1 project account tab (`devel/<account>`)."""
    return project_account_entry(account, FOHMIXER_HOST, "dev1",
                                 "devel/" + account, identity, kind)


def fohmixer_entry(identity, kind="stream"):
    """#1183: the fohmixer@dev1 project account tab."""
    return dev1_project_entry("fohmixer", identity, kind)


def varos_entry(identity, kind="stream"):
    """#1220 (owner 2026-10-09): the varos@dev1 project account tab (Varos
    East accounting), on the owner's and marek's dashboards."""
    return project_account_entry("varos", FOHMIXER_HOST, "dev1",
                                 "devel/varos/uctovnictvo", identity, kind)


# #1348/#1432: the Slovnormal project accounts on subdev. Their project dirs are
# DUPLICATED from cli_account_bootstrap.SERVICE_ACCOUNTS (zero-import leaf);
# drift-locked by tests/test_subdev_flip_1432.py.
SUBDEV_PROJECT_DIRS = {"pz-server": "devel/pz-server",
                       "sn-patrik": "devel/sn-patrik", "sn-david": "devel/sn-david"}


def subdev_project_entry(account, identity, kind="stream"):
    """#1348/#1432: a subdev project account tab, reached over the tailnet."""
    return project_account_entry(account, SUBDEV_TAILSCALE_HOST, "subdev",
                                 SUBDEV_PROJECT_DIRS[account], identity, kind)


# #1432 (owner 4.12.2026): the patrik lane on the CONTROLLER (patrik.newlevel.media,
# the shared controller tunnel). Patrik has NO unix account, key or password:
# his whole authorization is the Access allow-list. `PATRIK_GATEWAY_USER` is
# the lane/policy key only; the LANE key lives on the controller and is
# authorized on sn-patrik as a forced-command line by its bootstrap.
PATRIK_GATEWAY_USER = "patrik"
WEBTERM_PATRIK_IDENTITY = "~/.secrets/webterm_patrik_ed25519"


def patrik_inventory():
    """Patrik's SCOPED session set: ONE tab, his own sn-patrik account."""
    return [subdev_project_entry("sn-patrik", WEBTERM_PATRIK_IDENTITY)]


# #1553 (owner 24.12.2026): Dominika sees ONE project of a shared account, presenter. Its
# Claude is a window of the owner's own tmux session on newlevel@dev2, so `window_dir` makes
# the attach show that window alone, in a tmux session of its own (cli_webterm.LINK_WINDOW_SH).
DOMINIKA_GATEWAY_USER = "dominika"
WEBTERM_DOMINIKA_IDENTITY = "~/.secrets/webterm_dominika_ed25519"
PRESENTER_DIR = "devel/presenter"
# A tmux session that only shows a window of another one -> the session the window lives in.
WINDOW_VIEWS = {DOMINIKA_GATEWAY_USER: "zbynek"}


def dominika_inventory():
    """Dominika's SCOPED session set: the presenter window, nothing else."""
    return [{
        "id": "presenter",
        "label": "presenter (dev2)",
        "kind": "stream",
        "local": False,
        "host": CODEX_HOST,
        "user": CODEX_USER,
        "identity": WEBTERM_DOMINIKA_IDENTITY,
        "preferred": DOMINIKA_GATEWAY_USER,
        "start_dir_chain": [PRESENTER_DIR + "/presenter-dev2"],
        "window_dir": PRESENTER_DIR,
        # NO u_tenant: the account is the owner's (the codex-bridge reason, #703).
    }]


# #1583 (owner 26.12.2026): Alex sees ONE project, wall-songs, which has its own account.
ALEX_GATEWAY_USER = "alex"
WEBTERM_ALEX_IDENTITY = "~/.secrets/webterm_alex_ed25519"


def alex_inventory():
    """Alex's SCOPED session set: ONE tab, the session of the wall-songs account."""
    return [dev1_project_entry("wall-songs", WEBTERM_ALEX_IDENTITY)]


# #1638 (owner 30.12.2026): Štepán sees ONE project, shading, which has its own account.
STEPAN_GATEWAY_USER = "stepan"
WEBTERM_STEPAN_IDENTITY = "~/.secrets/webterm_stepan_ed25519"


def stepan_inventory():
    """Štepán's SCOPED session set: ONE tab, the session of the shading account."""
    return [dev1_project_entry("shading", WEBTERM_STEPAN_IDENTITY)]


# #1426 the timo lane was REMOVED on the owner's order (3.12.2026: never used).
# Never re-add it without a new owner request.

# #1205 the palo lane (montalu6 only) was REMOVED on the owner's order
# (3.11.2026): access revoked, key line deleted on montalu6, Access apps
# reduced to the owner. Never re-add it without a new owner request.


# --------------------------------------------------------------------------- #
# zbynek (owner) profile — DECLARATIVE session set (#870 F4a D4).
# --------------------------------------------------------------------------- #

# Owner-dedicated ssh key for the zbynek lane on the controller, authorized on
# every target the zbynek inventory reaches. NEVER the fleet push key
# (`airuleset_push_ed25519`, which runs push commands — it is NOT a webterm tab
# key) and NEVER the old gatekeeper key. A forced-command entry on the target
# means this key can only exec tmux, never a shell.
WEBTERM_ZBYNEK_IDENTITY = "~/.secrets/webterm_zbynek_ed25519"

# #870 F4a D8 (Y4 review fix): the push key used by the U-dot collector
# (_ssh_read_prefix's collect_identity). The forced-command webterm key
# (WEBTERM_ZBYNEK_IDENTITY) can only exec tmux — it kills _U_READER_SNIPPET.
ZBYNEK_COLLECT_IDENTITY = "~/.secrets/airuleset_push_ed25519"

# Owner's own tabs — the hosts are DUPLICATED from cli_fleet / cli_webterm for
# the zero-import-leaf contract (the marek/david/dominika precedent). Drift-lock
# tests tie these to the ONE fleet source.
ZBYNEK_DEV1_HOST = "100.104.8.125"    # dev1 tailscale IP
ZBYNEK_DEV2_HOST = "100.82.64.27"     # dev2 tailscale IP
ZBYNEK_GK_HOST = "100.90.94.41"       # gatekeeper tailscale IP
ZBYNEK_SPINBIKE_HOST = "167.233.245.147"
ZBYNEK_SPINBIKE_HOST_KEYS = [
    "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIJ4gdjBncONNRHmRw+W8hNFBDkkvEORFWLBxXUWS2r7g",
    "ecdsa-sha2-nistp256 AAAAE2VjZHNhLXNoYTItbmlzdHAyNTYAAAAIbmlzdHAyNTYAAABBBOGOPIXqySpMtYUHf3LOdpOWUwhUqxQb6tPwohllTPO0jtjF7YgTw7BKT+NQlFL2QapbGET925FaO/ZIPamFFm8=",
    "ssh-rsa AAAAB3NzaC1yc2EAAAADAQABAAABgQDJdt/emE+jSbKDUgS2WBAPicPNJaVGFSPZ2svAtkfzDWxTS3duvDNR/i9S1D9Rv1VWbAzBrBFyXDZG/UmblLatzozd+DJjl7lf2/5opuW4qrtyqwNqr6rpyClo2U5xH3ftR6atZu+T4uJnAWBjasH9WLD7TvV/IU0m/627tEkwOJollYKdEz1bEVcYW697CHFROAmEehgThm8Ikio0vBPhUHG7POigquZS/ZDgJNqcaBPpeWgni0NRRcn/pmoKwEywUJx4DgKw6Okulan27Scx3K2E7luRa6xZsEbtQWTNiNOoBQM2+MyFwLxZwi3P+CiINcrYeactngnmSrwtH6tcNlGUmqHp8zF7rEZESpAlvwoErK7XjAO8ML76JuwwDmAcOXDwfUKJzWO6tNYjMeaEQOdEVNodpyesRFM2qvBAzn8FQWeoGRoBEPDAVNTpRzv6jmMgkXeB0Lu3TwqlZ3bhSn1vXdxbTXMinTNXp0lcsmLGz9g78VXCvybUj52LFYE=",
]
# #960: claudy project on the controller — same tailscale IP as the controller
# itself (SSH loopback to a different unix account). Duplicated from cli_fleet's
# REMOTE_HOSTS claudy@controller entry; drift-locked by test.
ZBYNEK_CLAUDY_HOST = "100.101.214.103"


def zbynek_inventory():
    """Owner's DECLARATIVE session set (#870 F4a D4, marek shape) — NEVER
    derived from ``_deployable_hosts()``. On the controller, an entry with
    ``identity=None`` would trigger the ``sshpass -f <password file>`` branch in
    ``_ssh_interactive_prefix`` → fail2ban ban → push outage (the design's
    RED-2). Every non-local entry carries an explicit ``identity``.

    The ``ar`` tab (``local: True``) is the controller's own tmux — the
    ``airuleset`` account's session, managed by the owner, not an ssh target.

    #870 fix: ``webterm_inventory(OWNER)`` now routes here directly,
    symmetric with ``profile_inventory(OWNER)``. The fleet-derived path
    is removed (fail-loud ValueError on unknown profile)."""
    subdev_host = _subdev_target_host("zbynek")
    return [
        {
            "id": "ar",
            "label": "airuleset (local)",
            "kind": "owner",
            "local": True,
            "host": None,
            "user": None,
            "identity": None,
            "preferred": "zbynek",
            # #961: the controller ar tab opens in devel/airuleset, not the
            # default STREAM_DEV_CWD_CHAIN (devel/odoo/odoo-erp, devel/odoo).
            "start_dir_chain": ["devel/airuleset"],
        },
        {
            # #960: claudy project — SSH to the `claudy` account on the same
            # controller box. NOT local (different unix user, needs SSH).
            # #1316: every human joins the ONE shared `claudy` session.
            "id": "claudy",
            "label": "claudy (controller)",
            "kind": "owner",
            "local": False,
            "host": ZBYNEK_CLAUDY_HOST,
            "user": "claudy",
            "identity": WEBTERM_ZBYNEK_IDENTITY,
            "preferred": "claudy",
            # #961: claudy tab opens in devel/claudy, not the default
            # STREAM_DEV_CWD_CHAIN.
            "start_dir_chain": ["devel/claudy"],
        },
        fohmixer_entry(WEBTERM_ZBYNEK_IDENTITY, kind="owner"),   # #1183
        varos_entry(WEBTERM_ZBYNEK_IDENTITY, kind="owner"),      # #1220
        *(dev1_project_entry(a, WEBTERM_ZBYNEK_IDENTITY, "owner")  # #1267, #1270
          for a in ("wall-bridge", "songplayer", "dstack", "dasio", "iemmixer", "dcontroller", "dsync", "intercom", "obs", "shading", "vstack")),
        dev1_project_entry("nlch-finances", WEBTERM_ZBYNEK_IDENTITY, "owner"),   # #1295, owner only
        dev1_project_entry("tuke", WEBTERM_ZBYNEK_IDENTITY, "owner"),   # #1296
        dev1_project_entry("mikrotik-pz", WEBTERM_ZBYNEK_IDENTITY, "owner"),   # #1310
        dev1_project_entry("devbridge", WEBTERM_ZBYNEK_IDENTITY, "owner"),   # #1320
        dev1_project_entry("fleet-backup", WEBTERM_ZBYNEK_IDENTITY, "owner"),   # #1339
        dev1_project_entry("companion-updater", WEBTERM_ZBYNEK_IDENTITY, "owner"),   # #1363
        dev1_project_entry("restreamer", WEBTERM_ZBYNEK_IDENTITY, "owner"),   # #1373
        dev1_project_entry("wall-songs", WEBTERM_ZBYNEK_IDENTITY, "owner"),   # #1390
        dev1_project_entry("bazos", WEBTERM_ZBYNEK_IDENTITY, "owner"),   # #1394
        dev1_project_entry("mikrotik-nlm", WEBTERM_ZBYNEK_IDENTITY, "owner"),   # #1401
        dev1_project_entry("akcie", WEBTERM_ZBYNEK_IDENTITY, "owner"),   # #1430
        dev1_project_entry("remoteos-mcp", WEBTERM_ZBYNEK_IDENTITY, "owner"),   # #1431
        dev1_project_entry("blinderkitten", WEBTERM_ZBYNEK_IDENTITY, "owner"),   # #1458
        dev1_project_entry("tally", WEBTERM_ZBYNEK_IDENTITY, "owner"),   # #1482 (hidden while pending)
        dev1_project_entry("autofocus", WEBTERM_ZBYNEK_IDENTITY, "owner"),   # #1495
        dev1_project_entry("dfb", WEBTERM_ZBYNEK_IDENTITY, "owner"),   # #1496
        dev1_project_entry("vswitcher", WEBTERM_ZBYNEK_IDENTITY, "owner"),   # #1508
        dev1_project_entry("nlvpn", WEBTERM_ZBYNEK_IDENTITY, "owner"),   # #1187
        dev1_project_entry("mediabox", WEBTERM_ZBYNEK_IDENTITY, "owner"),   # #1187
        dev1_project_entry("resolume", WEBTERM_ZBYNEK_IDENTITY, "owner"),   # #1187 (owner: from dev2 to dev1)
        dev1_project_entry("nstack", WEBTERM_ZBYNEK_IDENTITY, "owner"),   # #1542
        dev1_project_entry("smixer", WEBTERM_ZBYNEK_IDENTITY, "owner"),   # #1548
        dev1_project_entry("astack", WEBTERM_ZBYNEK_IDENTITY, "owner"),   # #1568
        dev1_project_entry("wstack", WEBTERM_ZBYNEK_IDENTITY, "owner"),   # #1568
        dev1_project_entry("content-creator", WEBTERM_ZBYNEK_IDENTITY, "owner"),   # #1600
        dev1_project_entry("streamer", WEBTERM_ZBYNEK_IDENTITY, "owner"),   # #1622
        dev1_project_entry("master-mixer", WEBTERM_ZBYNEK_IDENTITY, "owner"),   # #1652
        dev1_project_entry("eft5000", WEBTERM_ZBYNEK_IDENTITY, "owner"),   # #1488
        *(subdev_project_entry(a, WEBTERM_ZBYNEK_IDENTITY, "owner")   # #1348, #1432 owner 4.12.
          for a in ("pz-server", "sn-patrik", "sn-david")),
        {
            "id": "dev1",
            "label": "dev1",
            "kind": "owner",
            "local": False,
            "host": ZBYNEK_DEV1_HOST,
            "user": "newlevel",
            "identity": WEBTERM_ZBYNEK_IDENTITY,
            "preferred": "zbynek",
        },
        {
            "id": "dev2",
            "label": "dev2",
            "kind": "owner",
            "local": False,
            "host": ZBYNEK_DEV2_HOST,
            "user": "newlevel",
            "identity": WEBTERM_ZBYNEK_IDENTITY,
            "preferred": "zbynek",
        },
        {
            "id": "gatekeeper",
            "label": "gk (gatekeeper@gk)",
            "kind": "owner",
            "local": False,
            "host": ZBYNEK_GK_HOST,
            "user": "gatekeeper",
            "identity": WEBTERM_ZBYNEK_IDENTITY,
            "preferred": "zbynek",
        },
        {
            "id": "david1-subdev",
            "label": "david1@subdev",
            "kind": "stream",
            "local": False,
            "host": subdev_host,
            "user": "david1",
            "identity": WEBTERM_ZBYNEK_IDENTITY,
            "preferred": "david1",
            "u_tenant": True,
            "collect_identity": ZBYNEK_COLLECT_IDENTITY,
        },
        {
            "id": "david2-subdev",
            "label": "david2@subdev",
            "kind": "stream",
            "local": False,
            "host": subdev_host,
            "user": "david2",
            "identity": WEBTERM_ZBYNEK_IDENTITY,
            "preferred": "david2",
            "u_tenant": True,
            "collect_identity": ZBYNEK_COLLECT_IDENTITY,
        },
        {
            "id": "david3-subdev",
            "label": "david3@subdev",
            "kind": "stream",
            "local": False,
            "host": subdev_host,
            "user": "david3",
            "identity": WEBTERM_ZBYNEK_IDENTITY,
            "preferred": "david3",
            "u_tenant": True,
            "collect_identity": ZBYNEK_COLLECT_IDENTITY,
        },
        {
            "id": "david4-subdev",
            "label": "david4@subdev",
            "kind": "stream",
            "local": False,
            "host": subdev_host,
            "user": "david4",
            "identity": WEBTERM_ZBYNEK_IDENTITY,
            "preferred": "david4",
            "u_tenant": True,
            "collect_identity": ZBYNEK_COLLECT_IDENTITY,
        },
        # david5-david8 (#1341, owner 16.11.2026): the same shape as david4.
        *({
            "id": "%s-subdev" % u,
            "label": "%s@subdev" % u,
            "kind": "stream",
            "local": False,
            "host": subdev_host,
            "user": u,
            "identity": WEBTERM_ZBYNEK_IDENTITY,
            "preferred": u,
            "u_tenant": True,
            "collect_identity": ZBYNEK_COLLECT_IDENTITY,
        } for u in DAVID_STREAMS_5_8),
        {
            "id": "miva1-subdev",
            "label": "miva1@subdev",
            "kind": "stream",
            "local": False,
            "host": subdev_host,
            "user": "miva1",
            "identity": WEBTERM_ZBYNEK_IDENTITY,
            "preferred": "miva1",
            "u_tenant": True,
            "collect_identity": ZBYNEK_COLLECT_IDENTITY,
        },
        {
            "id": "spinbike-vps",
            "label": "spinbike-vps",
            "kind": "owner",
            "local": False,
            "host": ZBYNEK_SPINBIKE_HOST,
            "user": "newlevel",
            "identity": WEBTERM_ZBYNEK_IDENTITY,
            "host_keys": ZBYNEK_SPINBIKE_HOST_KEYS,
            "preferred": "zbynek",
        },
    ]


def profile_inventory(profile, fleet_inventory):
    """The session set for ``profile``: every profile routes to its declarative
    ``*_inventory()`` leaf. The ``fleet_inventory`` param is kept for backward
    compatibility but is no longer consumed for any known profile (#870 fix:
    OWNER routes to ``zbynek_inventory()``, not the fleet-derived fallback)."""
    if profile == DAVID:
        return david_inventory()
    if profile == MAREK:
        return marek_inventory()
    if profile == PATRIK:
        return patrik_inventory()
    if profile == DOMINIKA:
        return dominika_inventory()
    if profile == ALEX:
        return alex_inventory()
    if profile == STEPAN:
        return stepan_inventory()
    if profile == OWNER:
        return zbynek_inventory()
    return list(fleet_inventory)


def allowed_ids(profile, fleet_inventory):
    """The set of session ids reachable in ``profile`` — the connect allowlist.
    For ``david`` this is exactly {david1..8, codex-bridge}; the security test
    asserts NO owner-fleet id is ever a member."""
    return {e["id"] for e in profile_inventory(profile, fleet_inventory)}


def u_tenant_entries(profile):
    """#703: the per-tenant U-collection set for a LANE gateway — exactly the
    lane's own inventory entries explicitly marked ``u_tenant: True`` (an
    OPT-IN meaning: the target ACCOUNT belongs to this lane's tenant, so
    reading its ``~/.claude/tickets-status`` caches is a within-tenant read).

    Fail-closed on every axis:
      * an entry WITHOUT the field is never collected — adding a new tab does
        not silently add U collection;
      * a shared/OWNER-account target (newlevel@dev1/dev2 — marek's dev
        tabs, david's codex-bridge) never carries the field: those per-cwd
        caches aggregate the OWNER's sessions, so a lane read there would be
        cross-tenant (the #677/#684 boundary this ticket keeps intact);
      * an ssh entry WITHOUT an explicit identity is DROPPED here even if
        mis-marked, so a lane collector can never reach the
        ``_ssh_read_prefix`` sshpass shared-password branch;
      * the owner / an unknown profile yields ``[]`` (the owner's
        cross-tenant collector is the separate #677 ``--u-collect`` path,
        untouched by #703).

    The result is therefore always a SUBSET of the lane's existing connect
    allowlist (same entries, same dedicated identities, minus the
    owner-account ones) — per-tenant U collection grants a lane account ZERO
    new reach. ("Zero new reach" is w.r.t. the lane's EXISTING connect
    capability: the U read uses the same identity-vs-sshpass decision as
    ``_ssh_interactive_prefix`` — with no ``IdentitiesOnly=yes`` it may also
    offer the account's own default/agent keys, exactly as the connect path
    already does, so a lane account still reaches only what it already could.)"""
    return [e for e in profile_inventory(profile, [])
            if e.get("u_tenant") is True
            and (e.get("local") or e.get("identity"))]
