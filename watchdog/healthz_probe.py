"""External health checks of other boxes — watchdog job 47 (#1005, #1391, #1507).

A failure that only its own box knows about reaches nobody: presenter's AI login
was dead for 14 days, and a dead box cannot report itself. A box declares
``health_probes`` (``cli_fleet.CONTROLLER_HEALTH_PROBES``: the controller reaches every
target over the tailnet) and this job looks every 5 minutes. Three kinds:

- ``url`` + ``path``: a JSON status whose ``<path>.connected`` / ``.error`` it reads;
- ``ssh``: ``ip:port[,ip:port]``, up when any path sends an SSH banner;
- ``file`` + ``max_age_s``: ``user@ip:/path``, the state file of a job that writes it
  on every run; older or missing = that job does not run.

``box`` names the ssh probe of the machine a probe's target runs on: while that one
is down, what runs there is not counted as unreadable, so one outage is one message.
The looks run side by side, so a round takes as long as its slowest one.

One alarm per outage: after ``down_samples`` looks in a row (default 2) the owner
gets one message, one more when the error text changes, one when it is over. Without a
reader in Discord it stands in airuleset's footer U until then (#1646). A look that cannot be judged (HTTP error, timeout, not JSON, a failed ssh login)
is not "down" and leaves the streak alone; after UNREAD_SAMPLES of them in a row
the probe itself is reported, because a check nobody can read watches nothing.

State: ``state["healthz_probes"][name]``. The run_once gate owns the cadence
(``state["healthz_probe_last_ts"]``). A probe failure never raises.
"""
import json
import shlex
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor

import cli_owner_notice
import notify

# ~5-min cadence. The run_once `_add` gate applies `_sweep_due` with this
# interval so the network GET fires at most once per interval, not every 60s
# poll — well under presenter's own /healthz 30s SWR cache, so a healthy prod
# is never rate-limited.
HEALTHZ_PROBE_INTERVAL_S = 300

# Per-probe network budget. presenter's /healthz is bounded (its own live
# probe is 3s-capped, #760 REWORK) so a short client-side timeout is honest —
# a slow read is an outage signal in its own right, surfaced as unmeasurable.
_FETCH_TIMEOUT_S = 8

# `notify.send` statuses that DO NOT count as delivered — a transient network
# "error" or a "no-config" box (Discord not wired) means the owner did not get
# the alert, so we must NOT latch `alerted`/`last_error`; the next still-down
# sample re-attempts the send. Every OTHER status latches: "sent"/"dedup"/
# "dry-run" delivered it, and "suppressed" is a DELIBERATE machine-channel
# decision that counts as delivered (#688 — never retried). This makes the
# outage alert AT-LEAST-ONCE: a lost alert is exactly the 14-day-silent failure
# #1005 exists to prevent, so we send FIRST and latch only on delivery, rather
# than the #172-F3 at-most-once persist-before-send convention (which optimises
# against a rare duplicate at the cost of dropping the one alert on a failed
# send). The residual: a process killed after a delivered send but before the
# state persists re-sends → a duplicate, benign for an outage alert.
_ALERT_NEEDS_RETRY = ("error", "no-config")


def _delivered(status):
    """True when a ``notify.send`` return counts as delivered (latch), False
    when it must be retried (see ``_ALERT_NEEDS_RETRY``). An unknown/None status
    latches — never an infinite retry on an unexpected value."""
    return status not in _ALERT_NEEDS_RETRY


def _navigate(data, path):
    """Follow a dotted path (e.g. ``.ai``) into nested dicts. Returns
    ``(node, found)`` — ``found`` False the moment a segment is absent or a
    non-dict is traversed, so a malformed body is unmeasurable, never a crash."""
    node = data
    for part in [p for p in (path or "").split(".") if p]:
        if not isinstance(node, dict) or part not in node:
            return None, False
        node = node[part]
    return node, True


def _read_ai(fetch, url, path):
    """Fetch + parse one probe. Returns exactly one of:
        ("up", None)              — connected is True
        ("down", error_text)      — connected is False (error may be None)
        ("unmeasurable", reason)  — could not honestly read connected
    Never raises: every failure mode collapses to an unmeasurable verdict."""
    try:
        status, body = fetch(url, timeout=_FETCH_TIMEOUT_S)
    except Exception as e:                       # network / timeout / DNS
        return "unmeasurable", "fetch failed: %s" % (e.__class__.__name__,)
    if status != 200:
        return "unmeasurable", "HTTP %s" % (status,)
    try:
        data = json.loads(body)
    except Exception:                            # non-JSON / bad body
        return "unmeasurable", "non-JSON body"
    node, found = _navigate(data, path)
    if (not found or not isinstance(node, dict)
            or not isinstance(node.get("connected"), bool)):
        return "unmeasurable", "missing/!bool %s.connected" % (path or ".",)
    if node["connected"]:
        return "up", None
    return "down", node.get("error")


SSH_DEADLINE_S = 5      # one deadline for connect + banner, per path


