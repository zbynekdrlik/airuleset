"""#1432 (decided by main, 4.12.2026): project accounts on subdev get the stream quota.

The #950/#1140 quota loops cap only homes whose box-class marker says
`shared-stream`; a project account on subdev is class `workstation`, so its
home was uncapped on a disk that hit 95 % (13.11.). A project account is now
capped too, recognised by the ROOT-owned adoption marker its bootstrap writes
(`/etc/airuleset/project-accounts/<user>`), never a file the account owns, and
it stays out of the stream table. Runs the rendered hourly ceiling script under
stateful stubs, like tests/test_quota_fair_share_1315.py.
"""
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import cli_account_hardening  # noqa: E402
import cli_fleet  # noqa: E402
import cli_resource_guards as crg  # noqa: E402

G = 1024 * 1024  # 1 GiB in KiB


def _run(td, streams, projects, plain, used_kib=G, avail_kib=1024 * G, symlinked=()):
    log = os.path.join(td, "calls.log")
    state = os.path.join(td, "limits")
    bindir = os.path.join(td, "bin")
    markers = os.path.join(td, "project-accounts")
    for d in (state, bindir, markers):
        os.makedirs(d)
    users = list(streams) + list(projects) + list(plain)
    for u in users:
        os.makedirs(os.path.join(td, "home", u, ".claude"))
    for u in streams:
        with open(os.path.join(td, "home", u, ".claude", "airuleset-box-class"), "w") as f:
            f.write("shared-stream\n")
    for u in symlinked:   # a marker that is a symlink (to a regular file) never counts
        decoy = os.path.join(td, "decoy-" + u)
        open(decoy, "w").close()
        os.symlink(decoy, os.path.join(markers, u))
    for u in projects:
        with open(os.path.join(td, "home", u, ".claude", "airuleset-box-class"), "w") as f:
            f.write("workstation\n")
        with open(os.path.join(markers, u), "w") as f:
            f.write("created by airuleset account-bootstrap (#1184)\n")
    rows = "".join('lim=$(cat %s/%s 2>/dev/null || echo "0 0"); '
                   'echo "%s  --  %d $lim  0 0 0"\n' % (state, u, u, used_kib) for u in users)
    stubs = {
        "setquota": ('echo "setquota $*" >> %s\n'
                     '[ "$1" = -u ] && echo "$3 $4" > %s/"$2"\nexit 0' % (log, state)),
        "repquota": rows,
        "df": 'echo "  Avail"; echo "  %d"' % avail_kib,
        "systemctl": 'echo "systemctl $*" >> %s' % log,
    }
    for name, body in stubs.items():
        p = os.path.join(bindir, name)
        with open(p, "w") as f:
            f.write("#!/usr/bin/env bash\n" + body + "\n")
        os.chmod(p, 0o755)
    aq = os.path.join(td, "aquota.user")
    open(aq, "w").close()
    script = crg.render_quota_ceiling_script()
    script = script.replace("/aquota.user", aq)
    script = script.replace("/home/*", "%s/home/*" % td)
    script = script.replace(cli_account_hardening.MARKER_DIR, markers)
    script = script.replace(crg.QUOTA_LOCK_PATH, os.path.join(td, "q.lock"))
    script = script.replace("flock -w %d" % crg.QUOTA_LOCK_WAIT_S, "flock -w 1")
    path = os.path.join(td, "ceiling.sh")
    with open(path, "w") as f:
        f.write(script)
    env = dict(os.environ, PATH=bindir + ":" + os.environ.get("PATH", ""))
    r = subprocess.run(["bash", path], env=env, capture_output=True, text=True, timeout=30)
    hard = {}
    for ln in open(log).read().splitlines() if os.path.exists(log) else ():
        parts = ln.split()
        if parts[:2] == ["setquota", "-u"]:
            hard[parts[2]] = (int(parts[3]), int(parts[4]))
    return r, hard


class TestProjectAccountQuota(unittest.TestCase):

    def test_a_project_account_is_capped_like_a_stream(self):
        with tempfile.TemporaryDirectory() as td:
            r, lim = _run(td, ["david3"], ["sn-patrik"], ["someone"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("sn-patrik", lim)
        self.assertEqual(lim["sn-patrik"], lim["david3"])   # same limits as a stream
        self.assertNotIn("someone", lim)                     # an unmarked home stays out
        self.assertIn("quota: sn-patrik verified", r.stdout)

    def test_the_project_account_takes_an_equal_share_of_the_free_space(self):
        # #1315: the fs bound is split over every capped home; 2 homes -> half each
        with tempfile.TemporaryDirectory() as td:
            _r, two = _run(td, ["david3"], ["sn-patrik"], [], avail_kib=20 * G)
        with tempfile.TemporaryDirectory() as td:
            _r, one = _run(td, ["david3"], [], [], avail_kib=20 * G)
        self.assertLess(two["david3"][1], one["david3"][1])

    def test_a_marker_the_account_could_write_never_counts(self):
        # only the root-owned adoption marker counts: an account-owned decoy in
        # its own home, or a symlinked marker, leaves the home uncapped
        with tempfile.TemporaryDirectory() as td:
            os.makedirs(os.path.join(td, "home", "sn-david", ".claude"))
            open(os.path.join(td, "home", "sn-david", ".claude", "project-account"), "w").close()
            _r, lim = _run(td, ["david3"], [], ["sn-patrik"], symlinked=["sn-patrik"])
        self.assertIn("david3", lim)
        self.assertNotIn("sn-david", lim)
        self.assertNotIn("sn-patrik", lim)

    def test_the_marker_dir_matches_the_bootstrap(self):
        import cli_resource_guards_quota as q
        self.assertEqual(q.PROJECT_ACCOUNT_MARKER_DIR, cli_account_hardening.MARKER_DIR)

    def test_project_accounts_stay_out_of_the_stream_table(self):
        for acct in ("pz-server", "pz-forecast", "sn-patrik", "sn-david"):
            self.assertNotIn(acct, cli_fleet.AUTHORITY_BY_USER)


if __name__ == "__main__":
    unittest.main()
