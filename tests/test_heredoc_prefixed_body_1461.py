"""#1461 line 5 follow-up: a heredoc body written after a top-level prefix
(`cd X && cat > F <<EOF`, `T=1; cat > F <<EOF`) must be read by the content
gates that BLOCK on it.

Both `close_trigger._heredoc_skeleton` and `gates.selfservice._capture_heredocs`
matched `cat > F` only at the START of the heredoc's line, so the body of a
prefixed write was keyed by its delimiter instead of by F. A later
`git commit -F F` / `--body-file F` then found no body and fell back to a disk
read of a file that does not exist yet: the close-trigger guard and the
self-service gate failed open.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import close_trigger as ct  # noqa: E402
from gates import selfservice  # noqa: E402

BODY = "fix: x\n\nCloses #5"

PREFIXES = [
    "",
    "cd /nonexistent-1461 && ",
    "T=1; ",
    "mkdir -p /nonexistent-1461; cd /nonexistent-1461 && ",
]


def _cmd(prefix):
    return prefix + "cat > m.txt <<'EOF'\n" + BODY + "\nEOF\ngit commit -F m.txt"


def test_close_trigger_reads_prefixed_heredoc_body():
    for prefix in PREFIXES:
        assert ct.scan_commit_command(_cmd(prefix), "/nonexistent-1461") == \
            "Closes #5", prefix


def test_close_trigger_file_body_keyed_by_file():
    for prefix in PREFIXES:
        fb, db = ct._capture_heredocs(_cmd(prefix).split("\n"))
        assert fb == {"m.txt": BODY}, prefix
        assert db == {}, prefix


def test_close_trigger_direct_heredoc_still_direct():
    cmd = "git commit -F - <<'EOF'\n" + BODY + "\nEOF"
    fb, db = ct._capture_heredocs(cmd.split("\n"))
    assert fb == {} and db == {"EOF": BODY}
    assert ct.scan_commit_command(cmd, "/nonexistent-1461") == "Closes #5"


def test_selfservice_file_body_keyed_by_file():
    for prefix in PREFIXES:
        fb, db, _ = selfservice._capture_heredocs(_cmd(prefix))
        assert fb == {"m.txt": BODY}, prefix
        assert db == {}, prefix


def test_quoted_cat_in_prefix_is_not_the_writer():
    # The `cat >` inside a quoted echo is not a top-level writer; the real
    # top-level one after `;` is.
    cmd = "echo 'cat > fake.txt'; cat > m.txt <<'EOF'\n" + BODY + "\nEOF"
    fb, _ = ct._capture_heredocs(cmd.split("\n"))
    assert fb == {"m.txt": BODY}
    fb2, _, _ = selfservice._capture_heredocs(cmd)
    assert fb2 == {"m.txt": BODY}


# Review round 1: an fd dup on the start line split the segment at its `&`,
# and a leading VAR= / sudo word hid the writer.
WRITER_LINES = {
    "cat > m.txt 2>&1 <<'EOF'": "m.txt",
    "cd /x && cat > m.txt >&2 <<'EOF'": "m.txt",
    "FOO=1 cat > m.txt <<'EOF'": "m.txt",
    "sudo cat > m.txt <<'EOF'": "m.txt",
    "cat &> m.txt <<'EOF'": "m.txt",
    "sudo -u x cat > m.txt <<'EOF'": "m.txt",
    "env -i cat > m.txt <<'EOF'": "m.txt",
    "cat >&2 <<'EOF'": None,
    "git commit -F - <<'EOF'": None,
}


def test_writer_shapes_both_modules():
    for start, want in WRITER_LINES.items():
        cmd = start + "\n" + BODY + "\nEOF"
        fb, db = ct._capture_heredocs(cmd.split("\n"))
        fb2, db2, _ = selfservice._capture_heredocs(cmd)
        if want:
            assert fb == fb2 == {want: BODY}, start
        else:
            assert fb == fb2 == {} and db == db2 == {"EOF": BODY}, start
