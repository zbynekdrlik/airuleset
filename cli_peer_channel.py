"""Peer channel — the MANAGED side of #1266 (config, per-account install, root leg).

The runtime is ``peer_channel.py`` (one stdlib MCP channel server per Claude
session, self-contained). This leaf owns everything push/install does around it:

* ``peer-links.json`` (repo root): per host, undirected pairs of
  ``projects-registry.json`` project names allowed to message each other. A host
  key must be both a registry host and a ``DISK_GUARD_ROOT_HOSTS`` name (the box's
  own hostname), so a link can never silently miss its runtime or its root leg.
* ``install_step``: as each account (identity from ``pwd``, never ``$USER``), iff
  it owns a linked project on this host — register the local directory marketplace
  ``plugins/airuleset``, install ``peer@airuleset`` (user scope) and write
  ``~/.claude/airuleset-peer-channel.on``, the marker the managed launcher reads to
  add ``--channels plugin:peer@airuleset``. An unlinked account gets the marker,
  plugin and marketplace removed. New sessions only: a live session is untouched.
* ``render_root_script`` / ``provision_peer_channel_root``: as root (the #1223
  ``sudo -n`` workstation path of ``DISK_GUARD_ROOT_HOSTS``) on every host named in
  ``peer-links.json``: a dedicated 1 MiB tmpfs ``/run/claude-peers`` (a systemd
  mount unit, so no account can fill the system ``/run``), ``root:root 0750`` with
  one ``r-x`` ACL per linked account, one ``<account>/`` subdir (0755) owned by
  each account, and the managed policy drop-in
  ``/etc/claude-code/managed-settings.d/50-airuleset-peer-channel.json``
  (``channelsEnabled`` + ``allowedChannelPlugins``: Anthropic's official channel
  plugins plus ``peer@airuleset``; Claude Code accepts a plugin channel through
  plain ``--channels`` only when that managed allowlist names it, a plain MCP
  server only behind a confirm dialog on every launch). Files are rewritten only
  when they changed; then a strict read-back. A root host that is no longer named
  gets a teardown (only where our files exist).

``python3 cli_peer_channel.py status|render-root [--host H]|root-apply [--host H]``.
"""
import base64
import binascii
import json
import os
import pwd
import re
import shlex
import socket
import subprocess
import sys
from pathlib import Path

import peer_channel

REPO_DIR = Path(__file__).resolve().parent
LINKS_PATH = REPO_DIR / peer_channel.LINKS_FILE
MAX_TOPIC = 200                 # #1270: told to the session in the MCP instructions
REGISTRY_PATH = REPO_DIR / peer_channel.REGISTRY_FILE
MARKETPLACE_DIR = REPO_DIR / "plugins" / "airuleset"
MCP_JSON_PATH = MARKETPLACE_DIR / "peer" / ".mcp.json"
MARKETPLACE = "airuleset"
PLUGIN_KEY = "peer@" + MARKETPLACE
CHANNEL_ARG = peer_channel.CHANNEL_ARG
MARKER_NAME = "airuleset-peer-channel.on"
SOCK_DIR = peer_channel.SOCK_DIR
MOUNT_UNIT = "run-claude\\x2dpeers.mount"          # systemd-escape -p --suffix=mount
MOUNT_UNIT_PATH = "/etc/systemd/system/" + MOUNT_UNIT
TMPFILES_PATH = "/etc/tmpfiles.d/50-airuleset-peer-channel.conf"
POLICY_PATH = "/etc/claude-code/managed-settings.d/50-airuleset-peer-channel.json"
GITHUB_OWNER = "zbynekdrlik"
SNAPSHOT_DIR = peer_channel.SNAPSHOT_DIR
SNAPSHOT_LINKS = os.path.join(SNAPSHOT_DIR, peer_channel.LINKS_FILE)
SNAPSHOT_REGISTRY = os.path.join(SNAPSHOT_DIR, peer_channel.REGISTRY_FILE)
FAR_MARKER_DIR = "/etc/airuleset/peer-far-ends"   # #1323: far-end accounts the root leg made
FAR_SSH_RE = re.compile(r"^[a-z][a-z0-9-]{0,31}@[0-9.]+$")
FAR_KEY_RE = re.compile(r"^ssh-ed25519 [A-Za-z0-9+/=]+ [A-Za-z0-9@._-]+$")
ED25519_BLOB_PREFIX = b"\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20"   # RFC 8709 type + key length
# Anthropic's own channel plugins (claude-plugins-official external_plugins). A
# managed allowedChannelPlugins REPLACES the default allowlist, so they are kept.
OFFICIAL_CHANNEL_PLUGINS = ("discord", "fakechat", "imessage", "telegram")
OFFICIAL_MARKETPLACE = "claude-plugins-official"


# --------------------------------------------------------------------------- #
# Config
# --------------------------------------------------------------------------- #
def load_links(path=None):
    with open(path or LINKS_PATH, encoding="utf-8") as f:
        return json.load(f)


def load_registry(path=None):
    with open(path or REGISTRY_PATH, encoding="utf-8") as f:
        return json.load(f)


CONTROLLER_HOME = "airuleset"    # the controller's hostname: home of its own bridge (#1293)
# #1293/#1330: a bridge ``home`` is the box's SOCKET HOSTNAME (install and the runtime match
# it); this one table gives its fleet name for validation and the root leg. gk's node is
# ``odoo-gatekeeper`` (measured 15.11.2026), its fleet name ``gatekeeper``. #1365: the
# hostname -> fleet half is ``peer_channel.FLEET_HOST``, which the runtime reads too.
HOME_FLEET = dict({"dev1": "dev1", "dev2": "dev2", CONTROLLER_HOME: CONTROLLER_HOME},
                  **peer_channel.FLEET_HOST)
HOME_HOSTS = set(HOME_FLEET)


def root_host_names():
    import airuleset  # L-E: DISK_GUARD_ROOT_HOSTS lives in cli_fleet, via the facade
    return {h.get("name") for h in airuleset.DISK_GUARD_ROOT_HOSTS}


