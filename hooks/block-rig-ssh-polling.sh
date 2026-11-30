#!/usr/bin/env bash
set -euo pipefail

# Hook: PreToolUse(Bash) — BLOCK ssh/scp/rsync POLLING of a declared rig /
# broadcast box, and ANY ssh/scp/rsync to a box another project holds an open
# measurement window on (#1419, owner 30.11.2026: our own watchdogs and
# measurement loops kept ruining measurements — camera-box 1.11.: ~10 watchdogs
# reading a 78 MB OBS log over ssh dropped program frames; 30.11.: 565 logins
# in 23 min). Rig boxes are what the projects declared in
# <measure root>/<account>/boxes.json (cli_measure; the repo carries no
# addresses). With no declaration on this host the hook allows everything.
#
# hooks/rig_ssh_guard.py is the classifier and documents the shapes. Reads
# `.tool_input.command` on STDIN; exit 2 = block (reason on STDERR), exit 0 =
# allow. A classifier malfunction FAILS OPEN and is logged to
# ${AIRULESET_RIG_SSH_LOG_DIR:-/tmp}/airuleset-rig-ssh-<uid>.log (block,
# bypass and error lines). Bypass (logged with its reason):
#   # airuleset:rig-ssh-ok <reason>
# Dry run: echo '{"tool_input":{"command":"ssh box uptime"}}' | bash hooks/block-rig-ssh-polling.sh

INPUT=$(cat)
# Cheap pre-filters: no ssh-shaped word, or no registry on this host -> nothing to do.
case "$INPUT" in
    *ssh*|*scp*|*rsync*|*sftp*) ;;
    *) exit 0 ;;
esac
[ -d "${AIRULESET_MEASURE_ROOT:-/var/lib/airuleset/measure}" ] || exit 0

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
RC=0
REASON=$(printf '%s' "$INPUT" | python3 "$HERE/rig_ssh_guard.py" "$(dirname "$HERE")") || RC=$?
[ "$RC" -eq 2 ] || exit 0
if [ -f "$HERE/lib_hook_block_log.sh" ]; then
    # shellcheck source=/dev/null
    source "$HERE/lib_hook_block_log.sh"
    log_hook_block "block-rig-ssh-polling" "$(printf '%s' "$INPUT" | head -c 200)"
fi
printf '%s\n' "$REASON" >&2
exit 2
