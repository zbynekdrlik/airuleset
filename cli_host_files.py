"""Files that belong to one box (issues 1528, 1529): `host-files/<name>/` mirrors its root.

The root step of a push (`cli_disk_guard_root`, through `cli_host_autorecover`) writes
each file when it differs, applies a changed `sysctl.d` file, and enables and restarts a
changed service. It never reboots: a `modprobe.d` or udev file counts from the next boot.
The read-back fails the push when a service of the tree is not active or a value differs.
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


def build_step(host, heredoc_mark, root=""):
    """The apply-script step; a failure is kept in HF_FAIL for the read-back."""
    parts = ['HF_FAIL=""', 'hf_units=""']
    for path, text in tree(host):
        dest = shlex.quote(root + path)
        parts.append("DGROOT_WROTE=\"\"\n_install %s 0644 <<'%s' || HF_FAIL=1\n%s%s"
                     % (dest, heredoc_mark, text, heredoc_mark))
        if _is_service(path):
            parts.append('[ -z "$DGROOT_WROTE" ] || hf_units="$hf_units %s"' % shlex.quote(Path(path).name))
        elif _is_sysctl(path):
            parts.append('[ -z "$DGROOT_WROTE" ] || sysctl -p %s >/dev/null || HF_FAIL=1' % dest)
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
            parts.append("systemctl is-active -q %s || %s" % (shlex.quote(name), fail % (name + " is not active")))
        elif _is_sysctl(path):
            parts += ['[ "$(sysctl -n %s 2>/dev/null)" = %s ] || %s' % (k, shlex.quote(v), fail % (k + " is not " + v))
                      for k, v in _VALUE_RE.findall(text)]
    parts.append('echo "  host-files: %d files of %s checked"' % (len(files), host))
    return "\n".join(parts)