def stream_users(host):
    """#1320: unix users that may be a ``streams`` member on root host ``host``: its
    ``REMOTE_HOSTS`` users with a REDUCED authority (an own-uid stream account). A
    shared or full-authority account (``newlevel``, ``gatekeeper``) would let every
    project on it speak as the stream (#1266). Paused ones stay valid here and are
    left out by ``accounts_for_host``, so pausing a stream breaks no host."""
    import airuleset  # L-E: via the facade
    ip = {h.get("name"): h.get("host") for h in airuleset.DISK_GUARD_ROOT_HOSTS}.get(host)
    return {r["user"] for r in airuleset.REMOTE_HOSTS
            if ip and r.get("host") == ip and isinstance(r.get("user"), str)
            and airuleset.AUTHORITY_BY_USER.get(r["user"], "full") != "full"}


def host_users(host):
    """#1365: the ``REMOTE_HOSTS`` users of root host ``host`` (by its ip)."""
    import airuleset  # L-E: via the facade
    ip = {h.get("name"): h.get("host") for h in airuleset.DISK_GUARD_ROOT_HOSTS}.get(host)
    return {r["user"] for r in airuleset.REMOTE_HOSTS
            if ip and r.get("host") == ip and isinstance(r.get("user"), str)}


def _local_errors(host, entry, registry, links_doc, users, streams):
    """#1365: ``locals`` name more checkouts of a full (non-stream) fleet account of the host,
    without a registry row (gk + gk-infra share ``gatekeeper``), never shadowing another name."""
    raw = entry.get("locals", {})
    if not isinstance(raw, dict):
        return ["%s: 'locals' must be an object" % host]
    taken = (set(peer_channel.host_projects(registry, host))
             | set(peer_channel.bridge_rows(links_doc, host))
             | set(peer_channel.stream_rows(links_doc, host)))
    errors = []
    for name, spec in sorted(raw.items()):
        acct = spec.get("account") if isinstance(spec, dict) else None
        path = spec.get("path") if isinstance(spec, dict) else None
        if not (isinstance(acct, str) and peer_channel.PROJECT_RE.match(name)
                and peer_channel.PROJECT_RE.match(acct)):
            errors.append("%s: local %r must be {account, path}" % (host, name))
        elif acct not in users(host) or acct in streams(host):
            errors.append("%s: local %s account %s is not a full fleet user of %s"
                          % (host, name, acct, host))
        elif not (isinstance(path, str) and path.startswith("~/") and len(path) > 2
                  and ".." not in path.split("/")):
            errors.append("%s: local %s path %r must be under ~/" % (host, name, path))
        elif name in taken:
            errors.append("%s: local %s collides with a project" % (host, name))
    return errors


def idle_users():
    """#1320: fleet users that no unattended job may name (#851 paused, pending)."""
    import airuleset  # L-E: via the facade
    return {r.get("user") for r in airuleset.REMOTE_HOSTS if r.get("paused") or r.get("pending")}


def _stream_errors(host, entry, registry, links_doc, users):
    """#1320: a stream is named after its own account, is an active fleet user of
    the host, lives under its home, and never shadows a registry or bridge name."""
    raw = entry.get("streams", {})
    if not isinstance(raw, dict):
        return ["%s: 'streams' must be an object" % host]
    taken = set(peer_channel.host_projects(registry, host)) | set(
        peer_channel.bridge_rows(links_doc, host)) | set(
        peer_channel.stream_rows(links_doc, host, "locals"))
    errors = []
    for name, spec in sorted(raw.items()):
        path = spec.get("path") if isinstance(spec, dict) else None
        if not (isinstance(spec, dict) and spec.get("account") == name
                and peer_channel.PROJECT_RE.match(name)):
            errors.append("%s: stream %r must be {account: %r, path}" % (host, name, name))
        elif name not in users(host):
            errors.append("%s: stream %s is not a stream account (reduced-authority fleet user) of %s" % (host, name, host))
        elif not (isinstance(path, str) and path.startswith("~/") and len(path) > 2
                  and ".." not in path.split("/")):
            errors.append("%s: stream %s path %r must be under ~/" % (host, name, path))
        elif name in taken:
            errors.append("%s: stream %s collides with a project" % (host, name))
    # #1330 review: the receiver marks a stream by NAME, so no other name may use its account
    stream_accts = users(host)
    rows = dict(peer_channel.stream_rows(links_doc, host, "locals"),
                **peer_channel.host_projects(registry, host))
    rows.update(peer_channel.bridge_rows(links_doc, host))
    for name, row in sorted(rows.items()):
        if row.get("account") in stream_accts:
            errors.append("%s: %s runs as stream account %s; a stream joins only through "
                          "streams" % (host, name, row.get("account")))
    return errors


def validate_links(links_doc, registry, root_hosts=None, stream_users=stream_users,
                   host_users=host_users):
    """Every problem in ``links_doc`` as a string (empty = valid): an unknown host
    (not a ``DISK_GUARD_ROOT_HOSTS`` name), a host entry without a ``links`` list, a
    malformed pair, a self link, a bad #1320 stream, or a project that is not a
    registry project, bridge far end or stream ON THAT HOST."""
    root_hosts = root_host_names() if root_hosts is None else root_hosts
    errors = []
    hosts = links_doc.get("hosts") if isinstance(links_doc, dict) else None
    if not isinstance(hosts, dict):
        return ["peer-links.json: missing 'hosts' object"]
    errors += _bridge_errors(links_doc, root_hosts)
    for host, entry in sorted(hosts.items()):
        if host not in root_hosts:
            errors.append("%s: not a root-leg host (DISK_GUARD_ROOT_HOSTS)" % host)
        raw = entry.get("links") if isinstance(entry, dict) else None
        if not isinstance(raw, list):
            errors.append("%s: 'links' must be a list" % host)
            continue
        errors += _stream_errors(host, entry, registry, links_doc, stream_users)
        if "locals" in entry:
            errors += _local_errors(host, entry, registry, links_doc, host_users, stream_users)
        projects = peer_channel.host_projects(registry, host, links_doc)
        topics = entry.get("topics") if isinstance(entry.get("topics"), dict) else {}
        for pair in raw:
            if not (isinstance(pair, list) and len(pair) == 2
                    and all(isinstance(x, str) for x in pair)):
                errors.append("%s: malformed link %r" % (host, pair))
                continue
            topic = topics.get(peer_channel.topic_key(pair))
            if not (isinstance(topic, str) and topic.strip() and len(topic) <= MAX_TOPIC):
                errors.append("%s: %r needs a topic of 1-%d chars" % (host, pair, MAX_TOPIC))
            if pair[0] == pair[1]:
                errors.append("%s: self link %r" % (host, pair[0]))
            for name in pair:
                if name not in projects:
                    errors.append("%s: %r is not a registry project on %s" % (host, name, host))
        linked = {peer_channel.topic_key(p) for p in raw if isinstance(p, list) and len(p) == 2}
        errors += ["%s: topic %r has no link" % (host, k) for k in sorted(set(topics) - linked)]
        errors += _former_errors(host, entry.get("former", {}), projects)
    return errors


