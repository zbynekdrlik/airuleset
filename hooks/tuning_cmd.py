"""Is a shell text a TUNING WRITE on the box it runs on? (#1490, owner 16.12.2026)

``hooks/rig_ssh_guard.py`` leg (c) asks this of every remote command (and
heredoc body fed to ssh) that reaches a declared rig box with a tuning history.
A tuning write changes CPU / IRQ placement, priority, NIC rings / queues /
coalescing or a kernel / cgroup knob; a read of the same thing is not one.

Judged per command after the shared shell layer (``split_segments``,
``tokens``, ``strip_prefix``), never by a regex over the raw text (review 1:
quoted PIDs, redirections and newlines broke that both ways):

- ``taskset`` / ``chrt``: a write needs a second positional (mask + pid,
  priority + pid, or a launched command) or a scheduling policy option;
  ``taskset -p PID`` and ``chrt -p PID`` are reads.
- ``renice``, a ``nice`` / ``ionice`` prefix, ``numactl`` binding, ``tuna``,
  ``tuned-adm profile X``, ``irqbalance`` control (``systemctl``, ``service``,
  ``pkill``), ``sysctl -w`` / ``key=value`` / ``-p``, ``ethtool`` set options,
  ``cpupower *-set``, ``grubby`` / ``kernelstub`` argument edits,
  ``ip link set … txqueuelen``, ``tc qdisc|class|filter add|change|…``.
- A write (``>``, ``>>``, ``tee``, ``dd of=``, ``cp`` / ``mv`` / ``install``,
  ``sed -i``, ``cat > F <<EOF``) to a tuning path (``smp_affinity``,
  ``rps_cpus``, ``/proc/sys/``, ``cpuset.cpus``, ``/etc/sysctl.d/`` …), or to a
  unit / grub config whose content sets a CPU / scheduling knob.

Accepted residuals: a script file run on the box, a file copied there by scp /
rsync and installed later, a tool this list does not know.
"""
import os
import re

from guard_shell_cmd import SHELLS, shell_script, split_heredocs, strip_prefix, tokens
from vault_guard_shell import split_segments

MAX_DEPTH = 4
POLICY_LONG = {"--batch", "--deadline", "--fifo", "--idle", "--other", "--rr", "--ext"}
CHRT_VALUE = {"-T", "--sched-runtime", "-P", "--sched-period", "-D", "--sched-deadline"}
ETHTOOL_SET = {
    "-s", "--change", "-C", "--coalesce", "-G", "--set-ring", "-K", "--features", "--offload",
    "-L", "--set-channels", "-A", "--pause", "-X", "--set-rxfh-indir", "--rxfh", "-N", "-U",
    "--config-ntuple", "--config-nfc", "-E", "--change-eeprom", "-f", "--flash", "-r",
    "--negotiate", "--set-priv-flags", "--set-eee", "--set-tunable", "--set-phy-tunable",
    "--set-fec", "-W", "--set-dump"}
IRQB_VERBS = {"stop", "start", "restart", "reload", "disable", "enable", "mask", "unmask",
              "kill", "try-restart", "reload-or-restart"}
TUNA_SET = {"-i", "--isolate", "-I", "--include", "-m", "--move", "-p", "--priority", "-x",
            "--spread", "isolate", "include", "move", "priority", "spread", "apply"}
NUMA_READ = {"-s", "--show", "-H", "--hardware", "-h", "--help", "-V", "--version"}
READ_ONLY_ARGS = {"-h", "--help", "-V", "--version"}
# a write to one of these is a tuning change whatever it writes
TUNING_PATH = re.compile(
    r"smp_affinity|rps_cpus|xps_cpus|xps_rxqs|rps_flow_cnt|/proc/sys/|scaling_governor"
    r"|scaling_m(?:in|ax)_freq|energy_performance_preference|cpuset\.(?:cpus|mems)"
    r"|/cpu\d+/online|/cpuidle/.*/disable|napi_defer_hard_irqs|gro_flush_timeout"
    r"|/etc/sysctl\.(?:d/|conf)|/etc/default/irqbalance|/etc/tuned/|/cpu\.(?:max|weight)")
# a write here is one only when its content sets a knob (KNOB)
CONFIG_PATH = re.compile(r"\.(?:service|slice|scope)\.d/|/etc/systemd/system\.conf"
                         r"|/etc/systemd/system/[^/]+\.(?:service|slice)$|/etc/default/grub"
                         r"|/etc/kernel/cmdline")
# `\n` in a printf / echo -e argument is the usual line start of a drop-in key
KNOB = re.compile(r"(?:(?<![A-Za-z0-9_])|(?<=\\n))(?:Startup)?(?:CPUAffinity|AllowedCPUs"
                  r"|CPUSchedulingPolicy|CPUSchedulingPriority|CPUSchedulingResetOnFork|Nice"
                  r"|IOSchedulingClass|IOSchedulingPriority|NUMAPolicy|NUMAMask|isolcpus"
                  r"|nohz_full|rcu_nocbs|irqaffinity|IRQBALANCE_BANNED_CPU[A-Z]*)=")
REDIR = re.compile(r"^(?:\d*|&)(>>?|>\||<<?<?|>&|<&)(.*)$")


