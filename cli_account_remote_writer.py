"""Declared remote config writers of a project account (#1348, owner 4.12.2026).

``SERVICE_ACCOUNTS[acct]["remote_writers"]`` lets ONE outside ssh key read and
write ONE declared file of the account and run nothing else, through a forced
command (what the file says is the key holder's: an MCP config can name a
stdio server the account's Claude starts) (validated in
``cli_account_policy.validate_remote_writers``). First user: remoteos-mcp's
``sync-configs`` (newlevel@dev1) writes ``~/.claude/mcp-configs/pz-server.mcp.json``
on pz-server@subdev.

Root bootstrap step 3d-rw installs, root-owned and checked like a #1308 sudo
``-f`` file (owner root, not group/other-writable, no symlink up to ``/``):

* ``/usr/local/lib/airuleset/remote-config-writer`` (0755) = ``remote_config_writer.py``,
  the wrapper that accepts only the read/write argv shapes for the declared path;
* ``/usr/local/lib/airuleset/remoteos-fileops.py`` (0644) = ``vendor/remoteos_fileops.py``,
  remoteos ``src/remoteos/gateway/fileops.py`` at commit bd16da6f, VENDORED with its
  sha256 pinned here and re-checked by the root script before it installs anything.
  Vendored, not fetched at render time: the render stays offline and
  reproducible, a remoteos change cannot reach root unseen, and the pin is
  test-locked (a new version = a reviewed commit here that bumps both);
* ``/etc/airuleset/remote-writers/<acct>`` (0644) = the declared paths, one per line.

``key_lines`` renders the ``restrict,command="<wrapper> <acct>"`` authorized_keys
lines (no pty, no forwarding). An account whose declaration is gone loses its
``remote-writers`` file at the next bootstrap on that host, so the wrapper
refuses it even if an old key line survived. Stdlib only.
"""
import hashlib
import os
import re

import cli_account_hardening as hardening

REPO_DIR = os.path.dirname(os.path.abspath(__file__))
WRAPPER_SOURCE = os.path.join(REPO_DIR, "remote_config_writer.py")
FILEOPS_SOURCE = os.path.join(REPO_DIR, "vendor", "remoteos_fileops.py")
# remoteos-mcp src/remoteos/gateway/fileops.py at bd16da6fe728245984ce663447fc0521e8c1a5b4
FILEOPS_SHA256 = "3c3af914ab7b651af3e7d82768ef274a3fb4dc7d3d31dc4959f26d9c0898c3eb"

LIB_DIR = "/usr/local/lib/airuleset"
WRAPPER_PATH = LIB_DIR + "/remote-config-writer"
FILEOPS_PATH = LIB_DIR + "/remoteos-fileops.py"
CONF_DIR = "/etc/airuleset/remote-writers"

PATH_RE = re.compile(r"~/\.claude/mcp-configs/[A-Za-z0-9_-][A-Za-z0-9_.-]*\.mcp\.json")
_HEREDOC = "AIRULESET_REMOTE_WRITER_EOF"


def _read(path):
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def fileops_source():
    """The vendored fileops bytes as text; ValueError when the pin does not hold."""
    text = _read(FILEOPS_SOURCE)
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    if digest != FILEOPS_SHA256:
        raise ValueError("vendor/remoteos_fileops.py sha256 %s != pinned %s"
                         % (digest, FILEOPS_SHA256))
    return text


def key_lines(account, spec):
    """The forced-command authorized_keys line of every declared writer."""
    lines = ['restrict,command="%s %s" %s' % (WRAPPER_PATH, account, w["key"])
             for w in spec.get("remote_writers") or []]
    return list(dict.fromkeys(lines))   # #1431: one key for several paths = one line


def keep_accounts(host, declared_writers):
    """The 3d-rw keep-list of ``host``: its declared writer accounts plus
    ``newlevel`` where ``NEWLEVEL_REMOTE_WRITERS`` names the host (#1431), so a
    project bootstrap never removes newlevel's file (nor the reverse)."""
    import cli_account_policy as policy
    keep = set(declared_writers)
    if host in policy.NEWLEVEL_REMOTE_WRITERS:
        keep.add("newlevel")
    return sorted(keep)


def _install_file(text, dest, mode, digest):
    if _HEREDOC in text or not text.endswith("\n"):
        raise ValueError("%s: content holds the heredoc delimiter or lacks a final newline" % dest)
    return ('RW_TMP=$(mktemp)\n'
            "cat > \"$RW_TMP\" << '%s'\n%s%s\n"
            'if [ "$(sha256sum < "$RW_TMP" | cut -c1-64)" != "%s" ]; then\n'
            '    echo "ERROR: %s: content sha256 mismatch, nothing installed" >&2; rm -f "$RW_TMP"; exit 1\n'
            "fi\n"
            'install -m %s "$RW_TMP" "%s"\nchown root:root "%s"\nrm -f "$RW_TMP"\n'
            % (_HEREDOC, text, _HEREDOC, digest, dest, mode, dest, dest))


def render_step(account, spec, writer_accounts, root=""):
    """Step 3d-rw. ``writer_accounts`` = the accounts of this host that declare
    a writer: a ``remote-writers`` file of any other account is removed.
    ``root`` prefixes every TARGET path (a test's fake root); the installed
    content is never changed by it."""
    keep = " ".join(sorted(set(writer_accounts)))
    lib, conf_dir = root + LIB_DIR, root + CONF_DIR
    out = ("\n# 3d-rw. Remote config writers (#1348)\n"
           "RW_KEEP=' %s '\n"
           'if [ -d "%s" ]; then\n'
           '    for f in "%s"/*; do\n'
           '        [ -f "$f" ] && [ ! -L "$f" ] || continue\n'
           '        case "$RW_KEEP" in *" ${f##*/} "*) continue ;; esac\n'
           '        rm -f "$f"; echo "  remote writer: removed retired ${f##*/}"\n'
           "    done\n"
           "fi\n" % (keep, conf_dir, conf_dir))
    writers = spec.get("remote_writers") or []
    if not writers:
        return out + 'echo "  remote writer: none declared for $ACCOUNT"\n'
    wrapper = _read(WRAPPER_SOURCE)
    paths = sorted({w["path"] for w in writers})
    conf = "".join(p + "\n" for p in paths)
    targets = [root + WRAPPER_PATH, root + FILEOPS_PATH, "%s/%s" % (conf_dir, account)]
    out += ("for D in %s %s; do\n"
            '    [ -d "$D" ] || install -d -m 0755 "$D"\n'
            '    chown root:root "$D"\n'
            "done\n" % (lib, conf_dir))
    out += hardening.render_root_path_check([lib, conf_dir], "remote writer")   # before any install
    out += _install_file(fileops_source(), targets[1], "0644", FILEOPS_SHA256)
    out += _install_file(wrapper, targets[0], "0755",
                         hashlib.sha256(wrapper.encode("utf-8")).hexdigest())
    out += _install_file(conf, targets[2], "0644",
                         hashlib.sha256(conf.encode("utf-8")).hexdigest())
    out += hardening.render_root_path_check(targets, "remote writer")
    return out + 'echo "  remote writer: %d key(s) for %s"\n' % (len(writers), ", ".join(paths))
