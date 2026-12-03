"""airuleset webterm — the ONE parameterized per-developer LANE provisioner (#665).

The shared render + setup skeleton is consolidated here into a single engine
driven by a per-lane :class:`LaneSpec`. (The rule-of-three was reached with david +
marek + dominika; marek was decommissioned #882, 2026-09-05.)

``cli_webterm_david.py`` and ``cli_webterm_dominika.py`` are THIN: each keeps its
per-user module-level constants (the source of truth existing tests patch) + a
``_spec()`` factory that reads them fresh + public-API wrappers that delegate to the
functions here. A future developer is a ``LaneSpec`` + a tiny thin module — a
config entry, never another copy.

This is post-#663 (v0.1.34+) only: every lane binds mode-0700 UNIX sockets in the
account's ``/run/user/<uid>`` runtime dir (NOT TCP loopback) and is fronted by a
cloudflared tunnel; auth is Cloudflare Access (email one-time-PIN) at the edge, so
the gateway runs ``--trust-access-header`` with no password/credential. The engine
REUSES the already-shared seams in cli_webterm (``access_execstart_transform``,
``render_webterm_launch_script``, ``webterm_inventory``,
``webterm_runtime_socket_abs``) and cli_webterm_tunnel (``_provision_managed_tunnel``)
rather than adding machinery — it extends the #663 "one shared source" direction to
the whole lane skeleton.

Deliberately stdlib-only (``dataclasses``); imports cli_webterm for the shared
render/template helpers. The dispatch in ``cli_webterm.maybe_setup_webterm`` imports
the thin lane modules lazily, so there is no module-level import cycle.
"""
import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import cli_webterm as w
import cli_webterm_tunnel as tun            # shared managed-tunnel render helpers (#635)
import cli_binary_installers as binstall    # #614: ttyd static-binary auto-install


# The self-contained PATH shared by every subdev lane's ttyd unit (was the
# byte-identical `_DAVID_TTYD_PATH_ENV` / `_MAREK_TTYD_PATH_ENV`). #614: the no-sudo
# ~/.local/bin user-space static ttyd is NOT on the systemd --user manager's default
# PATH, so the unit carries its own PATH and the launcher's bare `exec ttyd` resolves
# on a clean manager start WITHOUT a hand-placed .d/ drop-in. Scoped to the subdev
# lanes ONLY — the owner (dev1) unit, where ttyd is a system /usr/bin binary already
# on the manager PATH, never gets this line. `%h` is the systemd home specifier.
TTYD_PATH_ENV = (
    "# #614: self-contained PATH so the launcher's bare `exec ttyd` resolves\n"
    "# the no-sudo ~/.local/bin user-space static binary on a clean systemd\n"
    "# --user manager start (subdev has no sudo; the manager default PATH\n"
    "# excludes ~/.local/bin).\n"
    "Environment=PATH=%h/.local/bin:/usr/local/sbin:/usr/local/bin:"
    "/usr/sbin:/usr/bin:/sbin:/bin\n")


# The honesty-bar unit NOTE prepended to each rendered lane unit so a human reading
# the installed file on subdev is never misled by the shared template's
# dev1/tailscale/password wording. Was the two ~28-line near-copies
# `_DAVID_UNIT_NOTE` / `_MAREK_UNIT_NOTE` — the ticket's named drift-start site —
# now ONE renderer parameterised by the handful of per-lane differences.
_UNIT_NOTE_TEMPLATE = (
    "# NOTE (#612/#663): this is the {NU} developer gateway on SUBDEV{acct}\n"
    "# — #663 it binds a mode-0700 UNIX-domain socket in {owner} /run/user/<uid>\n"
    "# runtime dir (NOT TCP 127.0.0.1:<port>) and is fronted by {tadj} cloudflared\n"
    "# public HTTPS tunnel (service: unix:<sock>) for {host}. The 'dev1 / tailscale\n"
    "# IP' wording, the ttyd port 7682 and the 'webterm-gateway.service' name\n"
    "# inherited from the shared template below refer to the OWNER deployment — the\n"
    "# {NU} sockets are %t/webterm-{nl}-{{gateway,ttyd}}.sock and the units are\n"
    "# webterm-{nl}-*.service. {scoped}\n"
    "#\n"
    "# AUTH (#612 owner directive 2026-08-22): NO password / credential. Cloudflare\n"
    "# Access does email one-time-PIN verification at the EDGE before any request\n"
    "# reaches the tunnel; the gateway runs in --trust-access-header mode and just\n"
    "# trusts the Cf-Access-Authenticated-User-Email header Cloudflare injects.\n"
    "# The shared template's 'form login / credential / constant-time compare'\n"
    "# wording refers to the OWNER (password) deployment — it does NOT apply here.\n"
    "#\n"
    "# EXPOSURE: this gateway is PUBLIC (Cloudflare Access at the edge is the\n"
    "# boundary) AND #663 the origin is a UNIX socket in {owner} 0700 runtime dir —\n"
    "# filesystem permissions are the LOCAL account boundary, so a peer subdev\n"
    "# account cannot reach the gateway or ttyd. The template's 'tailnet-only entry\n"
    "# point' / 'bound to dev1's tailscale IP' / 'failed logins rate-limited per\n"
    "# source IP' claims are all FALSE here (behind cloudflared the gateway sees only\n"
    "# one peer, so per-real-IP brute-force protection lives on the Cloudflare\n"
    "# EDGE).\n#\n")