def _former_errors(host, former, projects):
    """#1623: a former name is no project any more and leads to one."""
    if not isinstance(former, dict) or not all(peer_channel.PROJECT_RE.match(str(k)) and isinstance(v, str) for k, v in former.items()):
        return ["%s: 'former' must map an old project name to its new one" % host]
    return (["%s: former name %r is in use" % (host, k) for k in sorted(former) if k in projects]
            + ["%s: former name %r leads to %r, no project here" % (host, k, v) for k, v in sorted(former.items()) if v not in projects])


def far_key_ok(key):
    """#1334: the far end's ``authorized_keys`` key is a real ed25519 public key, so a
    placeholder or a truncated paste never validates (the shape regex alone took any word)."""
    if not (isinstance(key, str) and FAR_KEY_RE.match(key)):
        return False
    try:
        blob = base64.b64decode(key.split()[1], validate=True)
    except (binascii.Error, ValueError):
        return False
    return len(blob) == len(ED25519_BLOB_PREFIX) + 32 and blob.startswith(ED25519_BLOB_PREFIX)


def _bridge_errors(links_doc, root_hosts=None):
    """#1266: a bridge with a missing field would kill its thread at session start."""
    errors = []
    for name, spec in (links_doc.get("bridges") or {}).items():
        if not (peer_channel.PROJECT_RE.match(name) and isinstance(spec, dict)
                and spec.get("account") and spec.get("path") and spec.get("hosts")):
            errors.append("bridge %s: needs account, path and hosts" % name)
            continue
        home = spec.get("home")
        fleet = HOME_FLEET.get(home) if isinstance(home, str) else None
        roots = root_hosts if root_hosts is not None else root_host_names()
        if not (fleet and (fleet in roots or home == CONTROLLER_HOME)):
            errors.append("bridge %s: home %r is not one of %s on the root leg"
                          % (name, home, sorted(HOME_HOSTS)))
        local = set(peer_channel.linked_to(peer_channel.host_links(links_doc, fleet), name)
                    if fleet else ())
        for host, far in spec["hosts"].items():
            both = local & set(peer_channel.linked_to(peer_channel.host_links(links_doc, host), name))
            if both and host != fleet:    # #1320: inbound carries only `from`, so the two are indistinguishable
                errors.append("bridge %s: %s is linked both on %s and on %s"
                              % (name, ", ".join(sorted(both)), fleet, host))
            if host not in links_doc["hosts"]:
                errors.append("bridge %s: %s is not a links host" % (name, host))
            if not (isinstance(far, dict) and FAR_SSH_RE.match(str(far.get("ssh")))
                    and far.get("path") == SNAPSHOT_DIR and far.get("identity")
                    and far_key_ok(far.get("key"))
                    and far.get("account") == str(far.get("ssh")).split("@")[0]
                    and peer_channel.PROJECT_RE.match(str(far.get("account")))):
                errors.append("bridge %s/%s: needs ssh, account, identity, key and path %s"
                              % (name, host, SNAPSHOT_DIR))
    return errors


def accounts_for_host(host, links_doc=None, registry=None):
    """Sorted unix accounts that own a linked project on ``host``. A declared
    project account still ``pending`` (no root bootstrap yet) is left out, so
    the root leg never names a missing account (its exit 3 would fail the
    whole host, #1267); it joins on the first push after it goes live."""
    import cli_account_bootstrap as bootstrap
    links_doc = load_links() if links_doc is None else links_doc
    registry = load_registry() if registry is None else registry
    projects = peer_channel.host_projects(registry, host, links_doc)
    accts = set()
    for pair in peer_channel.host_links(links_doc, host):
        for name in pair:
            if name in projects:
                accts.add(projects[name]["account"])
    idle = idle_users()
    return sorted(a for a in accts if not bootstrap.is_pending(a) and a not in idle)


def is_bridge_home(user, links_doc=None, host=None):
    """#1266: this account hosts a bridged project, so it needs the plugin and the
    launcher flag on a box with no shared socket dir. #1293: only on the bridge's
    declared ``home`` host; a bridge without one enables nothing."""
    links_doc = load_links() if links_doc is None else links_doc
    return any(isinstance(s, dict) and s.get("account") == user
               and isinstance(s.get("home"), str) and s.get("home") == host
               and all(not isinstance(f, dict) or far_key_ok(f.get("key"))   # #1334: a placeholder
                       for f in (s.get("hosts") if isinstance(s.get("hosts"), dict) else {}).values())
               for s in (links_doc.get("bridges") or {}).values())


def bridge_home_hosts(links_doc):
    """#1293: the root hosts (fleet names, #1330 ``HOME_FLEET``) a bridge declares as its home."""
    return {HOME_FLEET.get(s["home"], s["home"]) for s in (links_doc.get("bridges") or {}).values()
            if isinstance(s, dict) and isinstance(s.get("home"), str) and s["home"]}


