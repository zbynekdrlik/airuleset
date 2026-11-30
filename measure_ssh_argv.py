"""Which hosts an ssh-family argv talks to (#1419 measurement gate).

One parser for the two readers of the measurement registry: the rig ssh hook
(hooks/rig_ssh_guard.py, a Bash command's tokens) and ``measure preflight``
(cli_measure.box_processes, a live process's ``/proc/<pid>/cmdline``). Pure
functions, stdlib only.

``call_hosts(argv)`` -> ``(hosts, remote command text, push)`` for ``ssh`` /
``autossh`` (destination + ``-J`` / ``ProxyJump`` jump hosts), ``scp``,
``rsync``, ``sftp`` (``sshpass`` and its flags are stripped first). ``push`` is
True when only the LAST operand of an scp/rsync is remote: a copy TO the box,
the deploy direction, never a read of it.
"""
import ipaddress
import os
import re

SSH_LIKE = {"ssh", "autossh"}
SSH_TOOLS = SSH_LIKE | {"scp", "rsync", "sftp", "sshpass"}
SSH_VALUE_FLAGS = set("bcDEeFIiJLlmOopQRSWwBM")
SCP_VALUE_FLAGS = set("cDFiJloPSX")
SFTP_VALUE_FLAGS = set("BbcDFiJloPRSs")
RSYNC_VALUE_OPTS = {"-e", "--rsh", "--exclude", "--include", "--filter", "-f",
                    "--files-from", "--password-file", "--log-file", "--port", "-T",
                    "--temp-dir", "--partial-dir", "--chmod", "--chown", "-M",
                    "--remote-option", "--backup-dir", "--suffix", "--compare-dest",
                    "--copy-dest", "--link-dest", "--exclude-from", "--include-from"}
SSHPASS_VALUE_FLAGS = {"-p", "-f", "-d", "-P"}
SECRET_FLAGS = {"-p"}                    # sshpass -p <password>


def is_ip(text):
    try:
        ipaddress.ip_address(text)
    except ValueError:
        return False
    return True


def flag_args(args, value_flags):
    """Index of the first positional of an ssh/scp-style argv whose
    single-letter flags in ``value_flags`` take a value."""
    i = 0
    while i < len(args):
        t = args[i]
        if t == "--":
            return i + 1
        if not t.startswith("-") or t == "-":
            return i
        letters = t[1:]
        for k, ch in enumerate(letters):
            if ch in value_flags:
                if k == len(letters) - 1:
                    i += 1                     # the value is the next token
                break
        i += 1
    return i


def host_of(spec):
    """``user@host`` / ``ssh://user@host:port`` / ``[v6]`` / bare v6 -> host
    (a hostname's trailing root dot dropped: ``strih.`` is ``strih``)."""
    spec = re.sub(r"^[a-z]+://", "", spec).rsplit("@", 1)[-1]
    if spec.startswith("["):
        return spec[1:spec.find("]")] if "]" in spec else spec
    if is_ip(spec):
        return spec
    return spec.split("/", 1)[0].split(":", 1)[0].rstrip(".")


def remote_spec_host(tok):
    """The host of an scp/rsync/sftp operand naming a remote (``host:path``,
    ``user@host::mod``, ``rsync://host/``, ``[v6]:path``), else None."""
    if re.match(r"^(rsync|scp|sftp)://", tok):
        return host_of(tok)
    if tok.startswith(("/", "./", "../", "~")):
        return None
    if "[" in tok and "]:" in tok:
        return tok[tok.index("[") + 1:tok.index("]")]
    if ":" not in tok:
        return None
    return tok.split(":", 1)[0].rsplit("@", 1)[-1].rstrip(".")


def jump_hosts(args):
    """Hosts of ``-J a,b`` / ``-Ja`` / ``-o ProxyJump=a`` / ``-oProxyJump=a``."""
    out = []
    for k, t in enumerate(args):
        val = None
        if t == "-J" and k + 1 < len(args):
            val = args[k + 1]
        elif t.startswith("-J") and len(t) > 2:
            val = t[2:]
        else:
            opt = args[k + 1] if t == "-o" and k + 1 < len(args) else (
                t[2:] if t.startswith("-o") else "")
            if opt.lower().startswith("proxyjump="):
                val = opt.split("=", 1)[1]
        if val:
            out += [host_of(h) for h in val.split(",") if h]
    return out


def strip_sshpass(argv):
    i = 1
    while i < len(argv) and argv[i].startswith("-"):
        i += 2 if argv[i] in SSHPASS_VALUE_FLAGS else 1
    return argv[i:]


def _copy_hosts(operands):
    remote = [(k, remote_spec_host(t)) for k, t in enumerate(operands)]
    hosts = [h for _k, h in remote if h]
    push = bool(hosts) and all(k == len(operands) - 1 for k, h in remote if h)
    return hosts, push


def call_hosts(argv):
    """``(hosts, remote command text, push)`` of one ssh-family argv."""
    if argv and os.path.basename(argv[0]) == "sshpass":
        argv = strip_sshpass(argv)
    if not argv:
        return [], "", False
    base, args = os.path.basename(argv[0]), argv[1:]
    if base in SSH_LIKE:
        i = flag_args(args, SSH_VALUE_FLAGS)
        dest = [host_of(args[i])] if i < len(args) else []
        return dest + jump_hosts(args[:i]), " ".join(args[i + 1:]), False
    if base == "scp":
        i = flag_args(args, SCP_VALUE_FLAGS)
        hosts, push = _copy_hosts(args[i:])
        return hosts + jump_hosts(args[:i]), "", push
    if base == "rsync":
        operands, i = [], 0
        while i < len(args):
            if args[i] in RSYNC_VALUE_OPTS:
                i += 2
                continue
            if not args[i].startswith("-"):
                operands.append(args[i])
            i += 1
        hosts, push = _copy_hosts(operands)
        return hosts, "", push
    if base == "sftp":
        i = flag_args(args, SFTP_VALUE_FLAGS)
        if i >= len(args):
            return [], "", False
        return [remote_spec_host(args[i]) or host_of(args[i])] + jump_hosts(args[:i]), "", False
    return [], "", False


def shown(argv, limit=200):
    """An argv for display: secrets masked, length capped."""
    out, hide = [], False
    for t in argv:
        if hide:
            out.append("***")
            hide = False
            continue
        hide = t in SECRET_FLAGS and os.path.basename(argv[0]) == "sshpass"
        out.append(re.sub(r"(?i)(--password[^=]*=).*", r"\1***", t))
    return " ".join(out)[:limit]
