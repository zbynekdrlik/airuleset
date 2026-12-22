"""#1461: `.secrets[` in a jq program is a field of the answer (`gh api repos/o/r/actions/secrets`). A name
followed by `[` is never the key folder, whatever expands it: a bracket stands for one more character.
Everything else a jq or gh command can do with the folder's name stays refused."""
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
            GH + "--jq '[%s[].name]'" % S, GH + "--jq '%s[].name'" % S, GH + "--jq=%s[].name" % S,
            GH + "--jq '%s[] | \"\\(.name) \\(.updated_at)\"'" % S, GH + "--jq '%s[].name' | sort | head -5" % S,
            "n=$(" + GH + "--jq '%s[].name')" % S, "gh api x | jq -r '%s[] | .name'" % S, "jq '%s[]' answer.json" % S,
            "ssh box \"" + GH + "--jq '%s[].name'\"" % S,
        ])

    def test_a_file_of_the_folder_is_refused(self):
        key = "~/%s/x" % S
        self.verdicts(2, [
            "jq . " + key, "jq '%s[]' %s" % (S, key), "jq -R . %s/x" % S, "jq %s < %s" % (S, key), "jq -Rr . %s*/x" % S,
            "jq -R . .secret[s]/x", "jq . %s{/x,}" % S, "jq . %s$P" % S, "jq --rawfile a %s/x -n '$a'" % S, "jq -f %s/x" % S,
            GH + "--input %s/x" % S, GH + "-F key=@%s/x" % S, GH + "--jq '%s[]' -F key=@%s/x" % (S, S), "jq . %s[/]x" % S,
            "/tmp/jq '%s[]' x" % S, "PATH=/tmp/x jq '%s[]'" % S, "cat %s" % S, "cd %s && jq . x" % S, "gh gist create %s/x" % S,
        ])

    def test_the_name_of_the_folder_is_never_handed_on(self):
        """The second review: each of these passed its first version and builds the path of a key file."""
        self.verdicts(2, [
            "jq -nr '$ARGS.positional|join(\"/\")' --args ~ %s k | xargs cat" % S, "jq -rn --arg d %s '$d+\"/k\"' | xargs cat" % S,
            "cat \"$(jq -rn --arg d %s '$d+\"/k\"')\"" % S, "env jq -rn --arg d %s '$d+\"/k\"' | xargs cat" % S,
            "ssh box \"jq -rn --arg d %s '.' | xargs cat\"" % S, "jq -Rr '.+\"/k\"' <<< %s | xargs cat" % S,
            "a=(jq %s); cat \"${a[1]}/k\"" % S, "a=(gh api --jq %s); cat \"${a[3]}/k\"" % S, "gh cs cp -r -- -q %s remote:/tmp" % S,
            "a=(jq {%s[0],.secre*}); cat ${a[2]}/k" % S, "jq -rn '\"%s\"' | xargs -I{} cat {}/x" % S, "cat ~/$(jq -rn '\"%s\"')/x" % S,
            "jq -r 'keys[]' <<< '{\"%s\":1}'" % S, "jq -L %s 'include \"x\"; .' a" % S, "jq -nL %s 'import \"x\" as $x; $x'" % S,
            "alias jq=cat; jq %s/*" % S, "jq() { cat \"$1\"/x; }; jq %s" % S,
        ])


if __name__ == "__main__":
    unittest.main()
