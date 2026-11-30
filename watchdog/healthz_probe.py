"""presenter /healthz.ai EXTERNAL health-check — watchdog job 47 (#1005).

presenter's AI login was dead 14 days on the SNV prod and nobody found out: the
only signals (journal WARN, operator chip, deploy ``::warning::``) never left the
box. presenter#760 added a backend-agnostic ``/healthz.ai = {connected, error,
model}`` field precisely so an EXTERNAL watchdog could detect the outage. This
job is that watchdog — no new daemon, no new notify channel: one cadence-gated
registry job (``watchdog/__init__.py``) that reuses the existing owner-routed
``send()`` alert path and the fleet declaration accessor pattern.

WHICH boxes run it is a FLEET DECLARATION: a box declares ``health_probes`` on
its ``cli_fleet.REMOTE_HOSTS`` entry, read at runtime via ``box_health_probes``,
which scopes the declaration to its OWN box by unix user AND hostname — the unix
user ``newlevel`` is shared by dev2/dev1/spinbike-vps, so the hostname gate is
what keeps the probes running on dev2 alone (see ``box_health_probes``). The
declaration's SHAPE is locked by the fleet-symmetry test via
``validate_health_probes`` (a test-time shape check, the sibling of
``validate_windows``; there is no runtime validation call — a malformed body is
handled as ``unmeasurable``). ``cmd_watchdog`` hands this job the box's own
declaration + an injected HTTP fetcher. dev2 is the only managed box that reaches
BOTH presenter prod instances (STEP-0 probe, 2026-09-14: SNV is LAN-only, PP is
on tailscale), so today the declaration lives there; another box/monitor is one
more declaration entry (whose entry ``name`` must equal that box's hostname
first-label — see ``box_health_probes``), no code change.

Dedup is BY STATE, not by notify TTL alone: an outage alerts the owner ONCE when
``.ai.connected`` reads false for >= 2 consecutive samples, then stays silent
until the state changes — recovery fires one "AI back" line, and a NEW ``.error``
text while still down fires a fresh re-alert. An UNMEASURABLE read (HTTP error /
timeout / non-JSON / bad schema) journals only and NEVER alerts, and leaves the
down streak untouched (fail-safe: unmeasurable != down). Every decision is
journaled. Best-effort: the caller wraps the whole job in one try/except too, but
this function itself never raises on a probe failure.

Per-probe state lives in ``state["healthz_probes"][name] = {consec_down,
alerted, last_error, down_since}``. The run_once gate owns the ~5-min cadence
stamp (``_sweep_due`` on ``state["healthz_probe_last_ts"]``); this function owns
only the per-probe dedup state.
"""
import json
import subprocess
import time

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


def _fetch_json(fetch, url):
    """One GET + parse: ``(True, data, None)`` or ``(False, None, reason)``; a
    JSON ``null`` body is data, not a failure. Never raises."""
    try:
        status, body = fetch(url, timeout=_FETCH_TIMEOUT_S)
    except Exception as e:                       # network / timeout / DNS
        return False, None, "fetch failed: %s" % (e.__class__.__name__,)
    if status != 200:
        return False, None, "HTTP %s" % (status,)
    try:
        return True, json.loads(body), None
    except Exception:                            # non-JSON / bad body
        return False, None, "non-JSON body"


def _ai_verdict(data, path):
    node, found = _navigate(data, path)
    if (not found or not isinstance(node, dict)
            or not isinstance(node.get("connected"), bool)):
        return "unmeasurable", "missing/!bool %s.connected" % (path or ".",)
    if node["connected"]:
        return "up", None
    return "down", node.get("error")


def _one_line(text):
    return " ".join(str(text).split()) if text else ""