def render_lane_unit_note(*, name_upper, name_lower, account_suffix, runtime_owner,
                          tunnel_adjective, hostname, scoped_inventory):
    """Render the shared honesty-bar unit note for a lane. ``scoped_inventory`` is
    the lane's own scoped-set sentence (already `# `-continued if it wraps)."""
    return _UNIT_NOTE_TEMPLATE.format(
        NU=name_upper, nl=name_lower, acct=account_suffix, owner=runtime_owner,
        tadj=tunnel_adjective, host=hostname, scoped=scoped_inventory)


@dataclass
class LaneSpec:
    """Everything the shared engine needs to provision ONE per-developer lane. Pure
    data — the thin lane modules build it from their own module-level constants (so
    tests that patch those constants keep working) and pass it to the functions
    below. ``identity_key=None`` means the lane is NOT gated on an ssh key in the
    prerequisite gate — either a local-attach lane (marek's own subdev tab, no ssh
    key at all) OR an ssh-only lane that deliberately declines the gate so its
    gateway/tunnel/dashboard come up immediately and its ssh tabs degrade to a
    VISIBLE failure until the key lands (dominika, #867 — the #684 parity choice;
    prefer this for a NEW lane over david's day-1 key-gate). A non-None
    ``identity_key`` (david) DOES gate provisioning on that key.
    ``retire_credential_path=None`` means the lane never had a legacy password
    credential to retire."""
    name: str
    gateway_user: str
    profile: str
    bind: str
    ttyd_port: int
    gateway_port: int
    gateway_sock_basename: str
    ttyd_sock_basename: str
    inventory_path: Path
    dash_dir: Path
    dash_index: Path
    launch_path: Path
    ttyd_service_dest: Path
    gateway_service_dest: Path
    ttyd_service_name: str
    gateway_service_name: str
    tunnel_uuid: str
    tunnel_creds: Path
    tunnel_config: Path
    tunnel_service_dest: Path
    tunnel_service_name: str
    tunnel_hostname: str
    cloudflared_bin: str
    creds_absent_hint: str
    unit_note: str
    go_live: str
    label: str
    log_prefix: str
    identity_key: Optional[str] = None
    retire_credential_path: Optional[object] = None
    # #661 rework: a lane that declares its domain's human here has its dash
    # rendered through the owner-defined per-domain tab list
    # (cli_webterm.WEBTERM_DASHBOARD_TABS[human] -- order + exclusivity; marek).
    # None (default -- david) keeps the unfiltered render: david's scoped
    # inventory ids (david1..4/codex-bridge) differ from the policy dict's
    # fleet ids, so a filter there would render empty. VISIBILITY only -- the
    # inventory JSON (the connect allowlist) is never filtered.
    dashboard_human: Optional[str] = None
    # #870 F4a D3: collector mode — "--u-collect" (owner, fleet-wide) vs
    # "--u-lane <profile>" (per-tenant). F4a-live wires render_gateway_unit to
    # read this field instead of hardcoding --u-lane. Default None = the
    # existing "--u-lane" injection (unchanged until F4a-live).
    collector_mode: Optional[str] = None
    # #870 F4a D3: when True, this lane shares the controller's single tunnel
    # (no per-lane tunnel_uuid/creds/config/service). F4a-live wires
    # setup_service to skip setup_tunnel when this is True. Default False =
    # each lane provisions its own tunnel (unchanged until F4a-live).
    shared_tunnel: bool = False