def split_redirections(args, joined=True):
    """``(plain args, output targets)``: ``2>/dev/null``, ``> F``, ``2>&1``
    are no positionals; ``x>/sys/…`` (no spaces) still names its target unless
    ``joined`` is off (an ssh argv, where a word with ``>`` is quoted remote text)."""
    plain, targets, i = [], [], 0
    while i < len(args):
        a = args[i]
        m = REDIR.match(a)
        if m:
            op, rest = m.groups()
            if not rest and op not in (">&", "<&") and i + 1 < len(args):
                i += 1
                rest = args[i]
            if op.startswith(">") and op != ">&" and not rest.startswith("&"):
                targets.append(rest)
        elif joined and ">" in a and not a.startswith("-"):
            targets.append(a.split(">", 1)[1].lstrip(">|"))
            plain.append(a.split(">", 1)[0])
        else:
            plain.append(a)
        i += 1
    return plain, targets


def _positionals(args, value_opts=()):
    out, i = [], 0
    while i < len(args):
        if args[i] in value_opts:
            i += 2
            continue
        if not args[i].startswith("-") or args[i] == "-":
            out.append(args[i])
        i += 1
    return out


def _file_targets(base, args):
    """Files a command writes besides its redirections."""
    if base == "tee":
        return _positionals(args)
    if base == "dd":
        return [a[3:] for a in args if a.startswith("of=")]
    if base in ("cp", "mv", "install", "ln", "rsync"):
        pos = _positionals(args, {"-t", "--target-directory", "-m", "--mode", "-o", "-g"})
        return pos[-1:] if len(pos) > 1 else []
    if base == "sed" and any(a.startswith("-i") or a.startswith("--in-place") for a in args):
        return _positionals(args, {"-e", "--expression", "-f", "--file"})
    return []


def _tuning_tool(base, args, text):
    pos = _positionals(args)
    if base == "taskset":
        return len(pos) >= 2
    if base == "chrt":
        policy = any(a in POLICY_LONG or a in CHRT_VALUE or a == "-R"
                     or re.match(r"^-[a-zA-Z]*[bdfior][a-zA-Z]*$", a) for a in args)
        return policy or len(_positionals(args, CHRT_VALUE)) >= 2
    if base == "renice":
        return bool(args) and not set(args) <= READ_ONLY_ARGS
    if base == "numactl":
        return bool(args) and not set(args) <= NUMA_READ
    if base == "tuna":
        return any(a in TUNA_SET or a.split("=", 1)[0] in TUNA_SET for a in args)
    if base == "tuned-adm":
        return pos[:1] in (["off"], ["auto_profile"]) or (pos[:1] == ["profile"] and len(pos) > 1)
    if base == "systemctl":
        if pos[:1] == ["set-property"]:
            return bool(KNOB.search(" ".join(pos)))
        return bool(pos) and pos[0] in IRQB_VERBS and any(
            p.startswith("irqbalance") for p in pos[1:])
    if base == "service":
        return len(pos) > 1 and pos[0].startswith("irqbalance") and pos[1] in IRQB_VERBS
    if base in ("pkill", "killall"):
        return any("irqbalance" in a for a in pos)
    if base == "irqbalance":
        return not set(args) <= READ_ONLY_ARGS
    if base == "sysctl":
        return any(a in ("--write", "--load", "--system") or "=" in a and not a.startswith("-")
                   or re.match(r"^-[a-zA-Z]*[wp][a-zA-Z]*$", a) for a in args)
    if base == "ethtool":
        return any(a in ETHTOOL_SET for a in args)
    if base == "cpupower":
        return any(p in ("frequency-set", "idle-set", "set") for p in pos)
    if base == "grubby":
        return any(a.startswith(("--args", "--remove-args")) for a in args)
    if base == "kernelstub":
        return any(a.split("=", 1)[0] in ("-a", "--add-options", "-d", "--delete-options")
                   for a in args)
    if base == "ip":
        return pos[:2] == ["link", "set"] and any(
            p in ("txqueuelen", "qlen", "gso_max_size", "gro_max_size") for p in pos)
    if base == "tc":
        return len(pos) > 1 and pos[0] in ("qdisc", "class", "filter") and pos[1] in (
            "add", "change", "replace", "del", "delete", "link")
    return False


def _writes_tuning(targets, content):
    return any(TUNING_PATH.search(t) or CONFIG_PATH.search(t) and KNOB.search(content)
               for t in targets)


def tuning_in(text, depth=0):
    """True when ``text`` (a command line or script run on the box) writes a
    tuning setting."""
    if depth > MAX_DEPTH or not text:
        return False
    body, docs = split_heredocs(text)
    for opener, doc in docs:
        segs = split_segments(opener) if opener.strip() else []
        tk = strip_prefix(tokens(segs[-1][0])) if segs else []
        if not tk:
            continue
        if os.path.basename(tk[0]) in SHELLS and shell_script(tk) is None:
            if tuning_in(doc, depth + 1):
                return True
            continue
        base = os.path.basename(tk[0])
        plain, targets = split_redirections(tk[1:])
        if _writes_tuning(targets + _file_targets(base, plain), doc):
            return True
    for seg, _term in split_segments(body):
        raw = tokens(seg)
        tk = strip_prefix(raw)
        if not tk:
            continue
        if any(os.path.basename(t) in ("nice", "ionice") for t in raw[:len(raw) - len(tk)]):
            return True                      # a launch at a changed priority
        inner = shell_script(tk)
        if inner is not None:
            if tuning_in(inner, depth + 1):
                return True
            continue
        base = os.path.basename(tk[0])
        plain, targets = split_redirections(tk[1:])
        if _writes_tuning(targets + _file_targets(base, plain), text):
            return True
        if _tuning_tool(base, plain, text):
            return True
    return False