def _ssh_banner(host, port, timeout):
    """#1391: TCP connect + read until 4 banner bytes, EOF or the deadline (one
    deadline for both). Raises on a socket error or the deadline."""
    import socket
    end = time.monotonic() + timeout
    with socket.create_connection((host, port), timeout=timeout) as sock:
        data = b""
        while len(data) < 4:
            left = end - time.monotonic()
            if left <= 0:
                raise socket.timeout("no banner before the deadline")
            sock.settimeout(left)
            chunk = sock.recv(256)
            if not chunk:
                break
            data += chunk
        return data


def _read_ssh(probe_fn, targets):
    """#1391: an ``ssh`` probe over one or more ``ip:port`` paths -> (verdict,
    detail, journal). Up when ANY path sends ``SSH-`` (a second LAN path keeps the
    prober's own tailnet trouble from reading as the box down). The detail is
    STABLE ("nedostupný cez ssh") so a changing socket error never re-alarms; the
    journal keeps the error classes. When no path answers and any path failed on the
    prober's side (ENETUNREACH/ENETDOWN/EADDRNOTAVAIL, a probe error), it is
    unmeasurable: that path says nothing about the box."""
    import errno
    local = (errno.ENETUNREACH, errno.ENETDOWN, errno.EADDRNOTAVAIL)
    seen, any_local = [], False
    for target in targets.split(","):
        try:
            host, port = target.rsplit(":", 1)
            data = probe_fn(host, int(port), SSH_DEADLINE_S)
        except OSError as e:
            any_local = any_local or e.errno in local
            seen.append("%s %s" % (target, e.__class__.__name__))
            continue
        except Exception as e:                   # bad target / probe bug
            any_local = True                     # cannot judge this path
            seen.append("%s probe failed: %s" % (target, e.__class__.__name__))
            continue
        if (data or b"").startswith(b"SSH-"):
            return "up", None, "%s banner" % target
        seen.append("%s no SSH banner" % target)
    if any_local:                                # a path the prober could not judge
        return "unmeasurable", "prober network unreachable", "; ".join(seen)
    return "down", "nedostupný cez ssh", "; ".join(seen)


UNREAD_SAMPLES = 12     # an hour of looks that say nothing (#1507)
FILE_TIMEOUT_S = 15


def _ssh_run(argv, timeout):
    r = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
    return r.returncode, r.stdout


def _read_file(run, target, max_age_s):
    """#1507: the age of a job's state file on another box, by that box's clock
    -> (verdict, detail, journal). The detail is stable, so a growing age never
    re-alarms."""
    login, path = target.split(":", 1)
    remote = "sudo -n true && date +%%s && { sudo -n stat -c %%Y -- %s 2>/dev/null || echo missing; }" % shlex.quote(path)
    try:
        rc, out = run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", login, remote], FILE_TIMEOUT_S)
        there, written = out.split() if rc == 0 else (None, None)
        if written == "missing":
            return "down", "stavový súbor chýba", "missing"
        age = int(there) - int(written)
    except Exception as e:                       # login, timeout or an odd reply
        return "unmeasurable", "file read failed: %s" % e.__class__.__name__, "no answer"
    if age > max_age_s:
        return "down", "posledný beh je starší ako %d min" % (max_age_s // 60), "%d s old" % age
    return "up", None, "%d s old" % age


def _down_text(host, error, since_text):
    return "🛑 **%s** — nebeží (od %s): %s" % (host, since_text, error)


def _unread_text(host, error, since_text):
    return "🛑 **%s** — kontrola nič nevidí (od %s): %s" % (host, since_text, error)


def _again_text(host):
    return "✅ **%s** — opäť beží" % host


def _host_down_text(host, error, since_text):
    """#1391: Slovak one-line alarm (send() prepends the @mention)."""
    return "🛑 **%s** — box nedostupný (od %s): %s" % (
        host, since_text, " ".join(str(error or "(bez detailu)").split()))


def _host_back_text(host):
    return "✅ **%s** — box je opäť dostupný" % host


def _fmt_since(epoch):
    """A human 'od …' timestamp for the alert body. Never raises."""
    try:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(epoch))
    except Exception:
        return "?"


def _fresh():
    return {"consec_down": 0, "alerted": False, "last_error": None, "down_since": None, "unread": 0}


def _look(probe, fetch, ssh_probe, file_run):
    """One network look -> (verdict, detail, journal). Touches no state."""
    if probe.get("file"):
        return _read_file(file_run or _ssh_run, probe["file"], probe["max_age_s"])
    if probe.get("ssh"):                         # #1391: host reachability probe
        return _read_ssh(ssh_probe or _ssh_banner, probe["ssh"])
    return (*_read_ai(fetch, probe.get("url"), probe.get("path")), None)


def _clear(name):
    cli_owner_notice.clear("healthz-" + name, cli_owner_notice.AIRULESET)


def _tell(send_fn, name, text, now, st, **kw):
    status = cli_owner_notice.tell(send_fn, text, "healthz-" + name, cli_owner_notice.AIRULESET,
                                   dedup_key="healthz:%s:down:%d" % (name, int(now)), **kw)
    st["noted"] = text if status == "suppressed" else None
    return status