def peer_repos(account, links_doc=None, registry=None):
    """#1270: the sorted GitHub repos of the projects linked to ``account``'s
    projects, on any host. A project with no repo (``no-git``) has none. #1501: a
    bridge's far end stands for the project of its name, whose registry row is on
    the home box; without one (airuleset, gatekeeper) there is no repo to give."""
    links_doc = load_links() if links_doc is None else links_doc
    registry = load_registry() if registry is None else registry
    repos = set()
    for host in links_doc.get("hosts", {}):
        projects = peer_channel.host_projects(registry, host, links_doc)
        for name in peer_channel.bridge_rows(links_doc, host):
            home = links_doc["bridges"][name].get("home")
            at_home = peer_channel.host_projects(registry, HOME_FLEET.get(home, home))
            projects[name] = at_home.get(name, projects[name])
        for name in (n for n, p in projects.items() if p["account"] == account):
            for other in peer_channel.linked_to(peer_channel.host_links(links_doc, host), name):
                row = projects.get(other)
                if row and row["account"] != account and "no-git" not in row.get("overrides", ()):
                    repos.add("%s/%s" % (GITHUB_OWNER, other))
    return sorted(repos)


def this_host():
    return socket.gethostname().split(".")[0]


# --------------------------------------------------------------------------- #
# Per-account install step (cmd_install)
# --------------------------------------------------------------------------- #
def _plugin_installed(claude_dir):
    from cli_caveman_plugins import _plugin_registry_keys
    return PLUGIN_KEY in _plugin_registry_keys(claude_dir / "plugins" / "installed_plugins.json")


def _registered_marketplace_path(claude_dir):
    try:
        data = json.loads((claude_dir / "plugins" / "known_marketplaces.json").read_text())
    except (OSError, ValueError):
        return None
    src = ((data.get(MARKETPLACE) or {}).get("source") or {}) if isinstance(data, dict) else {}
    return src.get("path")


def _claude(run, args):
    from cli_binary_installers import _claude_cli_env
    r = run(["claude", "plugin"] + args, capture_output=True, text=True, timeout=180,
            env=_claude_cli_env())
    return r.returncode, ((r.stderr or "") + (r.stdout or "")).strip()[:300]


def _disable(run, claude_dir, marker, user, host):
    """Unlinked account: marker, plugin and marketplace go. False on a failed removal."""
    ok = True
    if marker.exists():
        marker.unlink()
        print("  peer channel: %s has no link on %s — launcher flag removed" % (user, host))
    if _plugin_installed(claude_dir):
        rc, out = _claude(run, ["uninstall", PLUGIN_KEY])
        print("  peer channel: uninstall %s rc=%s %s" % (PLUGIN_KEY, rc, out))
        ok = ok and rc == 0
    if _registered_marketplace_path(claude_dir) is not None:
        rc, out = _claude(run, ["marketplace", "remove", MARKETPLACE])
        print("  peer channel: marketplace remove %s rc=%s %s" % (MARKETPLACE, rc, out))
        ok = ok and rc == 0
    return ok


def install_step(user=None, host=None, claude_dir=None, run=None, links_doc=None,
                 registry=None):
    """Enable or disable the peer channel for THIS account (idempotent). Returns
    False only when a required step failed (the caller latches install_failed)."""
    if run is None and "PYTEST_CURRENT_TEST" in os.environ:
        print("  peer channel: skipped under pytest (no real `claude plugin` calls)")
        return True
    run = run or subprocess.run
    user = user or pwd.getpwuid(os.getuid()).pw_name
    host = host or this_host()
    if claude_dir is None:
        import airuleset  # the install's own CLAUDE_DIR (tests patch it)
        claude_dir = airuleset.CLAUDE_DIR
    claude_dir = Path(claude_dir)
    marker = claude_dir / MARKER_NAME
    try:
        linked = (user in accounts_for_host(HOME_FLEET.get(host, host), links_doc, registry)
                  or is_bridge_home(user, links_doc, host))     # #1365: links by fleet name
    except (OSError, ValueError) as e:
        print("  ⚠ peer channel: config unreadable (%s)" % e, file=sys.stderr)
        return False
    if not linked:
        return _disable(run, claude_dir, marker, user, host)

    def fail(what, rc, out):
        marker.unlink(missing_ok=True)   # never a launcher flag for a missing plugin
        print("  ⚠ peer channel: %s failed rc=%s: %s" % (what, rc, out), file=sys.stderr)
        return False

    registered = _registered_marketplace_path(claude_dir)
    if registered != str(MARKETPLACE_DIR):
        if registered is not None:
            rc, out = _claude(run, ["marketplace", "remove", MARKETPLACE])
            if rc != 0:
                return fail("marketplace remove", rc, out)
        rc, out = _claude(run, ["marketplace", "add", str(MARKETPLACE_DIR)])
        if rc != 0:
            return fail("marketplace add", rc, out)
    if not _plugin_installed(claude_dir):
        rc, out = _claude(run, ["install", PLUGIN_KEY, "--scope", "user"])
        if rc != 0:
            return fail("install " + PLUGIN_KEY, rc, out)
    marker.write_text("%s\n" % CHANNEL_ARG)
    print("  peer channel: enabled for %s on %s (%s)" % (user, host, CHANNEL_ARG))
    return True


# --------------------------------------------------------------------------- #
# Root leg (push)
# --------------------------------------------------------------------------- #
def render_mount_unit():
    return ("# airuleset-managed (#1266) — peer channel socket tmpfs. Do not edit.\n"
            "[Unit]\nDescription=airuleset peer channel sockets (#1266)\n\n"
            "[Mount]\nWhat=tmpfs\nWhere=%s\nType=tmpfs\n"
            "Options=mode=0750,size=1m,nr_inodes=1024,nosuid,nodev,noexec\n\n"
            "[Install]\nWantedBy=local-fs.target\n" % SOCK_DIR)


def render_tmpfiles(accounts):
    lines = ["# airuleset-managed (#1266) — peer channel dirs. Do not edit.",
             "d %s 0750 root root -" % SOCK_DIR]
    acl = ["u::rwx", "g::---", "o::---"] + ["u:%s:r-x" % a for a in accounts] + ["m::r-x"]
    lines.append("a %s - - - - %s" % (SOCK_DIR, ",".join(acl)))
    lines += ["d %s/%s 0755 %s %s -" % (SOCK_DIR, a, a, a) for a in accounts]
    return "\n".join(lines) + "\n"


def render_policy(official=OFFICIAL_CHANNEL_PLUGINS):
    allowed = [{"marketplace": OFFICIAL_MARKETPLACE, "plugin": p} for p in official]
    allowed.append({"marketplace": MARKETPLACE, "plugin": "peer"})
    return json.dumps({"channelsEnabled": True, "allowedChannelPlugins": allowed},
                      indent=2) + "\n"


