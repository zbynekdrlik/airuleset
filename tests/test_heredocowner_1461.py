"""gates.heredocowner.heredoc_owner_file: which FILE a heredoc trigger line writes (#1461)."""

import sys
import time
from pathlib import Path
from unittest import TestCase, main

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from gates.heredocowner import heredoc_owner_file  # noqa: E402

OWNS = [
    ("cat > /tmp/b.md <<'EOF'", "/tmp/b.md"),
    ("cat >> b.md <<EOF", "b.md"),
    ("cat >b.md <<-\"X1\"", "b.md"),
    ("cd ~/devel/x && cat > $S/b.md <<'EOF'", "$S/b.md"),
    ("S=/tmp/x; cat > $S/b.md <<'EOF'", "$S/b.md"),
    ("export S=/tmp/x && cat > $S/b.md <<'EOF'", "$S/b.md"),
    # Round 3: outer quotes come off only around plain text; a quoted word with
    # $, ~ or a space keeps its quotes, so it never equals gh's unquoted token
    # and the gate reads FILE from disk.
    ("cd 'a b' && S=/x && cat > \"$S/b c.md\" <<'EOF'", "\"$S/b c.md\""),
    ("X=a; cat > '$X' <<'EOF'", "'$X'"),
    ("cat > \"~/x.md\" <<EOF", "\"~/x.md\""),
    ("cat > \"/tmp/b-1.md\" <<EOF", "/tmp/b-1.md"),
    ("S=\"${HOME}/x\" && cat > \"$S\"/b.md <<'EOF'", "\"$S\"/b.md"),
    ("cat > b.md 2>/dev/null <<EOF", "b.md"),
    ("cat > b.md </dev/null <<EOF", "b.md"),
    ("cd ~/návrhy && cat > návrh-č1.md <<'EOF'", "návrh-č1.md"),
]
NOT_OWNER = [
    "cat > b.md <<A; echo x",
    "false X=1 && cat > b.md <<'EOF'",
    "cat > *.md <<'EOF'",
    "cat > \"a\\b.md\" <<'EOF'",
    "cat > \"a`x`.md\" <<'EOF'",
    "export UID=5 && cat > b.md <<'EOF'",
    "PATH=/x; cat > b.md <<'EOF'",
    "gh issue list --search 'a;b' --json number; cat > b.md <<'EOF'",
    "false || true; cat > b.md <<'EOF'",
    "true #; cat > b.md <<'EOF'",
    "true || { :; cat > b.md <<'EOF'",
    "if false; then :; cat > b.md <<'EOF'",
    "f() { :; cat > b.md <<'EOF'",
    "(cd sub; cat > b.md <<'EOF'",
    "X=\"$(false)\" && cat > b.md <<'EOF'",
    "echo \"x\\\"; cat > b.md <<'EOF'",
    "cat <<A; cat > b.md <<'B'",
    "UID=5 && cat > b.md <<'EOF'",
    "cd x || cat > b.md <<'EOF'",
    "X=1 || cat > b.md <<'EOF'",
    "S=`pwd` && cat > b.md <<'EOF'",
    "echo \"x; cat > b.md \" <<'EOF'",
    "# note; cat > b.md <<'EOF'",
    "  # cat > b.md <<'EOF'",
    "[ -f b.md ] || cat > b.md <<'EOF'",
    "gh issue list && cat > b.md <<'EOF'",
    "cat > b.md && gh issue create -F b.md <<'EOF'",
    "x | cat > b.md <<'EOF'",
    "cd x 2>&1 && cat > b.md <<'EOF'",
    "S=$(mktemp) && cat > $S <<'EOF'",
    "tee b.md <<'EOF'",
    "cat <<'EOF'",
    "",
]


class HeredocOwnerFile(TestCase):
    def test_owner_shapes(self):
        for line, want in OWNS:
            with self.subTest(line=line):
                self.assertEqual(heredoc_owner_file(line), want)

    def test_not_owner_shapes(self):
        for line in NOT_OWNER:
            with self.subTest(line=line):
                self.assertIsNone(heredoc_owner_file(line))

    def test_previous_line_that_leaves_the_cat_conditional(self):
        # `X &&` + newline stays accepted: it is the batch recipe
        # (`gh issue create … &&` / `cat > next.md <<EOF`, tests/test_scope_gate.py
        # _multi_body_cmd) and the cat is skipped only when X fails.
        self.assertEqual(heredoc_owner_file("cat > b.md <<EOF", "gh issue create -F a.md &&"),
                         "b.md")
        for prev in ("x ||", "x |", "x \\", "if true; then", "while x; do",
                     "else", "{", "("):
            with self.subTest(prev=prev):
                self.assertIsNone(heredoc_owner_file("cat > b.md <<EOF", prev))
        self.assertEqual(heredoc_owner_file("cat > b.md <<EOF", "echo undo"), "b.md")
        self.assertEqual(heredoc_owner_file("cat > b.md <<EOF", "EOF"), "b.md")

    def test_linear_on_a_long_line(self):
        for line in ("; " * 200000 + "cat > b.md <<EOF",
                     "cd x && " * 50000 + "cat > b.md <<EOF",
                     "S=a; " * 50000 + "cat > b.md <EOF",
                     "cat > " + "a" * 400000 + " <EOF",
                     "cat > \"" + "$a" * 100000 + " <<EOF",
                     "cd " + "'x'" * 100000 + " && cat > b.md <EOF"):
            t = time.monotonic()
            heredoc_owner_file(line)
            self.assertLess(time.monotonic() - t, 2.0)


class ExtractHeredocs(TestCase):
    """gates.filing.parse.extract_heredocs around the owner check (review round 3)."""

    def test_quoted_dash_text_is_not_the_dash_operator(self):
        from gates.filing.parse import extract_heredocs
        cmd = "X='<<-'; cat > b.md <<'EOF'\nfirst\n\tEOF\nsecond\nEOF\ngh issue create -F b.md"
        files, _direct, _skel = extract_heredocs(cmd)
        self.assertEqual(files.get("b.md"), "first\n\tEOF\nsecond")

    def test_a_comment_line_before_the_trigger_is_skipped(self):
        from gates.filing.parse import extract_heredocs
        cmd = "# things to do\ncat > b.md <<'EOF'\nbody\nEOF"
        self.assertEqual(extract_heredocs(cmd)[0].get("b.md"), "body")
        cmd = "true ||\n# note\ncat > b.md <<'EOF'\nbody\nEOF"
        self.assertNotIn("b.md", extract_heredocs(cmd)[0])


if __name__ == "__main__":
    main()
