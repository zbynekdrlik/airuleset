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
    ("cd 'a b' && S=/x && cat > \"$S/b c.md\" <<'EOF'", "$S/b c.md"),
    ("gh issue list --search 'a;b' --json number; cat > b.md <<'EOF'", "b.md"),
    ("false || true; cat > b.md <<'EOF'", "b.md"),
]
NOT_OWNER = [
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

    def test_linear_on_a_long_line(self):
        for line in ("; " * 200000 + "cat > b.md <<EOF",
                     "cd x && " * 50000 + "cat > b.md <<EOF",
                     "cat > " + "a" * 400000 + " <EOF"):
            t = time.monotonic()
            heredoc_owner_file(line)
            self.assertLess(time.monotonic() - t, 2.0)


if __name__ == "__main__":
    main()