def expected_acl(accounts):
    """``LC_ALL=C getfacl -cp`` of the dir, as the read-back compares it."""
    return "\n".join(["user::rwx"] + ["user:%s:r-x" % a for a in accounts]
                     + ["group::---", "mask::r-x", "other::---"])


_INSTALL_FN = (
    # Atomic + idempotent: content on stdin, dotted mktemp in the dest dir, EXIT-trap
    # cleanup, an identical file is left alone (CHANGED stays empty).
    '_install() {\n'
    '    dest="$1"; dir=$(dirname "$dest")\n'
    '    install -d -m 0755 "$dir"\n'
    '    tmp=$(mktemp "$dir/.airuleset-peer-XXXXXX")\n'
    "    trap 'rm -f \"$tmp\"' EXIT\n"
    '    cat > "$tmp"\n'
    '    if [ -f "$dest" ] && cmp -s "$tmp" "$dest"; then rm -f "$tmp"; trap - EXIT; return 0; fi\n'
    '    chmod 0644 "$tmp"; mv -f "$tmp" "$dest"; trap - EXIT\n'
    '    CHANGED="$CHANGED $dest"; echo "  wrote $dest"\n'
    '}\n')


def _heredoc(dest, content):
    mark = "AIRULESET_PEER_EOF"
    assert mark not in content
    return "_install %s <<'%s'\n%s%s\n" % (shlex.quote(dest), mark, content, mark)


def snapshot_registry(registry, links_doc):
    """The registry as the host snapshot holds it: with the bridged projects, because
    a running session reads this file on every use but keeps the code of its start."""
    rows = [dict(row, name=name) for host in links_doc.get("hosts", {})
            for fn in (peer_channel.bridge_rows, peer_channel.stream_rows)
            for name, row in fn(links_doc, host).items()]
    return list(registry) + rows


def _far_end_script(accounts, links_doc):
    """#1266: the far end of a bridge is its OWN system account, so no project on a
    shared account can speak as the bridged project or squat its socket. Its key
    runs only the root-owned copy of the code, never a shell."""
    script = ""
    for name, spec in peer_channel._bridges(links_doc).items():
        for far in (spec.get("hosts") or {}).values():
            if far["account"] not in accounts:
                continue
            acct, home = far["account"], "/var/lib/" + far["account"]
            code = os.path.join(SNAPSHOT_DIR, "peer_channel.py")
            line = ('restrict,command="exec python3 -I %s bridge --project %s" %s\n'
                    % (code, name, far["key"]))
            script += ("id -u %s >/dev/null 2>&1 || useradd --system --create-home --home-dir %s "
                       "--shell /bin/sh %s\n" % (acct, home, acct))
            # #1323: mark it ours only with the exact signature our useradd makes,
            # which also adopts a far end created before the marker existed
            script += ("if [ \"$(getent passwd %s | cut -d: -f6,7)\" = %s ]; then _c=$CHANGED; "
                       "_install %s <<< %s; CHANGED=$_c; else echo \"peer-channel-root: far end %s is not ours, not "
                       "marked\" >&2; fi\n"
                       % (acct, shlex.quote(home + ":/bin/sh"),
                          shlex.quote(os.path.join(FAR_MARKER_DIR, acct)), acct, acct))
            script += _heredoc(os.path.join(home, ".ssh", "authorized_keys"), line)
            script += _heredoc(os.path.join(SNAPSHOT_DIR, "peer_policy.py"),  # #1415: its import, FIRST
                               Path(peer_channel.__file__).with_name("peer_policy.py").read_text(encoding="utf-8"))
            script += _heredoc(code, Path(peer_channel.__file__).read_text(encoding="utf-8"))
    return script


FAR_ACCOUNT_RE = re.compile(r"^[a-z][a-z0-9-]{0,31}$")


def _far_end_sweep(links_doc, host=None):
    """#1323: remove a far-end account the root leg created (marker + our passwd
    signature) once no ``bridges`` entry names it on ``host`` (any host when None,
    the conservative keep set): key first, then its processes (the open bridge
    ssh), the account and its home, the marker last. A failed account is logged,
    keeps its marker for the next run and the others still go; ``_far_end_failed``
    ends the script non-zero."""
    keep = sorted({far["account"] for spec in peer_channel._bridges(links_doc).values()
                   if isinstance(spec, dict)
                   for h, far in (spec.get("hosts") or {}).items()
                   if (host is None or h == host)
                   and isinstance(far, dict) and far.get("account")})
    for a in keep:
        if not FAR_ACCOUNT_RE.match(str(a)):
            raise ValueError("bad far-end account %r" % (a,))
    log = "peer-channel-root: retired far end $a"
    return (
        "SWEEP_FAILED=''\n"
        "for m in %s/*; do\n"
        "    [ -f \"$m\" ] || continue\n"
        "    a=$(basename \"$m\")\n"
        "    case \" %s \" in *\" $a \"*) continue ;; esac\n"
        "    case \"$a\" in ''|-*|*[!a-z0-9-]*) echo \"peer-channel-root: bad far-end marker $m "
        "removed\" >&2; rm -f \"$m\"; continue ;; esac\n"
        "    if ! getent passwd \"$a\" >/dev/null; then rm -f \"$m\"; continue; fi\n"
        "    if [ \"$(getent passwd \"$a\" | cut -d: -f6,7)\" != \"/var/lib/$a:/bin/sh\" ]; then\n"
        "        echo \"peer-channel-root: far end $a is no longer ours, left untouched\" >&2\n"
        "        rm -f \"$m\"; continue\n"
        "    fi\n"
        "    if [ -L \"/var/lib/$a\" ] || [ -L \"/var/lib/$a/.ssh\" ]; then\n"
        "        echo \"%s: FAILED, symlinked home or .ssh\" >&2; SWEEP_FAILED=1; continue\n"
        "    fi\n"
        "    rm -f \"/var/lib/$a/.ssh/authorized_keys\"; echo \"%s: key removed\"\n"
        "    pkill -KILL -u \"$a\" || true\n"
        "    for _ in 1 2 3 4 5 6 7 8 9 10; do pgrep -u \"$a\" >/dev/null || break; sleep 0.5; done\n"
        "    userdel \"$a\" || { echo \"%s: FAILED, userdel rc=$?\" >&2; SWEEP_FAILED=1; continue; }\n"
        "    rm -rf -- \"/var/lib/$a\"; rm -f \"$m\"\n"
        "    echo \"%s: account removed\"\n"
        "done\n" % (FAR_MARKER_DIR, " ".join(keep), log, log, log, log))


