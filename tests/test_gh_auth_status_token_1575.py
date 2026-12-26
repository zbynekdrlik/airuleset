"""#1575: `gh auth status` through the account's gh wrapper shows no token.

gh hides what follows a token's LAST underscore. The App tokens of the project accounts hold base64url text with
underscores of its own: of 390 characters 319 stood in the transcript of every session that ran the preflight.
"""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

import cli_gh_rate  # noqa: E402

SECRET = "123456_eyJhbGciOi.JSUzI1-NiIs_InR5cCI6"
FAKE_GH = """#!/usr/bin/env bash
case " $* " in *" status "*) [ "$1" = api ] || said=1 ;; esac
if [ -n "$said" ]; then
  echo "github.com"
  echo "  - Active account: true"
  echo "  - Token: ghs_%(s)s****** (GH_TOKEN)"
  echo "  X the token github_pat_%(s)s is invalid" >&2
  exit 1
fi
echo "out $*"; echo "err" >&2; exit 3
""" % {"s": SECRET}


class ThroughTheWrapper(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.gh = self.script("real/gh", FAKE_GH)

    def script(self, name, text):
        p = self.home / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        p.chmod(0o755)
        return p

    def run_gh(self, *args, upstream=None, observe=False, poller=False):
        w = self.script("bin/gh", cli_gh_rate.wrapper_script(
            str(self.gh), "/bin/true", "/dev/null", upstream=str(upstream or self.gh), observe=observe))
        env = {"HOME": str(self.home), "PATH": "%s:%s:/usr/bin:/bin" % (w.parent, self.gh.parent)}
        if poller:
            env[cli_gh_rate.POLLER_ENV] = "1"
        return subprocess.run([str(w), *args], env=env, capture_output=True, text=True, timeout=30)

    def assert_hidden(self, r):
        said = r.stdout + r.stderr
        for part in SECRET.replace(".", "_").replace("-", "_").split("_"):
            self.assertNotIn(part, said)
        self.assertEqual(r.returncode, 1)
        for kept in ("github.com", "Active account: true", "Token: ghs_", "(GH_TOKEN)", "is invalid"):
            self.assertIn(kept, said)

    def test_no_part_of_the_token_is_shown(self):
        self.assert_hidden(self.run_gh("auth", "status"))
        self.assert_hidden(self.run_gh("auth", "status", "--show-token"))
        self.assert_hidden(self.run_gh("auth", "--show-token=true", "status"))
        self.assert_hidden(self.run_gh("--hostname=github.com", "auth", "status"))
        self.assert_hidden(self.run_gh("auth", "-h", "github.com", "status"))

    def test_the_newer_ghs_json_stays_json(self):
        self.gh = self.script("real/gh", "#!/bin/bash\necho '{\"token\":\"ghs_%s\",\"state\":\"ok\"}'\n" % SECRET)
        said = json.loads(self.run_gh("auth", "status", "--json", "hosts", "--show-token").stdout)
        self.assertEqual(said, {"token": "ghs_****", "state": "ok"})

    def test_every_form_of_a_token_is_hidden(self):
        for prefix in ("ghp_", "gho_", "ghu_", "ghs_", "ghr_", "github_pat_"):
            self.gh = self.script("real/gh", "#!/bin/bash\necho \"Token: '%s%s', and\"\n" % (prefix, SECRET))
            said = self.run_gh("auth", "status").stdout
            self.assertTrue(said.startswith("Token: '%s***" % prefix) and "123456" not in said, said)

    def test_nor_in_an_account_whose_token_comes_from_the_app_shim(self):
        shim = self.script("bin/gh-app-shim", '#!/usr/bin/env bash\nexport GH_TOKEN=x\nexec gh "$@"\n')
        self.assert_hidden(self.run_gh("auth", "status", upstream=shim, observe=True))
        self.assert_hidden(self.run_gh("auth", "status", upstream=shim, observe=True, poller=True))

    def test_every_other_call_is_untouched(self):
        r = self.run_gh("api", "status")
        self.assertEqual((r.stdout, r.stderr, r.returncode), ("out api status\n", "err\n", 3))


class WhatWeTellTheSessions(unittest.TestCase):
    def test_no_skill_or_rule_asks_for_the_command(self):
        said = [str(p.relative_to(REPO)) for d in ("skills", "modules", "rules", "agents")
                for p in (REPO / d).rglob("*.md") if "gh auth status" in p.read_text(encoding="utf-8")]
        self.assertEqual(said, [])


if __name__ == "__main__":
    unittest.main()
