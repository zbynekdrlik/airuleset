"""#1461: `.secrets` in a jq program is a field of the answer (`gh api repos/o/r/actions/secrets`), not the
key folder; every way a jq or gh command could still open a file of that folder stays refused."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_vault_guard_glob_1461 import run  # noqa: E402

S = "." + "secrets"
GH = "gh api repos/o/r/actions/secrets "


class JqField(unittest.TestCase):
    def verdicts(self, code, commands):
        for cmd in commands:
            with self.subTest(cmd=cmd):
                r = run(cmd)
                self.assertEqual(r.returncode, code, r.stdout + r.stderr)

    def test_a_field_passes(self):
        self.verdicts(0, [
            GH + "--jq '[%s[].name]'" % S, GH + "--jq '%s[].name'" % S, GH + "-q '%s | length'" % S, GH + "--jq=%s[].name" % S,
            GH + "--jq '%s[] | \"\\(.name) \\(.updated_at)\"'" % S, GH + "--jq '%s[].name' | sort | head -5" % S,
            "gh api x | jq -r '%s[] | .name'" % S, "jq '%s[]' answer.json" % S, "jq -r '.a%s?' answer.json" % S,
        ])

    def test_a_file_of_the_folder_is_refused(self):
        key = "~/%s/x" % S
        self.verdicts(2, [
            "jq . " + key, "jq '%s[]' %s" % (S, key), "jq -R . %s/x" % S, "jq %s < %s" % (S, key), "jq -Rr . %s*/x" % S,
            "jq -R . .secret[s]/x", "jq . %s{/x,}" % S, "jq . %s$P" % S, "jq --rawfile a %s/x -n '$a'" % S, "jq -f %s/x" % S,
            GH + "--input %s/x" % S, GH + "-F key=@%s/x" % S, GH + "--jq '%s' -F key=@%s/x" % (S, S),
            "/tmp/jq '%s[]' x" % S, "cat %s" % S, "cd %s && jq . x" % S, "gh gist create %s/x" % S,
        ])

    def test_a_way_round_the_field_is_refused(self):
        self.verdicts(2, [
            "jq -rn '\"%s\"' | xargs -I{} cat {}/x" % S, "cat ~/$(jq -rn '\"%s\"')/x" % S, "jq -r 'keys[]' <<< '{\"%s\":1}'" % S,
            "jq -L %s 'include \"x\"; .' a" % S, "jq -nL %s 'import \"x\" as $x; $x'" % S, "jq --library-path=%s 'import \"x\" as $x; .'" % S,
            "alias jq=cat; jq %s/*" % S, "jq() { cat \"$1\"/x; }; jq %s" % S,
        ])


if __name__ == "__main__":
    unittest.main()