def _far_end_failed():
    """#1323: the sweep's verdict, at the very end of each root script."""
    return ("[ -z \"$SWEEP_FAILED\" ] || "
            "{ echo 'peer-channel-root: far-end sweep failed' >&2; exit 5; }\n")


def render_root_script(accounts, links_doc=None, registry=None, host=None):
    """Idempotent root script: mount unit + tmpfiles + policy drop-in + the host
    snapshot of the links and registry (#1270), applied only when changed, then a
    strict read-back. Exit 3 = a named account does not exist, 4 = read-back
    mismatch."""
    if not accounts:
        raise ValueError("no linked account: use render_teardown_script")
    links_doc = load_links() if links_doc is None else links_doc
    registry = load_registry() if registry is None else registry
    for a in accounts:
        if not peer_channel.PROJECT_RE.match(a):
            raise ValueError("bad account name %r" % a)
    want = " ".join(shlex.quote(a) for a in accounts)
    unit, d = shlex.quote(MOUNT_UNIT), SOCK_DIR
    return "".join([
        "set -euo pipefail\nexport LC_ALL=C\ncd /\numask 022\nCHANGED=''\n",
        _INSTALL_FN, _far_end_script(accounts, links_doc),
        "for a in %s; do id -u \"$a\" >/dev/null 2>&1 || "
        "{ echo \"peer-channel-root: account $a missing\" >&2; exit 3; }; done\n" % want,
        _heredoc(MOUNT_UNIT_PATH, render_mount_unit()),
        _heredoc(TMPFILES_PATH, render_tmpfiles(accounts)),
        _heredoc(POLICY_PATH, render_policy()),
        "TMPFILES_CHANGED=\"$CHANGED\"\n",     # a snapshot change needs no ACL re-apply
        _heredoc(SNAPSHOT_LINKS, json.dumps(links_doc, ensure_ascii=False, indent=2) + "\n"),
        _heredoc(SNAPSHOT_REGISTRY, json.dumps(snapshot_registry(registry, links_doc),
                                               ensure_ascii=False, indent=2) + "\n"),
        "case \"$CHANGED\" in *peers.mount*) systemctl daemon-reload ;; esac\n",
        "systemctl enable --now %s\n" % unit,
        # tmpfiles re-applies the ACL; skip it when nothing changed (no transient
        # mask reset under live sessions) unless a dir is missing (fresh boot state)
        "need=''; [ -n \"$TMPFILES_CHANGED\" ] && need=1\n",
        "for a in %s; do [ -d %s/\"$a\" ] || need=1; done\n" % (want, d),
        "[ -z \"$need\" ] || systemd-tmpfiles --create %s\n" % TMPFILES_PATH,
        "[ \"$(findmnt -no FSTYPE %s)\" = tmpfs ] || "
        "{ echo 'peer-channel-root: not a tmpfs mount' >&2; exit 4; }\n" % d,
        "[ \"$(stat -c '%%U:%%G %%a' %s)\" = 'root:root 750' ] || "
        "{ echo \"peer-channel-root: dir $(stat -c '%%U:%%G %%a' %s)\" >&2; exit 4; }\n" % (d, d),
        "acl=$(getfacl -cp %s | sed '/^$/d' | sort)\n" % d,
        "[ \"$acl\" = \"$(printf '%%s\\n' %s | sort)\" ] || "
        "{ echo \"peer-channel-root: ACL mismatch: $acl\" >&2; exit 4; }\n"
        % shlex.quote(expected_acl(accounts)),
        "for a in %s; do [ \"$(stat -c '%%U %%a' %s/\"$a\")\" = \"$a 755\" ] || "
        "{ echo \"peer-channel-root: subdir $a wrong\" >&2; exit 4; }; done\n" % (want, d),
        "python3 -I -c 'import json,sys; json.load(open(sys.argv[1]))' %s || "
        "{ echo 'peer-channel-root: policy unreadable' >&2; exit 4; }\n" % POLICY_PATH,
        _far_end_sweep(links_doc, host),
        _far_end_failed(),
        "echo \"peer-channel-root: ok dir=%s accounts=[%s] changed=[${CHANGED# }]\"\n"
        % (d, " ".join(accounts)),
    ])


def render_home_script(official, links_doc=None, host=None, registry=None):
    """#1266/#1293: a bridge home box needs only the managed channel allowlist; its
    sockets live on the far end. Idempotent, with a read-back. A shared root host
    keeps Anthropic's official channels too, as the full leg does. #1323: it also
    sweeps retired far ends. #1406: it writes the links snapshot too, so the home reads
    the config its far end reads and a root-apply reaches both sides."""
    links_doc = load_links() if links_doc is None else links_doc
    registry = load_registry() if registry is None else registry
    return ("set -euo pipefail\ncd /\numask 022\nCHANGED=''\n" + _INSTALL_FN
            + _heredoc(POLICY_PATH, render_policy(official))
            + _heredoc(SNAPSHOT_LINKS, json.dumps(links_doc, ensure_ascii=False, indent=2) + "\n")
            + _heredoc(SNAPSHOT_REGISTRY, json.dumps(snapshot_registry(registry, links_doc),
                                                     ensure_ascii=False, indent=2) + "\n")
            + "python3 -I -c 'import json,sys; json.load(open(sys.argv[1]))' %s\n" % POLICY_PATH
            + _far_end_sweep(links_doc, host) + _far_end_failed()
            + "echo \"peer-channel-home: ok changed=[${CHANGED# }]\"\n")


