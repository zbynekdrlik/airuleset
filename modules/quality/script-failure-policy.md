### Scripts fail loudly

Bash starts with `set -euo pipefail`, PowerShell with `$ErrorActionPreference = "Stop"`, Python does not swallow exceptions, and a CI step exits non-zero on failure. `pre-write-script-check.sh` checks Bash and Python; a justified exception carries `# airuleset:script-ok <reason>`.