def healthz_probe_job(now, state, probes, *, fetch, send_fn, dry_run=False,
                      persist=None, ssh_probe=None, file_run=None):
    """Poll each declared /healthz probe and alert the owner on an outage.

    See the module docstring for the full contract. Returns a list of
    journal lines (one per probe decision). ``fetch(url, timeout=)`` is the
    injected HTTP seam (returns ``(status, body)`` or raises); ``send_fn`` is
    ``notify.send``'s owner-routed path; ``persist`` (optional) is called BEFORE
    a send so a crash mid-send can never lose the "already alerted" dedup."""
    if not probes:
        return ["healthz-probe: no probes declared on this box — skip"]
    logs = []
    store = {} if dry_run else state.setdefault("healthz_probes", {})
    for gone in set(store) - {p.get("name") for p in probes}:       # no longer declared
        _clear(gone)
        del store[gone]
    with ThreadPoolExecutor(max_workers=len(probes)) as pool:
        looks = list(pool.map(lambda p: _look(p, fetch, ssh_probe, file_run), probes))
    down = {p.get("name") for p, look in zip(probes, looks) if look[0] == "down"}
    for probe, (verdict, detail, journal) in zip(probes, looks):
        name = probe.get("name") or "?"
        is_ssh = bool(probe.get("ssh"))
        journal = " [%s]" % journal if journal else ""
        need = probe.get("down_samples")            # #1391: outlast a self-reboot
        if not isinstance(need, int) or isinstance(need, bool) or need < 1:
            need = 2
        alert = _host_down_text if is_ssh else notify.compose_healthz_alert
        recovery = _host_back_text if is_ssh else notify.compose_healthz_recovery
        if probe.get("file"):
            alert, recovery = _down_text, _again_text
        if verdict == "unmeasurable":
            logs.append("healthz-probe %s -> unmeasurable (%s)%s" % (name, detail, journal))
            if is_ssh or dry_run:                # an ssh look fails here only on this box's own network
                continue
            st = state.setdefault("healthz_probes", {}).setdefault(name, _fresh())
            if probe.get("box") in down:         # that machine's own probe reports it
                continue
            st["unread"] = st.get("unread", 0) + 1
            st["down_since"] = st["down_since"] or now
            if st["unread"] < UNREAD_SAMPLES:
                continue
            verdict, detail, alert, need = "down", "stav sa nedá prečítať", _unread_text, 1
        if dry_run:
            # touch NO persistent alert state and send NOTHING (run_once's final
            # save_state is unconditional, so a dry-run must not mutate state).
            logs.append("healthz-probe %s -> %s (dry-run)" % (name, verdict))
            continue
        owner = probe.get("owner") or None
        store = state.setdefault("healthz_probes", {})
        st = store.setdefault(name, _fresh())
        if alert is not _unread_text:
            st["unread"] = 0
        if verdict == "up":
            _clear(name)
            if st["alerted"]:
                st.update(consec_down=0, alerted=False, last_error=None,
                          down_since=None)
                if persist:
                    persist()
                send_fn(recovery(name), owner=owner,
                        dedup_key="healthz:%s:recovery:%d" % (name, int(now)),
                        dry_run=dry_run)
                logs.append("healthz-probe %s -> recovered connected=true "
                            "(alerted)" % name)
            else:
                st.update(consec_down=0, down_since=None)
                logs.append("healthz-probe %s -> ok connected=true%s" % (name, journal))
            continue
        # verdict == "down"
        st["consec_down"] += 1
        if st["down_since"] is None:
            st["down_since"] = now
        error = detail
        since = _fmt_since(st["down_since"])
        if not st["alerted"] and st["consec_down"] >= need:
            # Send FIRST, latch only on delivery (see _ALERT_NEEDS_RETRY): a
            # failed send must NOT latch, or the state dedup below would suppress
            # every re-fire and the ONE outage alert is lost.
            status = _tell(send_fn, name, alert(name, error, since), now, st, owner=owner, dry_run=dry_run)
            if _delivered(status):
                st["alerted"] = True
                st["last_error"] = error
                if persist:
                    persist()
                logs.append("healthz-probe %s -> down %d/%d (alerted)%s"
                            % (name, st["consec_down"], need, journal))
            else:
                logs.append("healthz-probe %s -> down %d/%d (send %s — will retry)"
                            % (name, st["consec_down"], need, status))
        elif st["alerted"] and error != st["last_error"]:
            status = _tell(send_fn, name, alert(name, error, since), now, st, owner=owner, dry_run=dry_run)
            if _delivered(status):
                st["last_error"] = error
                if persist:
                    persist()
                logs.append("healthz-probe %s -> down (new error, re-alerted)"
                            % name)
            else:
                logs.append("healthz-probe %s -> down (new error, send %s — "
                            "will retry)" % (name, status))
        elif st["alerted"]:
            if st.get("noted"):
                cli_owner_notice.hold(st["noted"], "healthz-" + name, cli_owner_notice.AIRULESET)
            logs.append("healthz-probe %s -> down (already alerted)" % name)
        else:
            logs.append("healthz-probe %s -> down %d/%d (arming)%s"
                        % (name, st["consec_down"], need, journal))
    return logs