def render_teardown_script(links_doc=None, host=None):
    """A root host no longer named in peer-links.json: remove our files (only if
    present) and stop the mount. Idempotent no-op on a host that never had it.
    #1323: retired far ends are swept first, even with nothing else to tear down."""
    links_doc = load_links() if links_doc is None else links_doc
    unit = shlex.quote(MOUNT_UNIT)
    return ("set -euo pipefail\ncd /\n" + _far_end_sweep(links_doc, host) +
            "if [ -e %s ] || [ -e %s ]; then\n"
            "systemctl disable --now %s >/dev/null 2>&1 || true\n"
            "rm -f %s %s %s %s %s\nsystemctl daemon-reload\n"
            "echo 'peer-channel-root: torn down'\n"
            "else echo 'peer-channel-root: nothing to tear down'; fi\n"
            % (shlex.quote(TMPFILES_PATH), shlex.quote(POLICY_PATH), unit,
               shlex.quote(MOUNT_UNIT_PATH), shlex.quote(TMPFILES_PATH),
               shlex.quote(POLICY_PATH), shlex.quote(SNAPSHOT_LINKS),
               shlex.quote(SNAPSHOT_REGISTRY)) + _far_end_failed())


def apply_home_policy(run=subprocess.run, links_doc=None):
    """#1266: the bridge's home box needs only the managed channel allowlist. It
    has no shared dir, because the sockets live on the far end. [] or one failure."""
    links_doc = load_links() if links_doc is None else links_doc
    me = pwd.getpwuid(os.getuid()).pw_name
    if (HOME_FLEET.get(this_host(), this_host()) in root_host_names()
            or not is_bridge_home(me, links_doc, this_host())):
        return []      # a root-host home gets its policy from the root leg (#1293)
    script = render_home_script((), links_doc)    # the controller: peer only (#1266)
    try:
        r = run(["sudo", "-n", "bash", "-s"], input=script,     # stdin: argv caps one string (#1334)
                capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as e:
        print("  ⚠ PEER-CHANNEL-HOME FAILED: %r" % (e,), file=sys.stderr)
        return [("home", repr(e))]
    out = ((r.stdout or "") + (r.stderr or "")).strip()
    if r.returncode:
        print("  ⚠ PEER-CHANNEL-HOME FAILED rc=%s: %s" % (r.returncode, out[:400]), file=sys.stderr)
        return [("home", "rc=%s" % r.returncode)]
    print("  " + out)
    return []


def provision_peer_channel_root(hosts=None, run=None, links_doc=None, registry=None,
                                only=None):
    """Apply the root leg on every ``DISK_GUARD_ROOT_HOSTS`` host: the full leg where
    peer-links.json names the host, a teardown elsewhere. NON-FATAL + LOUD like the
    disk-guard root leg: returns ``[(name, reason)]`` failures."""
    if run is None and "PYTEST_CURRENT_TEST" in os.environ:
        print("  peer-channel-root: skipped under pytest (no real ssh)")
        return []
    run = run or subprocess.run
    links_doc = load_links() if links_doc is None else links_doc
    registry = load_registry() if registry is None else registry
    if hosts is None:
        import airuleset  # L-E: via the facade
        hosts = airuleset.DISK_GUARD_ROOT_HOSTS
    errors = validate_links(links_doc, registry, {h.get("name") for h in hosts})
    if errors:
        print("  ⚠ PEER-CHANNEL-ROOT FAILED: peer-links.json invalid: %s" % "; ".join(errors),
              file=sys.stderr)
        return [("config", "invalid")]
    if only and only not in {h.get("name") for h in hosts}:
        print("  ⚠ PEER-CHANNEL-ROOT FAILED: unknown host %s" % only, file=sys.stderr)
        return [(only, "unknown host")]
    named = set(links_doc.get("hosts", {}))
    failed = apply_home_policy(run, links_doc)
    for h in hosts:
        name = h.get("name", "?")
        if only and name != only:
            continue
        if not h.get("identity") or not h.get("host"):
            print("  ⚠ PEER-CHANNEL-ROOT FAILED (%s): no host / pinned ssh identity" % name,
                  file=sys.stderr)
            failed.append((name, "no-identity"))
            continue
        accounts = accounts_for_host(name, links_doc, registry) if name in named else []
        if accounts:
            script = render_root_script(accounts, links_doc, registry, name)
        elif name in bridge_home_hosts(links_doc):
            script = render_home_script(OFFICIAL_CHANNEL_PLUGINS, links_doc, name)  # #1293: keep the policy
        else:
            script = render_teardown_script(links_doc, name)
        # #1334: on stdin, never one argv string (MAX_ARG_STRLEN is 128 KiB).
        remote = ("sudo -n " if h.get("sudo") else "") + "bash -s"
        argv = ["ssh", "-i", os.path.expanduser(h["identity"]), "-o", "BatchMode=yes",
                "-o", "StrictHostKeyChecking=accept-new", "-o", "ConnectTimeout=15",
                "%s@%s" % (h.get("admin_user", "root"), h["host"]), remote]
        try:
            r = run(argv, input=script, capture_output=True, text=True, timeout=120)
        except Exception as e:  # noqa: BLE001 — best-effort, never break push
            print("  ⚠ PEER-CHANNEL-ROOT FAILED (%s): %r" % (name, e), file=sys.stderr)
            failed.append((name, repr(e)))
            continue
        out = ((r.stdout or "") + (r.stderr or "")).strip()
        if r.returncode != 0:
            print("  ⚠ PEER-CHANNEL-ROOT FAILED (%s) rc=%s: %s" % (name, r.returncode, out[:400]),
                  file=sys.stderr)
            failed.append((name, "rc=%s" % r.returncode))
        else:
            print("  peer-channel-root: %s %s" % (name, out.replace("\n", " | ")))
    return failed


def status_lines(host=None, claude_dir=None, links_doc=None, registry=None):
    host = host or HOME_FLEET.get(this_host(), this_host())
    claude_dir = Path(claude_dir or Path.home() / ".claude")
    links_doc = load_links() if links_doc is None else links_doc
    registry = load_registry() if registry is None else registry
    pairs = sorted("<->".join(sorted(p)) for p in peer_channel.host_links(links_doc, host))
    lines = ["host %s: links %s" % (host, pairs or "none"),
             "accounts: %s" % (", ".join(accounts_for_host(host, links_doc, registry)) or "none"),
             "this account: marker %s, plugin %s" % (
                 "on" if (claude_dir / MARKER_NAME).exists() else "off",
                 "installed" if _plugin_installed(claude_dir) else "absent"),
             "shared dir %s: %s" % (SOCK_DIR, "present" if os.path.isdir(SOCK_DIR) else "missing")]
    lines += ["config error: %s" % e for e in validate_links(links_doc, registry)]
    if _snapshot_differs(links_doc, registry):
        lines.append("snapshot %s differs from the checkout: run root-apply" % SNAPSHOT_DIR)
    return lines


def _snapshot_differs(links_doc, registry):
    """#1270: the runtime reads the snapshot once it exists, so a failed root leg
    leaves the old links live while the checkout shows the new ones."""
    try:
        return (load_links(os.path.join(SNAPSHOT_DIR, peer_channel.LINKS_FILE)) != links_doc
                or load_registry(os.path.join(SNAPSHOT_DIR, peer_channel.REGISTRY_FILE))
                != snapshot_registry(registry, links_doc))
    except OSError:
        return False
    except ValueError:     # a corrupt snapshot still wins in active_config_dir (#1406)
        return True


def uncommitted_config():
    """Peer config files that differ from HEAD: a link goes live only as committed."""
    r = subprocess.run(["git", "-C", str(REPO_DIR), "status", "--porcelain", "--",
                        peer_channel.LINKS_FILE, peer_channel.REGISTRY_FILE],
                       capture_output=True, text=True, check=True)
    return [ln[3:] for ln in r.stdout.splitlines()]


def _account_remote(account):
    """A project account's own entry, else (#1399) the ONE fleet row of that user,
    e.g. ``gatekeeper`` that relays to gk-infra; a user on several boxes stays None."""
    import cli_account_bootstrap as bootstrap
    import cli_fleet
    remote = bootstrap.account_remote(account)
    if remote or account in bootstrap.SERVICE_ACCOUNTS:
        return remote
    rows = [h for h in cli_fleet.REMOTE_HOSTS if h.get("user") == account]
    return rows[0] if len(rows) == 1 and not rows[0].get("paused") else None


def _account_reachable(account):
    import cli_account_bootstrap as bootstrap
    return bool(_account_remote(account)) and not bootstrap.is_pending(account)


def relay_for(to, links_doc=None, registry=None, usable=_account_reachable):
    """#1272: ``(project, account, path)`` of a project linked to ``to`` whose
    account the controller reaches, or None."""
    links_doc = load_links() if links_doc is None else links_doc
    registry = load_registry() if registry is None else registry
    for host in links_doc.get("hosts", {}):
        projects = peer_channel.host_projects(registry, host, links_doc)
        now = peer_channel.today(links_doc, host, to)       # `Peer.send` tells the new name
        if now not in projects:
            continue
        for other in peer_channel.linked_to(peer_channel.host_links(links_doc, host), now):
            row = projects.get(other)
            if row and usable(row["account"]):
                return other, row["account"], row["path"]
    return None


_TELL_SCRIPT = """import json, os, pwd, socket, sys
home = os.path.expanduser("~")
sys.path.insert(0, os.path.join(home, "devel/airuleset"))
import peer_channel as pc
req = json.loads(%r)
me = pwd.getpwuid(os.getuid()).pw_name
print(pc.Peer(pc.FLEET_HOST.get(socket.gethostname(), socket.gethostname()), me, os.getuid(), os.path.expanduser(req["path"]), home, armed=False)
      .send(req["to"], req["text"]))
"""


def _ssh_for(account):
    import cli_remote
    remote = _account_remote(account)
    prefix, reason = cli_remote._ssh_prefix(remote, True)
    if prefix is None:
        raise SystemExit("tell: no ssh path to %s: %s" % (account, reason))
    return prefix + ["%s@%s" % (remote["user"], remote["host"])]


def tell(to, text, relay, ssh=_ssh_for, run=subprocess.run):
    """#1272: put ``text`` into the live session of ``to``. Rc 0 only when the
    channel reports delivery, because a ticket alone reaches no running session."""
    if relay is None:
        print("tell: no linked project of %s is reachable" % to, file=sys.stderr)
        return 1
    project, account, path = relay
    body = "From airuleset, not from the %s session (sent over its link). %s" % (project, text)
    doc = json.dumps({"to": to, "path": path, "text": body})
    r = run(ssh(account) + ["python3", "-I", "-"], input=_TELL_SCRIPT % doc,
            text=True, capture_output=True, timeout=30)
    out = (r.stdout or "").strip()
    if r.returncode or not out.startswith("(True"):
        print("tell: %s NOT told: %s" % (to, out or (r.stderr or "").strip()), file=sys.stderr)
        return 1
    print("tell: %s %s" % (to, out))
    return 0


def main(argv=None, dirty=uncommitted_config, apply=provision_peer_channel_root):
    import argparse
    ap = argparse.ArgumentParser(description="peer channel managed side (#1266)")
    ap.add_argument("action", choices=["status", "render-root", "root-apply", "tell"])
    ap.add_argument("--host")
    ap.add_argument("--to", help="tell: the project whose live session gets the text")
    ap.add_argument("--file", help="tell: the file holding the text")
    a = ap.parse_args(argv)
    if a.action == "status":
        print("\n".join(status_lines(a.host)))
        return 0
    if a.action == "render-root":
        errors = validate_links(load_links(), load_registry())
        if errors:      # stdout is piped into sudo bash: nothing reaches it (#1330 review)
            print("render-root refused: peer-links.json invalid: %s" % "; ".join(errors),
                  file=sys.stderr)
            return 1
        host = a.host or HOME_FLEET.get(this_host(), this_host())
        sys.stdout.write(render_root_script(accounts_for_host(host), host=host))
        return 0
    if a.action == "tell":
        return tell(a.to, Path(a.file).read_text(encoding="utf-8"), relay_for(a.to))
    uncommitted = dirty()
    if uncommitted:
        print("root-apply refused: commit %s first" % ", ".join(uncommitted), file=sys.stderr)
        return 1
    return 1 if apply(only=a.host) else 0


if __name__ == "__main__":
    sys.exit(main())
