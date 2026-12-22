"""Files that belong to one box (issues 1528, 1529): `host-files/<name>/` mirrors its root.

The root step of a push (`cli_disk_guard_root`, through `cli_host_autorecover`) writes
each file when it differs, applies a `sysctl.d` file when it changed or a value differs, and
enables and restarts a service that changed, stopped or is not enabled. It never reboots: a
`modprobe.d` or udev file counts from the next boot, and a `modprobe.d` file newer than the
boot image is put into it, because a driver loaded from there reads its copy. The read-back fails the push when one
of these is still not as declared.
"""
import re
import shlex
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent / "host-files"
_VALUE_RE = re.compile(r"^\s*([a-z0-9_.]+)\s*=\s*(\S+)\s*$", re.M)


def tree(host):
    """[(path on the box, text)] of the box's own files; [] for a box without any."""
    base = ROOT_DIR / host
    return [("/" + str(p.relative_to(base)), p.read_text(encoding="utf-8"))
            for p in sorted(base.rglob("*")) if p.is_file()]


def _is_service(path):
    return path.startswith("/etc/systemd/system/") and path.endswith(".service")


def _is_sysctl(path):
    return path.startswith("/etc/sysctl.d/")


def _values_differ(text):
    """Shell condition: a value of this sysctl.d file is not in force."""
    return " || ".join('[ "$(sysctl -n %s 2>/dev/null)" != %s ]' % (k, shlex.quote(v))
                       for k, v in _VALUE_RE.findall(text)) or "false"


def _service_down(name):
    """Shell condition: this service does not run or would not start at boot."""
    return "! systemctl is-active -q %s || ! systemctl is-enabled -q %s" % ((shlex.quote(name),) * 2)


def build_step(host, heredoc_mark, root=""):
    """The apply-script step; a failure is kept in HF_FAIL for the read-back."""
    parts = ['HF_FAIL=""', 'hf_units=""', 'hf_boot=""']
    for path, text in tree(host):
        dest = shlex.quote(root + path)
        parts.append("DGROOT_WROTE=\"\"\n_install %s 0644 <<'%s' || HF_FAIL=1\n%s%s"
                     % (dest, heredoc_mark, text, heredoc_mark))
        if _is_service(path):
            name = Path(path).name
            parts.append('if [ -n "$DGROOT_WROTE" ] || %s; then hf_units="$hf_units %s"; fi'
                         % (_service_down(name), shlex.quote(name)))
        elif path.startswith("/etc/modprobe.d/"):
            parts.append("[ ! %s -nt %s ] || hf_boot=1" % (dest, shlex.quote(root + "/boot/initrd.img")))
        elif _is_sysctl(path):
            parts.append('if [ -n "$DGROOT_WROTE" ] || %s; then sysctl -p %s >/dev/null || HF_FAIL=1; fi'
                         % (_values_differ(text), dest))
    parts.append('[ -z "$hf_boot" ] || update-initramfs -u >/dev/null || HF_FAIL=1')
    parts.append('if [ -n "$hf_units" ]; then\n'
                 "    { systemctl daemon-reload && systemctl enable $hf_units && systemctl restart $hf_units; } "
                 "|| HF_FAIL=1\nfi")
    return "\n".join(parts)


def build_readback(host):
    """Sets the apply script's `fail` when a file, a service or a value is not as declared."""
    files = tree(host)
    fail = '{ echo "  ⚠ HOST-FILES VERIFY FAIL: %s" >&2; fail=1; }'
    parts = ['[ -z "$HF_FAIL" ] || ' + fail % "a file or service could not be applied"]
    for path, text in files:
        if _is_service(path):
            name = Path(path).name
            parts.append("if %s; then %s; fi" % (_service_down(name), fail % (name + " is not active and enabled")))
        elif _is_sysctl(path):
            parts += ['[ "$(sysctl -n %s 2>/dev/null)" = %s ] || %s' % (k, shlex.quote(v), fail % (k + " is not " + v))
                      for k, v in _VALUE_RE.findall(text)]
    parts.append('echo "  host-files: %d files of %s checked"' % (len(files), host))
    return "\n".join(parts)