def compose_https_alert(host, problem, since_text):
    """#1414: the local-HTTPS alert (Slovak, one line). Kept here, not in the
    3400-line notify module: job 47 is its only sender."""
    return ("🛑 **presenter %s** — lokálne HTTPS nefunguje (od %s): %s"
            % (_one_line(host) or "?", _one_line(since_text) or "?",
               _one_line(problem) or "(bez detailu)"))


def compose_https_recovery(host):
    """#1414: one line when an alerted HTTPS check reads ok again."""
    return "✅ **presenter %s** — lokálne HTTPS opäť funguje" % (_one_line(host) or "?")


PRESENTER_REPO = "zbynekdrlik/presenter"
HTTPS_LABEL = "https-alert"


def https_ticket_send(body, owner=None, dedup_key=None, dry_run=False, run=None):
    """#1414 (owner 1.12.2026: never his work): deliver an https alert as ONE open
    ``https-alert`` issue in presenter's repo -- create it, comment a new problem,
    close it on recovery. Returns a notify-like status; the default ``run`` is
    refused under pytest so no test reaches GitHub."""
    if dry_run:
        return "dry-run"
    if run is None:
        from watchdog.disk_guard_escalation import running_under_pytest
        if running_under_pytest():
            return "error"
        run = subprocess.run
    gh = ["gh", "-R", PRESENTER_REPO]
    try:
        r = run(gh[:1] + ["issue", "list"] + gh[1:] + ["--label", HTTPS_LABEL, "--state",
                "open", "--json", "number"], capture_output=True, text=True, timeout=30)
        nums = [i["number"] for i in json.loads(r.stdout or "[]")] if r.returncode == 0 else None
        if nums is None:
            return "error"
        if ":recovery:" in (dedup_key or ""):
            for n in nums:
                run(gh[:1] + ["issue", "close", str(n)] + gh[1:] + ["--comment", body],
                    capture_output=True, text=True, timeout=30)
            return "sent"
        if nums:
            r = run(gh[:1] + ["issue", "comment", str(nums[0])] + gh[1:] + ["--body", body],
                    capture_output=True, text=True, timeout=30)
        else:
            run(gh[:1] + ["label", "create", HTTPS_LABEL, "--force"] + gh[1:],
                capture_output=True, text=True, timeout=30)
            r = run(gh[:1] + ["issue", "create"] + gh[1:] + [
                "--label", HTTPS_LABEL, "--title", "Local HTTPS failing (airuleset job 47)",
                "--body", body + "\n\nFrom airuleset watchdog job 47 (airuleset#1414). "
                "It closes itself when /healthz https.ok reads true again."],
                capture_output=True, text=True, timeout=30)
        return "sent" if r.returncode == 0 else "error"
    except (OSError, ValueError, subprocess.SubprocessError):
        return "error"


def _https_verdict(data):
    """#1414: a declared-on probe's ``https`` object. Missing = a problem (the
    site said it serves HTTPS); a non-bool ``ok`` = unmeasurable."""
    node = data.get("https") if isinstance(data, dict) else None
    if not isinstance(node, dict):
        return "down", "https object missing while declared on"
    if not isinstance(node.get("ok"), bool):
        return "unmeasurable", "missing/!bool .https.ok"
    if node["ok"]:
        return "up", None
    return "down", node.get("problem")


def _fmt_since(epoch):
    """A human 'od …' timestamp for the alert body. Never raises."""
    try:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(epoch))
    except Exception:
        return "?"


