#!/usr/bin/env bash
set -euo pipefail

# Hook: PreToolUse(Bash). Refuses a whole `cargo mutants` run by hand when the project's own CI
# does it already (#1596, owner 27.12.2026: such work does not belong on dev1). hooks/local_mutants_guard.py decides and says what passes. Exit 2 = refused, the reason
# on STDERR; a call that cannot be read passes.

INPUT=$(cat)
case "$INPUT" in *mutants*) ;; *) exit 0 ;; esac

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
RC=0
REASON=$(printf '%s' "$INPUT" | python3 "$HERE/local_mutants_guard.py") || RC=$?
[ "$RC" -eq 2 ] && [ -n "$REASON" ] || exit 0       # Python itself ends with 2 when the file is gone
printf '%s\n' "$REASON" >&2
exit 2
