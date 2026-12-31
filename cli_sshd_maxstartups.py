"""sshd ``MaxStartups`` drop-in for the #841 disk-guard ROOT apply (#1349).

A zero-import leaf: `cli_disk_guard_root.build_apply_script` embeds the step
and the read-back on every ``DISK_GUARD_ROOT_HOSTS`` box.

The controller logs in to many accounts of one box at once (the web terminal
opens all its tabs with the page). OpenSSH's default ``MaxStartups 10:30:100`` drops 30 % of new
unauthenticated connections above 10, so a project's own deploy that lands in
that window fails with ``kex_exchange_identification: Connection reset``.

  * ``sshd_config.d/90-airuleset-maxstartups.conf`` raises the pool and
    caps one source (``LIMITS``). OpenSSH 9.6 keeps the LAST
    ``MaxStartups`` it reads but the FIRST ``PerSourceMaxStartups`` (measured
    with ``sshd -T``), so the file sorts after the hand-made
    ``60-airuleset-maxstartups.conf`` on gk (#358, 30:30:150). The first
    rollout's ``50-`` file lost to it and is retired (only when it carries
    our marker). The read-back checks what ``sshd -T`` resolves, because a
    foreign file can still override either value.
  * ``sshd -t`` gates the reload: when it refuses a config this run changed,
    our file is put back as it was and the leg fails, so a broken file never
    waits for the next sshd restart.
  * ``systemctl reload ssh`` (SIGHUP, live sessions survive) runs ONLY when
    the file changed or the last reload did not land (a sha256 stamp in
    ``/run/airuleset``); otherwise nothing reloads.
  * The #985 ``60-airuleset-password.conf`` and every foreign file are never
    touched.
"""
import os
import shlex

SSHD_MAXSTARTUPS_PATH = "/etc/ssh/sshd_config.d/90-airuleset-maxstartups.conf"
# The first rollout's path (sorted before gk's 60- file, so it lost).
SSHD_MAXSTARTUPS_LEGACY_PATH = (
    "/etc/ssh/sshd_config.d/50-airuleset-maxstartups.conf")
LEGACY_MARKER = "# Managed by airuleset (#1349)"
# (MaxStartups, PerSourceMaxStartups). `many_logins` of DISK_GUARD_ROOT_HOSTS: dev1 alone, where two
# open pages of the web terminal are 82 logins at once (#1641). The public boxes (gk, subdev) stay
# narrow: a few strangers holding unfinished logins could take the whole pool.
LIMITS = {False: ("60:30:200", "30"), True: ("150:30:250", "120")}
# sha256 of the drop-in the running sshd last reloaded (wiped at boot).
SSHD_MAXSTARTUPS_STAMP = "/run/airuleset/sshd-maxstartups.reloaded"


def render_sshd_maxstartups_conf(many=False):
    """The drop-in's body: the managed marker on line 1, then both limits."""
    return (
        "# Managed by airuleset (#1349) — the controller opens many logins\n"
        "# at once; the default MaxStartups 10:30:100 dropped them.\n"
        "MaxStartups %s\n"
        "PerSourceMaxStartups %s\n"
        % LIMITS[bool(many)]
    )