def healthz_probe_job(now, state, probes, *, fetch, send_fn, dry_run=False,
                      persist=None, https_send=https_ticket_send):
    """Poll each declared /healthz probe and alert the owner on an outage.

    See the module docstring for the full contract. Returns a list of
    journal lines (one per probe decision). ``fetch(url, timeout=)`` is the
    injected HTTP seam (returns ``(status, body)`` or raises); ``send_fn`` is
    ``notify.send``'s owner-routed path; ``persist`` (optional) is called BEFORE
    a send so a crash mid-send can never lose the "already alerted" dedup."""
    if not probes:
        return ["healthz-probe: no probes declared on this box — skip"]
    logs = []
    for probe in probes:
        name = probe.get("name") or "?"
        got, data, why = _fetch_json(fetch, probe.get("url"))
        checks = [(name, "AI", notify.compose_healthz_alert, notify.compose_healthz_recovery,
                   _ai_verdict(data, probe.get("path")) if got else ("unmeasurable", why))]
        flag = probe.get("https", False)
        if not isinstance(flag, bool):              # a typo must not silently disarm it
            logs.append("healthz-probe %s -> https flag %r is not a bool: not watched"
                        % (name, flag))
        elif flag:                                  # #1414: same body, no second GET
            checks.append(("%s:https" % name, "https", compose_https_alert,
                           compose_https_recovery,
                           _https_verdict(data) if got else ("unmeasurable", why)))
        for key, what, alert, recovery, (verdict, detail) in checks:
            logs.append(_track(now, state, key, name, what, verdict, detail, alert, recovery,
                               probe.get("owner") or None,
                               https_send if what == "https" else send_fn, dry_run, persist))
    return logs


def _track(now, state, key, name, what, verdict, detail, alert, recovery, owner,
           send_fn, dry_run, persist):
    """One check's state machine (#1005, shared by #1414's https check): alert
    once after 2 down samples, re-alert on a new error, one recovery line;
    unmeasurable never alerts and leaves the streak untouched. Returns the
    journal line."""
    label = name if what == "AI" else "%s %s" % (name, what)
    if verdict == "unmeasurable":
        return "healthz-probe %s -> unmeasurable (%s)" % (label, detail)
    if dry_run:
        return "healthz-probe %s -> %s (dry-run)" % (label, verdict)
    store = state.setdefault("healthz_probes", {})
    st = store.setdefault(key, {"consec_down": 0, "alerted": False,
                                "last_error": None, "down_since": None})
    ok_word = "connected=true" if what == "AI" else "ok=true"
    if verdict == "up":
        if st["alerted"]:
            st.update(consec_down=0, alerted=False, last_error=None, down_since=None)
            if persist:
                persist()
            send_fn(recovery(name), owner=owner,
                    dedup_key="healthz:%s:recovery:%d" % (key, int(now)), dry_run=dry_run)
            return "healthz-probe %s -> recovered %s (alerted)" % (label, ok_word)
        st.update(consec_down=0, down_since=None)
        return "healthz-probe %s -> ok %s" % (label, ok_word)
    st["consec_down"] += 1
    if st["down_since"] is None:
        st["down_since"] = now
    error, since = detail, _fmt_since(st["down_since"])
    if not st["alerted"] and st["consec_down"] >= 2:
        # Send FIRST, latch only on delivery (see _ALERT_NEEDS_RETRY).
        status = send_fn(alert(name, error, since), owner=owner,
                         dedup_key="healthz:%s:down:%d" % (key, int(now)), dry_run=dry_run)
        if _delivered(status):
            st["alerted"], st["last_error"] = True, error
            if persist:
                persist()
            return "healthz-probe %s -> down %d/2 (alerted)" % (label, st["consec_down"])
        return "healthz-probe %s -> down %d/2 (send %s — will retry)" % (
            label, st["consec_down"], status)
    if st["alerted"] and error != st["last_error"]:
        status = send_fn(alert(name, error, since), owner=owner,
                         dedup_key="healthz:%s:down:%d" % (key, int(now)), dry_run=dry_run)
        if _delivered(status):
            st["last_error"] = error
            if persist:
                persist()
            return "healthz-probe %s -> down (new error, re-alerted)" % label
        return "healthz-probe %s -> down (new error, send %s — will retry)" % (label, status)
    if st["alerted"]:
        return "healthz-probe %s -> down (already alerted)" % label
    return "healthz-probe %s -> down %d/2 (arming)" % (label, st["consec_down"])