# #1205: the ONE shape of a lane BORN on the controller for a single external
# human (timo #1183). The shared controller tunnel fronts it
# (dummy per-lane tunnel fields), no key gates it, its tab list is the
# human's own policy entry, and every path/unit name derives from the lane
# name. The roots are fixed at import, like the thin modules' constants were.
_USER_UNIT_DIR = Path.home() / ".config" / "systemd" / "user"
_CLOUDFLARED_DIR = Path.home() / ".cloudflared"
_USER_CLOUDFLARED_BIN = str(Path.home() / ".local" / "bin" / "cloudflared")
_DUMMY_TUNNEL_UUID = "00000000-0000-0000-0000-000000000000"


def controller_lane_spec(name, *, profile, gateway_user, ttyd_port, gateway_port,
                         scoped_inventory, go_live):
    """The LaneSpec of a controller-born single-human lane. Only the ports, the
    scoped-inventory unit-note text and the go-live checklist differ per lane;
    the hostname is ``<name>.newlevel.media`` (its Access app + CNAME carry the
    same name, drift-locked by each lane's tests)."""
    hostname = "%s.newlevel.media" % name
    dash_dir = w.CLAUDE_DIR / ("webterm-%s-dash" % name)
    return LaneSpec(
        name=name, gateway_user=gateway_user, profile=profile, bind="127.0.0.1",
        ttyd_port=ttyd_port, gateway_port=gateway_port,
        gateway_sock_basename="webterm-%s-gateway.sock" % name,
        ttyd_sock_basename="webterm-%s-ttyd.sock" % name,
        inventory_path=w.CLAUDE_DIR / ("webterm-%s-inventory.json" % name),
        dash_dir=dash_dir, dash_index=dash_dir / "index.html",
        launch_path=w.CLAUDE_DIR / ("airuleset-webterm-%s-ttyd.sh" % name),
        ttyd_service_dest=_USER_UNIT_DIR / ("webterm-%s-ttyd.service" % name),
        gateway_service_dest=_USER_UNIT_DIR / ("webterm-%s-gateway.service" % name),
        ttyd_service_name="webterm-%s-ttyd.service" % name,
        gateway_service_name="webterm-%s-gateway.service" % name,
        # DUMMY: shared_tunnel=True, so setup_service never provisions these.
        tunnel_uuid=_DUMMY_TUNNEL_UUID,
        tunnel_creds=_CLOUDFLARED_DIR / ("dummy-%s.json" % name),
        tunnel_config=_CLOUDFLARED_DIR / ("dummy-%s.yml" % name),
        tunnel_service_dest=_USER_UNIT_DIR / ("dummy-%s-tunnel.service" % name),
        tunnel_service_name="dummy-%s-tunnel.service" % name,
        tunnel_hostname=hostname, cloudflared_bin=_USER_CLOUDFLARED_BIN,
        creds_absent_hint="",
        unit_note=render_lane_unit_note(
            name_upper=name.upper(), name_lower=name,
            account_suffix=" (airuleset account, controller)",
            runtime_owner="airuleset's", tunnel_adjective="the SHARED controller",
            hostname=hostname, scoped_inventory=scoped_inventory),
        go_live=go_live, label="(controller %s)" % name,
        log_prefix="webterm(%s)" % name,
        identity_key=None, retire_credential_path=None,
        dashboard_human=gateway_user, shared_tunnel=True)


def render_ttyd_unit(spec):
    """#1359: a lane whose every tab is ssh never needs sudo, so its ttyd runs
    with NoNewPrivileges; a lane holding a LOCAL tab (`ar`) may start the
    account's tmux server under ttyd, and those sessions need sudo."""
    tmpl = w.WEBTERM_SERVICE_TEMPLATE.read_text(encoding="utf-8")
    local = any(e.get("local") for e in w.webterm_inventory(profile=spec.profile))
    service = TTYD_PATH_ENV + ("" if local else "NoNewPrivileges=yes\n")
    return spec.unit_note + (
        tmpl.replace("{{LAUNCH_SCRIPT}}", str(spec.launch_path))
        .replace("[Service]\n", "[Service]\n" + service)
        .replace("(dev1-only)", spec.label))


