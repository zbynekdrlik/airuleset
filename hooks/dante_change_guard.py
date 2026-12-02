"""Classifier of hooks/block-dante-change-outside-dcontroller.sh (#1402).

Dante device and channel names, their grouping, renames and subscriptions
(patching) belong to dcontroller (owner 27.11.2026, ``rules/dante-naming.md``).
The injected rule alone did not stop the 28.11. dasio rename of PP labels, which
left presenter-listen's subscriptions Unresolved for 43 minutes; this names the
``netaudio`` CHANGES so the hook can refuse them outside the dcontroller account.

Blocked (per command, after the shared prefix strip, ``bash -c`` recursion, an
``ssh <box> '<command>'`` remote command and ``python3 -m netaudio``):

  * ``channel name <channel> <new_name>`` (a set; the bare form reads);
  * ``device name <new_name>`` (a set);
  * ``subscription add`` / ``subscription remove`` (patching);
  * ``preset load`` (applies names and subscriptions).

Global options before the subcommand (``-n/--name``, ``--host``, ``-s``, ``-m``,
``-o``, ``--sort``, ``--timeout``, each with its value) are skipped. Every read
passes. ``# airuleset:dante-ok dcontroller#<N>`` allows a command that applies
the layout dcontroller gave in that ticket. ``main()`` prints the block message
and exits 2; any internal error FAILS OPEN (exit 0), like every sibling guard.
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from vault_guard_shell import split_segments  # noqa: E402
from guard_shell_cmd import shell_script, split_heredocs, strip_prefix, tokens  # noqa: E402

OWNER_ACCOUNT = "dcontroller"
_GLOBAL_VALUE = {"-n", "--name", "--host", "-s", "--server-name", "-m", "--mac",
                 "-o", "--output", "--sort", "--timeout"}
# ssh options that take a separate value (`ssh -i key -p 22 host cmd`).
_SSH_VALUE = set("bcDEeFIiJLlmOoPpQRSWw")
_MARKER = re.compile(r"airuleset:dante-ok\s+(?:zbynekdrlik/)?dcontroller#\d+")
_PY = re.compile(r"^python(3(\.\d+)?)?$")


def _netaudio(args):
    i = 0
    while i < len(args) and args[i].startswith("-"):
        a = args[i]
        i += 2 if (a in _GLOBAL_VALUE and "=" not in a) else 1
    rest = args[i:]
    if not rest:
        return ""
    sub, pos = rest[0], [a for a in rest[1:] if not a.startswith("-")]
    if sub == "channel" and pos[:1] == ["name"] and len(pos) >= 3:
        return "netaudio channel name (set)"
    if sub == "device" and pos[:1] == ["name"] and len(pos) >= 2:
        return "netaudio device name (set)"
    if sub == "subscription" and pos[:1] in (["add"], ["remove"]):
        return "netaudio subscription " + pos[0]
    if sub == "preset" and pos[:1] == ["load"]:
        return "netaudio preset load"
    return ""


def _ssh_remote(args):
    """The remote command of ``ssh [opts] host command...`` ('' when none)."""
    i = 0
    while i < len(args) and args[i].startswith("-"):
        flag = args[i]
        i += 2 if (len(flag) == 2 and flag[1] in _SSH_VALUE) else 1
    return " ".join(args[i + 1:]) if i < len(args) else ""


def command_reason(tk, depth):
    if not tk:
        return ""
    base = os.path.basename(tk[0])
    if base == "netaudio":
        return _netaudio(tk[1:])
    if _PY.match(base) and tk[1:3] == ["-m", "netaudio"]:
        return _netaudio(tk[3:])
    if base == "ssh":
        remote = _ssh_remote(tk[1:])
        return classify(remote, depth + 1) if remote else ""
    return ""


def classify(script, depth=0):
    """The label of the FIRST blocked command in ``script`` ('' = allowed)."""
    if depth > 4:
        return ""
    text, docs = split_heredocs(script)
    for opener, body in docs:
        head = split_segments(opener)[-1][0] if opener.strip() else ""
        tk = strip_prefix(tokens(head))
        if tk and shell_script(tk) is None and os.path.basename(tk[0]) in ("bash", "sh", "ssh"):
            label = classify(body, depth + 1)
            if label:
                return label
    for seg, _term in split_segments(text):
        tk = strip_prefix(tokens(seg))
        inner = shell_script(tk)
        label = classify(inner, depth + 1) if inner is not None else command_reason(tk, depth)
        if label:
            return label
    return ""


MESSAGE = """\
BLOCKED (#1402): `{label}` changes Dante names or patching, and that belongs to
dcontroller (owner 27.11.2026: "nech sa nedeje ze kazdy subprojekt claude si v
tychto veciach robi co chce"). On 28.11. a project rename of PP labels left
presenter-listen's subscriptions Unresolved and PP without handheld audio.

Ask dcontroller instead (rules/dante-naming.md):
  gh issue create -R zbynekdrlik/dcontroller --title "<device>: <rename or patch>" --body-file <file>
  (body: what, why, "Requested by <owner/repo#N>"); also peer_send to dcontroller when linked.

Reads stay free (status, list, show, `channel name <ch>` without a new name).
Applying the layout dcontroller gave you for YOUR device: add
  # airuleset:dante-ok dcontroller#<N>
naming that dcontroller ticket.
"""


def main(argv):
    """``argv`` = [user]; the PreToolUse payload is on stdin."""
    try:
        user = argv[1] if len(argv) > 1 else ""
        cmd = (json.load(sys.stdin).get("tool_input") or {}).get("command") or ""
        if not cmd or user == OWNER_ACCOUNT or _MARKER.search(cmd):
            return 0
        label = classify(cmd)
    except Exception:   # noqa: BLE001 — a classifier malfunction fails OPEN
        return 0
    if not label:
        return 0
    sys.stdout.write(MESSAGE.format(label=label))
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
