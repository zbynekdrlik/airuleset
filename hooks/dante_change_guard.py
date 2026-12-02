"""Classifier of hooks/block-dante-change-outside-dcontroller.sh (#1402).

Dante device and channel names, their grouping, renames and subscriptions
(patching) belong to dcontroller (owner 27.11.2026, ``rules/dante-naming.md``).
The injected rule alone did not stop the 28.11. dasio rename of PP labels, which
left presenter-listen's subscriptions Unresolved for 43 minutes; this names the
``netaudio`` CHANGES so the hook can refuse them outside the dcontroller account.

Blocked (per command, after the shared prefix strip, ``bash -c`` / ``su -c`` /
``eval`` recursion, an ``ssh <box> [opts] [--] '<command>'`` remote command,
``python3 -m netaudio`` and a runner in front: sudo -iu, doas, runuser, setsid,
sshpass, xargs, find -exec, watch, uvx, uv/pipx/poetry run):

  * ``channel name <channel> <new_name>`` (a set; the bare form reads);
  * ``device name <new_name>`` (a set);
  * ``subscription add`` / ``subscription remove`` (patching);
  * ``preset load`` (applies names and subscriptions; ``--dry-run`` reads);
  * ``device factory-reset`` / ``device clear-configuration`` (wipe both);
  * ``flow apply`` / ``flow delete`` / ``flow subscribe-external`` (patching).

Options are skipped wherever they stand; an unlisted option followed by a word
that is no netaudio command group counts as option + value. Redirections and
``--help`` never make a read look like a set. Out of scope (accepted, review
3.12.2026): device config setters, reboot, ``ddm api`` mutations, and shapes
that hide the command in a string (``python3 -c os.system``, ``tmux send-keys``,
``cat cmds | bash``). ``# airuleset:dante-ok dcontroller#<N>`` as the trailing
comment of a command holding exactly ONE change allows it (a project applying
the layout dcontroller gave). ``main()`` prints the block message and exits 2;
any internal error FAILS OPEN (exit 0), like every sibling guard.
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from vault_guard_shell import split_segments  # noqa: E402
from guard_shell_cmd import shell_script, split_heredocs, strip_prefix, tokens  # noqa: E402

OWNER_ACCOUNT = "dcontroller"
# netaudio options that take a separate value. Any OTHER option followed by a
# word that is no netaudio command group is read as option + value too, so a
# new or unlisted value option (`--interface eth0`) cannot shift the parse.
_VALUE_OPTS = {"-n", "--name", "--host", "-s", "--server-name", "-m", "--mac",
               "-o", "--output", "--sort", "--timeout", "--interface",
               "--context", "--log-level", "--lock-state-timeout"}
_GROUPS = {"clock", "status", "channel", "config", "daemon", "ddm", "device",
           "discovery", "events", "flow", "issues", "lab", "lock", "meter",
           "preset", "report", "shure", "subscription", "virtual"}
# (group, action) pairs that change names, grouping or patching.
_CHANGES = {("subscription", "add"), ("subscription", "remove"),
            ("preset", "load"), ("device", "factory-reset"),
            ("device", "clear-configuration"), ("flow", "apply"),
            ("flow", "delete"), ("flow", "subscribe-external")}
# ssh options that take a separate value (`ssh -i key -p 22 host cmd`).
_SSH_VALUE = set("bcDEeFIiJLlmOoPpQRSWw")
# Commands that run the command given in their own arguments.
_RUNNERS = {"sudo", "doas", "runuser", "setsid", "sshpass", "xargs", "parallel",
            "find", "watch", "uvx", "uv", "pipx", "poetry", "nice", "nohup",
            "ionice", "stdbuf", "timeout", "env", "time", "command", "exec"}
_REDIRECT = re.compile(r"^(\d*|&)(>>?|<)(&?\d+|&-)?$")
_REDIRECT_JOINED = re.compile(r"^(\d*|&)(>>?|<)\S+$")
# The marker counts only as the trailing `#` comment of the whole command.
_MARKER = re.compile(r"#\s*airuleset:dante-ok\s+(?:zbynekdrlik/)?dcontroller#\d+\s*$")
_PY = re.compile(r"^python(3(\.\d+)?)?$")


def _words(args):
    """``args`` without redirections (``2>&1``, ``>out``, ``> out``)."""
    out, i = [], 0
    while i < len(args):
        a = args[i]
        if _REDIRECT.match(a):
            i += 1 if re.search(r"&(\d+|-)$", a) else 2
            continue
        if not _REDIRECT_JOINED.match(a):
            out.append(a)
        i += 1
    return out


def _netaudio(args):
    args = _words(args)
    if "--help" in args or "-h" in args:
        return ""
    i, group = 0, None
    while i < len(args) and group is None:
        a = args[i]
        if a.startswith("-"):
            takes = a in _VALUE_OPTS or (i + 1 < len(args) and args[i + 1] not in _GROUPS
                                         and not args[i + 1].startswith("-"))
            i += 2 if (takes and "=" not in a) else 1
        else:
            group = a if a in _GROUPS else None
            i += 1
    if group is None:
        return ""
    pos, opts, rest = [], set(), args[i:]
    j = 0
    while j < len(rest):
        a = rest[j]
        if a == "--":
            pos.extend(rest[j + 1:])
            break
        if a.startswith("-"):
            opts.add(a.split("=")[0])
            j += 2 if (a in _VALUE_OPTS and "=" not in a) else 1
            continue
        pos.append(a)
        j += 1
    action = pos[0] if pos else ""
    if group == "channel" and action == "name" and len(pos) >= 3:
        return "netaudio channel name (set)"
    if group == "device" and action == "name" and len(pos) >= 2:
        return "netaudio device name (set)"
    if (group, action) == ("preset", "load") and "--dry-run" in opts:
        return ""
    if (group, action) in _CHANGES:
        return "netaudio %s %s" % (group, action)
    return ""


def _ssh_remote(args):
    """The remote command of ``ssh [opts] host [opts] [--] command...``."""
    i, host = 0, None
    while i < len(args):
        a = args[i]
        if a == "--":
            i += 1
            break
        if a.startswith("-") and len(a) > 1:
            i += 2 if (len(a) == 2 and a[1] in _SSH_VALUE) else 1
        elif host is None:
            host, i = a, i + 1
        else:
            break
    return " ".join(args[i:]) if host is not None else ""


def _target(tk, depth):
    """The label of a netaudio / ssh call at the head of ``tk``."""
    base = os.path.basename(tk[0])
    if base == "netaudio":
        return _netaudio(tk[1:])
    if _PY.match(base) and tk[1:3] == ["-m", "netaudio"]:
        return _netaudio(tk[3:])
    if base == "ssh":
        remote = _ssh_remote(tk[1:])
        return classify(remote, depth + 1) if remote else ""
    return None


def command_reason(tk, depth):
    if not tk:
        return ""
    label = _target(tk, depth)
    if label is not None:
        return label
    base = os.path.basename(tk[0])
    if base == "eval":
        return classify(" ".join(tk[1:]), depth + 1)
    if base == "su" and "-c" in tk[1:-1]:
        return classify(tk[tk.index("-c") + 1], depth + 1)
    if base in _RUNNERS:
        for k in range(1, len(tk)):
            inner = shell_script(tk[k:])
            if inner is not None:
                return classify(inner, depth + 1)
            label = _target(tk[k:], depth)
            if label is not None:
                return label
    return ""


def labels(script, depth=0):
    """Every blocked command in ``script``, in order."""
    if depth > 4:
        return []
    found = []
    text, docs = split_heredocs(script)
    for opener, body in docs:
        head = split_segments(opener)[-1][0] if opener.strip() else ""
        tk = strip_prefix(tokens(head))
        if not tk or shell_script(tk) is not None:
            continue
        base = os.path.basename(tk[0])
        if base == "ssh":
            remote = _ssh_remote(tk[1:]).split()
            feeds = not remote or os.path.basename(remote[0]) in ("bash", "sh")
        else:
            feeds = base in ("bash", "sh")
        if feeds:
            found += labels(body, depth + 1)
    for seg, _term in split_segments(text):
        raw = tokens(seg)
        tk = strip_prefix(raw)
        inner = shell_script(tk)
        if inner is not None:
            found += labels(inner, depth + 1)
        else:
            label = command_reason(tk, depth)
            # `sudo -iu x cmd`: the shared stripper reads `-iu` as a bare flag
            if not label and raw and os.path.basename(raw[0]) in _RUNNERS:
                label = command_reason(raw, depth)
            if label:
                found.append(label)
    return found


def classify(script, depth=0):
    """The label of the FIRST blocked command in ``script`` ('' = allowed)."""
    found = labels(script, depth)
    return found[0] if found else ""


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
        if not cmd or user == OWNER_ACCOUNT:
            return 0
        found = labels(cmd)
        # one change, applied with the cited dcontroller ticket as its comment
        if len(found) == 1 and _MARKER.search(cmd.rstrip()):
            return 0
        label = found[0] if found else ""
    except Exception:   # noqa: BLE001 — a classifier malfunction fails OPEN
        return 0
    if not label:
        return 0
    sys.stdout.write(MESSAGE.format(label=label))
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