def render_gateway_unit(spec):
    """The lane gateway unit: #663 UNIX-socket bind in the account runtime dir
    (cloudflared fronts it), the lane dash, `After=` repointed to the lane ttyd unit,
    and Cloudflare-ACCESS mode instead of a password — the shared
    `access_execstart_transform` swaps the password/TCP flags for
    `--trust-access-header` + UNIX sockets FIRST (the flag substrings still carry
    their literal `{{TOKEN}}`s at that point), before the per-lane substitutions. The
    remaining `{{CRED_PATH}}` survives only in the template's password-model COMMENT,
    neutralised to n/a here.

    #703: every lane unit also carries `--u-lane <profile>` — the PER-TENANT
    U-dot data channel (the lane gateway serves its own scoped map, refreshed
    by the scoped `webterm-u-collect --lane` collector over the lane's own
    u_tenant sessions only). NEVER `--u-collect`: that owner-only cross-tenant
    flag stays exclusive to the owner unit (#677 boundary, lock-tested)."""
    tmpl = w.WEBTERM_GATEWAY_SERVICE_TEMPLATE.read_text(encoding="utf-8")
    execstart = w.access_execstart_transform(
        tmpl, spec.gateway_sock_basename, spec.ttyd_sock_basename)
    # #703: the lane-mode sibling of the owner unit's --u-collect injection
    # (same replace shape, one ExecStart occurrence in the shared template).
    # #870 F4a-live: collector_mode overrides --u-lane when set (the owner
    # lane on the controller uses --u-collect instead of --u-lane).
    if getattr(spec, "collector_mode", None) is not None:
        execstart = execstart.replace(
            "--base-path {{TTYD_BASE}}",
            "--base-path {{TTYD_BASE}} " + spec.collector_mode
            + " --inventory " + str(spec.inventory_path))
    else:
        execstart = execstart.replace(
            "--base-path {{TTYD_BASE}}",
            "--base-path {{TTYD_BASE}} --u-lane " + spec.profile
            + " --inventory " + str(spec.inventory_path))
    # #974 reopened: embed the gateway code hash so a code change triggers restart.
    import cli_webterm_reconcile as _rec
    code_hash = _rec.compute_gateway_code_hash(w.WEBTERM_GATEWAY_MODULE)
    rendered = spec.unit_note + (
        execstart
        .replace("{{BIND_IP}}", spec.bind)
        .replace("{{GATEWAY_MODULE}}", str(w.WEBTERM_GATEWAY_MODULE))
        .replace("{{GATEWAY_PORT}}", str(spec.gateway_port))
        .replace("{{DASH_INDEX}}", str(spec.dash_index))
        .replace("{{CRED_PATH}}", "n/a (Cloudflare Access — no credential)")
        .replace("{{TTYD_PORT}}", str(spec.ttyd_port))
        .replace("{{TTYD_BASE}}", w.WEBTERM_TTYD_BASE)
        .replace("webterm-ttyd.service", spec.ttyd_service_name)
        .replace("(dev1-only)", spec.label))
    return rendered.replace(
        "\n[Install]",
        "\nEnvironment=AIRULESET_GATEWAY_CODE_HASH=%s\n\n[Install]" % code_hash)


def retire_credential(cred_path, log_prefix):
    """Delete a now-dead lane password credential file (Cloudflare Access replaces
    the password, #612 owner directive — the old `secret show` channel is retired).
    Best-effort + idempotent; a missing file is the normal steady state. Returns True
    iff a file was actually removed."""
    cred = Path(str(cred_path))
    try:
        if cred.exists():
            cred.unlink()
            print("  %s: retired dead password credential %s (Cloudflare Access "
                  "replaces it)." % (log_prefix, cred), file=sys.stderr)
            return True
    except OSError as e:
        print("  %s: could not remove old credential %s (%s) — harmless, Access is "
              "the gate now." % (log_prefix, cred, e), file=sys.stderr)
    return False