def build_sshd_maxstartups_step(heredoc_mark, path=SSHD_MAXSTARTUPS_PATH,
                                stamp=SSHD_MAXSTARTUPS_STAMP, legacy=None, many=False):
    """The apply-script step: write the drop-in through the script's
    ``_install`` (which sets ``DGROOT_WROTE`` only when it replaced the file),
    gate it with ``sshd -t``, then reload when the file changed OR the reload
    stamp does not hold the file's sha256 (a reload that failed on an earlier
    run is retried; ``/run`` is wiped at boot, so at worst one extra reload).
    When sshd refuses the config and this run changed our file, the file is
    put back as it was (removed when there was none).
    Both, and a failed reload, set ``SSHD_MS_FAIL``. ``path``/``stamp`` exist
    for the execution tests (a scratch dir)."""
    qpath, qstamp = shlex.quote(path), shlex.quote(stamp)
    if legacy is None:
        legacy = os.path.join(os.path.dirname(path),
                              os.path.basename(SSHD_MAXSTARTUPS_LEGACY_PATH))
    qleg = shlex.quote(legacy)
    retire = (
        'if [ -f %s ] && head -n 1 %s | grep -qF %s; then\n'
        '    rm -f %s && DGROOT_WROTE=1 && '
        'echo "  disk-guard-root: retired %s (sorted before a 60- file)"\n'
        'fi\n' % (qleg, qleg, shlex.quote(LEGACY_MARKER), qleg, legacy))
    return (
        'SSHD_MS_FAIL=""\n'
        'DGROOT_WROTE=""\n' + retire +
        'sshd_ms_old=$(cat %s 2>/dev/null || true)\n' % qpath +
        "_install %s 0644 <<'%s'\n%s%s\n"
        'sshd_ms_sum=$( { sha256sum < %s | cut -d" " -f1; } 2>/dev/null || true)\n'
        'if sshd_t_out=$(sshd -t 2>&1); then\n'
        '    if [ -n "$DGROOT_WROTE" ] || [ "$(cat %s 2>/dev/null || true)" != '
        '"$sshd_ms_sum" ]; then\n'
        '        if systemctl reload ssh >/dev/null 2>&1; then\n'
        '            mkdir -p "$(dirname %s)" && printf "%%s\\n" "$sshd_ms_sum" > %s '
        '|| echo "  ⚠ disk-guard-root: sshd reload stamp not written (non-fatal)"\n'
        '            echo "  disk-guard-root: sshd reloaded (MaxStartups %s)"\n'
        '        else\n'
        '            echo "  ⚠ DISK-GUARD-ROOT: sshd reload failed" >&2\n'
        '            SSHD_MS_FAIL=1\n'
        '        fi\n'
        '    fi\n'
        'elif [ -n "$DGROOT_WROTE" ]; then\n'
        '    if [ -n "$sshd_ms_old" ]; then printf "%%s\\n" "$sshd_ms_old" > %s; else rm -f %s; fi\n'
        '    echo "  ⚠ DISK-GUARD-ROOT: sshd config test failed — %s put back, '
        'reload skipped: $(printf "%%s" "$sshd_t_out" | head -n 3)" >&2\n'
        '    SSHD_MS_FAIL=1\n'
        'else\n'
        '    echo "  ⚠ DISK-GUARD-ROOT: sshd config test failed on a config this '
        'run did not change (a foreign drop-in?) — reload skipped: '
        '$(printf "%%s" "$sshd_t_out" | head -n 3)" >&2\n'
        '    SSHD_MS_FAIL=1\n'
        'fi'
        % (qpath, heredoc_mark, render_sshd_maxstartups_conf(many), heredoc_mark,
           qpath, qstamp, qstamp, qstamp, LIMITS[bool(many)][0], qpath, qpath, path)
    )


def build_sshd_maxstartups_readback(many=False):
    """A failed step fails the apply, and what ``sshd -T`` resolves must be ours: a foreign file may
    override it. It parses the files, not the running daemon; the reload stamp covers the daemon."""
    pool, source = LIMITS[bool(many)]
    return (
        'if [ -n "$SSHD_MS_FAIL" ]; then fail=1; fi\n'
        'sshd_ms=$(sshd -T 2>/dev/null | grep -i "^maxstartups " || true)\n'
        'if [ "$sshd_ms" != "maxstartups %s" ]; then\n'
        '    echo "  ⚠ DISK-GUARD-ROOT VERIFY FAIL: configured sshd MaxStartups '
        '(sshd -T) is [${sshd_ms#maxstartups }], expected %s" >&2\n'
        '    fail=1\n'
        'fi\n'
        'sshd_ps=$(sshd -T 2>/dev/null | grep -i "^persourcemaxstartups " '
        '|| true)\n'
        'if [ "$sshd_ps" != "persourcemaxstartups %s" ]; then\n'
        '    echo "  ⚠ DISK-GUARD-ROOT VERIFY FAIL: configured sshd '
        'PerSourceMaxStartups (sshd -T) is [${sshd_ps#persourcemaxstartups }], '
        'expected %s" >&2\n'
        '    fail=1\n'
        'fi' % (pool, pool, source, source)
    )
