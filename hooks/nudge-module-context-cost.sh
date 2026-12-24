#!/usr/bin/env bash
# nudge-module-context-cost.sh — PreToolUse(Write|Edit|NotebookEdit)
# Exit 0 ALWAYS: it informs, it never prevents a write.
#   modules/**            current always-on bytes, ceiling, headroom (#859 A4)
#   .claude/rules/**/*.md of any project, over 40,000 characters (#1505)
#   CLAUDE.md in a project root, over 200 lines (#1505)
# Claude never sees the stderr of a PreToolUse hook that exits 0; only
# hookSpecificOutput.additionalContext reaches it (docs: hooks.md, "Exit code 0").
set -euo pipefail

REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
RATCHET="$REPO_DIR/tests/context_ratchet.json"

# Only fire on modules/ paths — read .tool_input.file_path (the real
# PreToolUse payload shape, cf. block-main-implementation.sh:472).
INPUT="$(cat)"
FILE_PATH="$(echo "$INPUT" | python3 -c "import sys,json;print(json.load(sys.stdin).get('tool_input',{}).get('file_path',''))" 2>/dev/null || true)"

# One short sentence for Claude, next to the tool result.
tell_claude() {
  python3 -c 'import json,sys;print(json.dumps({"hookSpecificOutput":{"hookEventName":"PreToolUse","additionalContext":sys.argv[1]}}))' "$1" || true
}

# A project's own rule file or CLAUDE.md: count it here, no airuleset.py start.
case "$FILE_PATH" in
  */.claude/rules/*.md|*/CLAUDE.md)
    [ -f "$FILE_PATH" ] || exit 0
    MSG="$(python3 - "$FILE_PATH" <<'PYEOF' 2>/dev/null || true
import os, shlex, sys

path = sys.argv[1]
with open(path, encoding="utf-8", errors="replace", newline="") as f:
    text = f.read()
name = os.path.basename(path)
repo, in_rules, _ = path.partition("/.claude/rules/")
if in_rules:
    if len(text) > 40000:
        print("%s has %s characters, and Claude receives only the first 40,000 of a rule file "
              "(150,000 with a 1M context window), so what stands after that is not read: commit "
              "your edit, then run `python3 ~/devel/airuleset/airuleset.py rules-split %s --apply`."
              % (name, format(len(text), ","), shlex.quote(repo)))
elif os.path.exists(os.path.join(os.path.dirname(path), ".git")):
    lines = len(text.splitlines())
    if lines > 200:
        print("%s has %d lines, all loaded at every session start, and past 200 lines Claude "
              "follows them less reliably: move what applies to one area only into "
              "`.claude/rules/<area>.md` with a `paths:` list (the `playbook-cleanup` skill does it)."
              % (name, lines))
PYEOF
)"
    if [ -n "$MSG" ]; then tell_claude "$MSG"; fi
    exit 0
    ;;
esac

case "$FILE_PATH" in
  */modules/*) ;;
  *) exit 0 ;;
esac

# Read ratchet ceiling
if [ ! -f "$RATCHET" ]; then
  exit 0
fi

CEILING="$(python3 -c "import json;print(json.load(open('$RATCHET'))['ceilings'].get('modules_resolved_bytes',0))" 2>/dev/null || echo 0)"
if [ "$CEILING" -eq 0 ] 2>/dev/null; then
  exit 0
fi

# Compute current modules_resolved_bytes via context-baseline --check
# (the --check output prints "ok: modules_resolved_bytes = N <= C" which
# uses the SAME metric the ceiling measures — never global.resolved_bytes
# which includes more than just modules). Over the ceiling it exits 1 after
# printing the number, so a fallback value may not be printed behind it.
CURRENT="$(python3 "$REPO_DIR/airuleset.py" context-baseline --check 2>/dev/null | grep 'modules_resolved_bytes' | grep -oE '[0-9]+' | head -1 || true)"
if [ "${CURRENT:-0}" -eq 0 ] 2>/dev/null; then
  exit 0
fi

HEADROOM=$((CEILING - CURRENT))

MSG="Context-cost: ${CURRENT} B / ${CEILING} B ceiling (headroom: ${HEADROOM} B) — editing $(basename "$FILE_PATH")"
echo "$MSG" >&2
# Another project's modules/ folder has nothing to do with this ceiling.
if [ -f "${FILE_PATH%%/modules/*}/profiles/universal.profile" ]; then tell_claude "$MSG"; fi
exit 0