def write_artifacts(spec):
    """Write the scoped inventory + dashboard + PWA assets + launcher + units, and —
    for a lane that carries a legacy password (`retire_credential_path`) — retire it.
    Pure filesystem writes (no systemd), so the render/write path is unit-testable
    without the enable/restart plumbing."""
    # #1359: a setup test whose gate passes on the controller wrote the REAL lane
    # artifacts; refuse a real-home write under pytest before any byte (#1195 rule).
    import cli_reclaim_guard
    cli_reclaim_guard.refuse_real_paths_under_pytest(
        "lane.write_artifacts", False, inventory=spec.inventory_path,
        launcher=spec.launch_path)
    w.CLAUDE_DIR.mkdir(parents=True, exist_ok=True)
    spec.dash_dir.mkdir(parents=True, exist_ok=True)
    inv = w.webterm_inventory(profile=spec.profile)
    spec.inventory_path.write_text(
        json.dumps(inv, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    # The lane gateway renders its OWN physically-scoped inventory. #661 rework:
    # a lane that declares `dashboard_human` (marek) consumes the per-domain
    # WEBTERM_DASHBOARD_TABS policy for tab ORDER + exclusivity; one without it
    # (david) renders unfiltered -- the `human` kwarg is then omitted ENTIRELY
    # (the #684 parity lock). getattr: the parity tests drive this with a
    # SimpleNamespace spec that predates the field.
    render_kwargs = {"ttyd_base": w.WEBTERM_TTYD_BASE}
    human = getattr(spec, "dashboard_human", None)
    if human is not None:
        render_kwargs["human"] = human
    # #703: every lane dashboard polls its OWN gateway's /u-status -- that
    # gateway serves the PER-TENANT scoped map (--u-lane in the unit rendered
    # below), so enabling the poll here leaks nothing cross-tenant; both lanes
    # get the U-dot POLL automatically at every deploy (#684 parity). A given
    # box shows its dot only where the scoped reader can actually run: a `local`
    # entry always (a direct cache read), an ssh entry where its dedicated key
    # runs the fixed reader snippet -- NOT under a `restrict,command="tmux ..."`
    # forced-command key (the #661 go-live shape recommended for owner-account
    # targets), which would block the BatchMode reader -> that box is omitted,
    # dot off (fail-safe direction, never a stale nonzero). Verify the live dot
    # on the real marek/david deploy where an ssh target's key shape matters.
    render_kwargs["lane_u_status"] = True
    render_kwargs["phone_read"] = True      # #1287
    spec.dash_index.write_text(
        w.render_dashboard_html(inv, **render_kwargs), encoding="utf-8")
    # The lane's own installable-PWA assets (#644 per-domain identity) next to index.
    import cli_webterm_pwa
    cli_webterm_pwa.write_pwa_assets(spec.dash_dir, spec.profile)
    if spec.retire_credential_path is not None:
        retire_credential(spec.retire_credential_path, spec.log_prefix)
    launch = w.render_webterm_launch_script(
        inventory_path=spec.inventory_path,
        ttyd_socket_basename=spec.ttyd_sock_basename)  # #663 UNIX socket
    ttyd_unit = render_ttyd_unit(spec)
    gateway_unit = render_gateway_unit(spec)
    # #736: compute BEFORE overwriting whether each unit's own config changed, so
    # setup_service restarts a lane unit ONLY on a real change. A lane ttyd
    # restart SIGKILLs its cgroup exactly like the owner's (#736 review 🟡1: the
    # subdev marek/david lanes had the same fleet-kill exposure, unconditionally
    # restarting their ttyd on every push). Returns (ttyd_changed, gateway_changed).
    ttyd_changed = (w._file_content_differs(spec.launch_path, launch)
                    or w._file_content_differs(spec.ttyd_service_dest, ttyd_unit))
    gateway_changed = w._file_content_differs(spec.gateway_service_dest, gateway_unit)
    spec.launch_path.write_text(launch, encoding="utf-8")
    os.chmod(spec.launch_path, 0o755)
    spec.ttyd_service_dest.parent.mkdir(parents=True, exist_ok=True)
    spec.ttyd_service_dest.write_text(ttyd_unit, encoding="utf-8")
    spec.gateway_service_dest.write_text(gateway_unit, encoding="utf-8")
    return ttyd_changed, gateway_changed


def _ttyd_available():
    """ttyd on subdev is a no-sudo ~/.local/bin static binary the push-driven
    non-login ssh install PATH does NOT include — so `shutil.which` alone would
    no-op the gate and the box would never re-provision (#614). Accept the explicit
    ~/.local/bin/ttyd location too (an executable file)."""
    local_ttyd = Path.home() / ".local" / "bin" / "ttyd"
    return (shutil.which("ttyd") is not None
            or (local_ttyd.is_file() and os.access(local_ttyd, os.X_OK)))


def prerequisites_ready(spec):
    """(ok, reason) — True only when this box may actually provision: running as the
    lane's gateway account with ttyd installed (and, ONLY when the spec sets a
    non-None ``identity_key``, that key present — david; a lane with
    ``identity_key=None``, incl. the ssh-only dominika lane, is NOT gated on a key,
    its ssh tabs degrade visibly until the key lands, #867). Every False is a SAFE
    no-op reason, never a failure.

    #870 F4c: on the CONTROLLER, all hosted lanes run under the ONE ``airuleset``
    account (accepted B1 residue), so ``_whoami() != spec.gateway_user`` is expected.
    The controller acceptance branch fires when box-class is ``"controller"`` AND the
    pwd user is ``"airuleset"`` (pwd-based, env-spoof-proof — #869 doctrine) AND the
    lane's human maps to ``"controller"`` in ``LANE_HOST``."""
    from cli_filedrop_watchdog import _whoami
    who = _whoami()
    if who != spec.gateway_user:
        # #870 F4c: controller-hosting acceptance — all lanes run under airuleset.
        import pwd
        from watchdog.reaper import default_box_class
        from cli_webterm_profiles import LANE_HOST
        pwd_user = pwd.getpwuid(os.getuid()).pw_name
        if (default_box_class() == "controller"
                and pwd_user == "airuleset"
                and LANE_HOST.get(spec.name) == "controller"):
            pass  # accepted — fall through to ttyd/key checks below
        else:
            return False, ("install runs as %r, not the gateway account %r"
                           % (who, spec.gateway_user))
    have_ttyd = _ttyd_available()
    if spec.identity_key is not None:
        key = Path(os.path.expanduser(spec.identity_key))
        if not key.exists() or not have_ttyd:
            return False, ("prerequisites missing (dedicated key present: %s; "
                           "ttyd: %s)" % (key.exists(), have_ttyd))
    elif not have_ttyd:
        return False, "prerequisites missing (ttyd: %s)" % have_ttyd
    return True, "ready"


def setup_tunnel(spec, run=None):
    """subdev-only: provision + enable the MANAGED cloudflared tunnel fronting
    https://<hostname>/ -> the lane gateway's #663 UNIX socket. Renders the
    lane-specific config/unit, then hands off to the SHARED
    `tun._provision_managed_tunnel` (the same never-raises, prereq-gated,
    linger+enable+restart orchestration every lane uses — so the lanes cannot
    drift). Returns its result."""
    # subdev's no-sudo user-space binary is NOT on the install-process PATH, so try
    # ~/.local/bin/cloudflared explicitly first (cli_binary_installers pattern, #614).
    local_bin = Path.home() / ".local" / "bin" / "cloudflared"
    cloudflared_bin = (str(local_bin) if local_bin.is_file()
                       else (shutil.which("cloudflared") or spec.cloudflared_bin))
    # #663: front the gateway's mode-0700 UNIX socket, not a TCP loopback port.
    gw_sock = w.webterm_runtime_socket_abs(spec.gateway_sock_basename)
    config_text = tun.render_cloudflared_tunnel_config(
        spec.tunnel_uuid, str(spec.tunnel_creds), spec.tunnel_hostname,
        "unix:" + gw_sock)
    unit_text = tun.render_cloudflared_tunnel_unit(
        "%s webterm cloudflared tunnel (%s -> unix:%s)"
        % (spec.name, spec.tunnel_hostname, gw_sock),
        str(spec.tunnel_config), cloudflared_bin,
        after="network-online.target " + spec.gateway_service_name)
    return tun._provision_managed_tunnel(
        spec.tunnel_creds, cloudflared_bin, spec.tunnel_config, config_text,
        spec.tunnel_service_dest, spec.tunnel_service_name, unit_text, run=run,
        lane="(%s)" % spec.name, creds_absent_hint=spec.creds_absent_hint)


def setup_service(spec, run=None, *, prereq_fn, write_artifacts_fn, tunnel_fn):
    """subdev-only: provision the lane developer gateway. Prerequisite-gated (via
    `prereq_fn`, the lane module's own `prerequisites_ready` so a test can patch it)
    so an ordinary subdev install can never break — a not-ready box prints the
    go-live steps and returns False, touching no systemd. Idempotent. Returns True on
    success, False on any skip/failure (never raises). `write_artifacts_fn` /
    `tunnel_fn` are the lane module's own wrappers (stable test/patch seams)."""
    run = run or subprocess.run
    # #614 (owner decision 2026-08-23, Approach 2): auto-install the ttyd BINARY into
    # ~/.local/bin BEFORE the prerequisite gate checks for it — the gate REQUIRES
    # ttyd, so a fresh subdev re-provision (ttyd absent) would otherwise no-op
    # provisioning forever. Best-effort/non-fatal, exactly how cmd_install calls the
    # ffmpeg/claude installers; a harmless no-op wherever ttyd already resolves.
    try:
        binstall.ensure_ttyd_static_binary()
    except Exception as e:
        print("  %s: ttyd static install error (non-fatal): %r" % (spec.log_prefix, e),
              file=sys.stderr)
    try:
        ok, reason = prereq_fn()
    except Exception as e:  # a gate that itself errors is a SAFE no-op, never a raise
        print("  %s: prerequisite check errored (%r) — no-op." % (spec.log_prefix, e),
              file=sys.stderr)
        return False
    if not ok:
        print("  %s: %s — no-op until go-live setup.\n%s"
              % (spec.log_prefix, reason, spec.go_live), file=sys.stderr)
        return False

    # Post-gate body wrapped so a write/systemd failure is a logged False, never a
    # raise into cmd_install (the "never raises" contract).
    try:
        from cli_filedrop_watchdog import _run_systemctl, _whoami
        # #736: write_artifacts_fn reports whether each lane unit's own config
        # changed, so a webterm-untouched push does NOT restart the lane ttyd
        # (whose restart SIGKILLs its cgroup exactly like the owner's — review
        # 🟡1). A lane wrapper that predates this (or a test stub) may still
        # return None → treat as "changed" (fail-safe: restart, never silently
        # skip a needed one).
        changed = write_artifacts_fn()
        if changed is None:
            ttyd_changed = gateway_changed = True
        else:
            ttyd_changed, gateway_changed = changed

        try:
            run(["loginctl", "enable-linger", _whoami()], capture_output=True,
                text=True)
        except Exception as e:
            print("  %s: loginctl enable-linger skipped (%s)" % (spec.log_prefix, e),
                  file=sys.stderr)

        rc, _o, err = _run_systemctl(["daemon-reload"])
        if rc != 0:
            print("  %s: daemon-reload FAILED: %s"
                  % (spec.log_prefix, (err or "").strip()), file=sys.stderr)
        ok_all = w._webterm_apply_restarts(
            _run_systemctl,
            [(spec.ttyd_service_name, ttyd_changed),
             (spec.gateway_service_name, gateway_changed)],
            log_prefix=spec.log_prefix)
        # #974: reconcile LIVE process argv against the rendered paths — a unit
        # started from a stale/worktree path survives installs otherwise.
        # #974 reopened: also check gateway code hash.
        # Wrapped in its own try/except: this is best-effort hygiene and must
        # never gate ok_all/tunnel provisioning (HIGH-2 review finding).
        try:
            import cli_webterm_reconcile as _reconcile
            gw_hash = _reconcile.compute_gateway_code_hash(w.WEBTERM_GATEWAY_MODULE)
            _reconcile.reconcile_live_argv(
                _run_systemctl,
                [spec.ttyd_service_name, spec.gateway_service_name],
                {
                    spec.ttyd_service_name: str(spec.launch_path),
                    spec.gateway_service_name: str(w.WEBTERM_GATEWAY_MODULE),
                },
                log_prefix=spec.log_prefix,
                code_hashes={spec.gateway_service_name: gw_hash},
            )
        except Exception as e:
            print("  %s: live-argv reconcile error (non-fatal): %r"
                  % (spec.log_prefix, e), file=sys.stderr)
        # Bring the public HTTPS front up too — but ONLY once the loopback gateway/
        # ttyd came up (ok_all), so the tunnel never fronts a dead origin. Prereq-
        # gated no-op if the creds JSON is not present.
        if ok_all and not getattr(spec, "shared_tunnel", False):
            tunnel_fn(run=run)
    except Exception as e:
        print("  %s: provisioning errored (%r) — left un-provisioned."
              % (spec.log_prefix, e), file=sys.stderr)
        return False
    if ok_all:
        print("  %s: gateway live on UNIX socket %s (#663 account-scoped 0700 runtime "
              "dir — front with cloudflared service: unix:). ttyd UNIX socket %s behind "
              "/t.\n%s"
              % (spec.log_prefix,
                 w.webterm_runtime_socket_abs(spec.gateway_sock_basename),
                 w.webterm_runtime_socket_abs(spec.ttyd_sock_basename), spec.go_live),
              file=sys.stderr)
    return ok_all
