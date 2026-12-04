#!/usr/bin/env bash
set -euo pipefail

# Hook: PreToolUse(Bash) — BLOCK a heavy build-toolchain / VM launch, but ONLY
# on a box whose class marker reads `shared-stream`. #778 — Layer 1 (stop a NEW
# heavy build before it spawns); watchdog Job 38 (`heavy_build_reaper`) is the
# Layer 2 backstop for anything already running.
#
# WHY: the subdev VPS runs N isolated reduced-authority Claude stream users and
# exists ONLY to run those Claude sessions + git + light scripts/tests + the
# watchdog. Streams self-installed a JDK + Android toolchain there and ran
# Gradle/Kotlin daemons (`-Xmx3072m` × 2 = 13.3 GB of 15.6 GB RAM), collapsing
# the box (#774). The owner's standing, repeated rule: Android/JVM/RN builds run
# on dev2 (the build+emulator lane), NEVER on a shared-stream box.
#
# BOX-CLASS GATE (first): this hook is a TOTAL NO-OP unless
# `~/.claude/airuleset-box-class` reads a CLAUDE-ONLY class: `shared-stream`
# (subdev), `controller`, or `gk` (#998 — the gatekeeper box is Claude-only:
# odoo docker + heavy builds belong on the erp-test box / dev2, never local).
# On a workstation (dev1/dev2) or a box with no marker it exits 0 immediately —
# the heavy build is the WORK there, never blocked. On a Claude-only class it
# ALSO blocks a local `docker pull|run odoo*` (#998).
#
# Reads `.tool_input.command` on STDIN (the SAME contract every sibling
# Bash-payload hook uses). Exit 2 = block (reason on STDERR — stdout is
# invisible to the model); exit 0 = allow. ANY classifier malfunction FAILS
# OPEN. Parser shape is the ESTABLISHED one (block-root-recursive-grep.sh):
# heredoc-body strip -> QUOTE-AWARE per-segment split -> shlex -> `bash -c`
# recursion -> strip_prefix. ONE parser shape, never a second invented one.
#
# DELIBERATELY NARROW (fail toward ALLOW): only KNOWN heavy build/VM launchers
# are blocked —
#   * a launcher basename: gradle, gradlew, kotlinc, kotlinc-jvm, aapt2, aapt,
#     sdkmanager, avdmanager, emulator, or a `qemu-system*` VM;
#   * `java` ONLY in a build-daemon shape (a `org.gradle.`/
#     `org.jetbrains.kotlin.daemon` main-class token, or `-jar <…gradle…>`) —
#     a plain `java -version` / `java -jar app.jar` passes.
# NODE is DELIBERATELY not blocked — it runs Claude Code / MCP servers / the
# webterm. An unknown heavy toolchain that slips past is caught by Job 38.
#
# Bypass (rare, reviewed — NOT auto-logged, same honest convention as the
# sibling hooks): append `# airuleset:heavy-build-ok <reason>` to the OFFENDING
# command as a trailing COMMENT (honored only AFTER a `#`, so a pattern merely
# QUOTING the marker text never disarms a real launch).

# --- BOX-CLASS GATE: no-op off a shared-stream box -------------------------
BOX_CLASS_FILE="${HOME:-/nonexistent}/.claude/airuleset-box-class"
CLASS="$(cat "$BOX_CLASS_FILE" 2>/dev/null | head -1 | tr -d '[:space:]' || true)"
[ "$CLASS" = "shared-stream" ] || [ "$CLASS" = "controller" ] || [ "$CLASS" = "gk" ] || exit 0

INPUT=$(cat)
CMD=$(printf '%s' "$INPUT" | jq -r '.tool_input.command // empty' 2>/dev/null || echo "")
[ -z "$CMD" ] && exit 0

RC=0
REASON=$(python3 - "$CMD" "$CLASS" 2>/dev/null <<'PYEOF'
import os
import re
import shlex
import sys

text = sys.argv[1]
BOX_CLASS = sys.argv[2] if len(sys.argv) > 2 else ""

BYPASS = "airuleset:heavy-build-ok"

# Launcher basenames that are ALWAYS a heavy build / VM launch on a Claude-only
# box (an exact basename match). `gradlew`/`./gradlew` -> basename `gradlew`.
BLOCKED_BASENAMES = {
    "gradle", "gradlew", "kotlinc", "kotlinc-jvm", "aapt2", "aapt",
    "sdkmanager", "avdmanager", "emulator",
}
# A basename with THIS prefix is a qemu VM / Android emulator backend.
QEMU_PREFIX = "qemu-system"
# The java build-daemon main-class tokens (a plain java is NOT blocked).
JAVA_BUILD_TOKENS = ("org.gradle.", "org.jetbrains.kotlin.daemon")

ASSIGN_RE = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*=')
LOOP_KEYWORDS = ("do", "then", "else", "elif")
DASH_C_RE = re.compile(r'^-[A-Za-z]*c$')
SHELL_WRAPPERS = ("bash", "sh", "zsh", "dash")
WRAP_NOARG = {"sudo", "env", "nohup", "command", "builtin", "time"}
WRAP_OPTS = {"timeout", "nice", "ionice", "stdbuf"}
WRAP_VALUE_FLAGS = {"-k", "--kill-after", "-s", "--signal", "-i", "-o", "-e"}


def tokens_of(segment):
    try:
        return shlex.split(segment, comments=False)
    except ValueError:
        return segment.split()


def _split_segments(s):
    """Split a shell script into command segments on unquoted &&/||/;/|/&/
    newline. QUOTE-AWARE: an operator inside a quoted span does NOT split, so a
    quoted pattern (`"a;b"`) stays inside its own command."""
    segs = []
    cur = []
    i, n = 0, len(s)
    q = None
    while i < n:
        c = s[i]
        if q is not None:
            cur.append(c)
            if c == "\\" and q == '"' and i + 1 < n:
                cur.append(s[i + 1])
                i += 2
                continue
            if c == q:
                q = None
            i += 1
            continue
        if c in ("'", '"'):
            q = c
            cur.append(c)
            i += 1
            continue
        if c == "\\" and i + 1 < n:
            cur.append(c)
            cur.append(s[i + 1])
            i += 2
            continue
        if c in ";\n":
            segs.append("".join(cur))
            cur = []
            i += 1
            continue
        if c == "&":
            segs.append("".join(cur))
            cur = []
            i += 2 if (i + 1 < n and s[i + 1] == "&") else 1
            continue
        if c == "|":
            segs.append("".join(cur))
            cur = []
            i += 2 if (i + 1 < n and s[i + 1] == "|") else 1
            continue
        cur.append(c)
        i += 1
    if cur:
        segs.append("".join(cur))
    return segs


def strip_prefix(tk):
    i = 0
    while i < len(tk):
        t = tk[i]
        if ASSIGN_RE.match(t) or t in WRAP_NOARG or t in LOOP_KEYWORDS:
            i += 1
            continue
        if t in WRAP_OPTS:
            i += 1
            while i < len(tk) and tk[i].startswith("-") and tk[i] != "-":
                takes_value = tk[i] in WRAP_VALUE_FLAGS
                i += 1
                if takes_value and i < len(tk):
                    i += 1
            if t in ("timeout", "nice", "ionice") and i < len(tk) \
                    and re.match(r'^-?\d', tk[i]):
                i += 1
            continue
        break
    return tk[i:]


def shell_dash_c_script(tk):
    if not tk or tk[0] not in SHELL_WRAPPERS:
        return None
    for j in range(1, len(tk)):
        if tk[j] == "-c" or DASH_C_RE.match(tk[j]):
            return tk[j + 1] if j + 1 < len(tk) else None
    return None


def _java_is_build_daemon(tk):
    """A `java` invocation is blocked ONLY when it launches a gradle/kotlin
    build daemon: a main-class token starting with one of JAVA_BUILD_TOKENS, OR
    `-jar <path containing 'gradle'>`. A plain `java -version` / `java -jar
    app.jar` passes."""
    n = len(tk)
    for i in range(1, n):
        t = tk[i]
        for tok in JAVA_BUILD_TOKENS:
            if t.startswith(tok):
                return True
        if t == "-jar" and i + 1 < n and "gradle" in os.path.basename(tk[i + 1]).lower():
            return True
    return False


# #965 — indirect launch patterns (npm/npx/yarn/eas wrappers)
ANDROID_NPX_COMMANDS = {
    # npx expo run:android, npx expo prebuild
    ("expo", "run:android"), ("expo", "prebuild"),
    # npx react-native run-android
    ("react-native", "run-android"),
}
ANDROID_NPM_SCRIPTS = {"android"}  # npm run android
EAS_BUILD_LOCAL = "eas"  # eas build --local


def _is_indirect_android_build(tk):
    """True if tk is an npm/npx/yarn command launching an Android build."""
    if not tk:
        return False
    base = os.path.basename(tk[0])
    rest = tk[1:]
    if base == "npx":
        # npx <tool> <subcommand> — check against ANDROID_NPX_COMMANDS
        for tool, subcmd in ANDROID_NPX_COMMANDS:
            try:
                idx = rest.index(tool)
                if idx + 1 < len(rest) and rest[idx + 1] == subcmd:
                    return True
            except ValueError:
                continue
            # Also check if tool is immediately after npx (no flags)
            if len(rest) >= 2 and rest[0] == tool and rest[1] == subcmd:
                return True
        return False
    if base in ("npm", "yarn"):
        # npm run android / yarn run android
        if "run" in rest:
            idx = rest.index("run")
            if idx + 1 < len(rest) and rest[idx + 1] in ANDROID_NPM_SCRIPTS:
                return True
        # yarn android (first positional = script name, B1 fix: not bare token)
        if base == "yarn" and rest and rest[0] in ANDROID_NPM_SCRIPTS:
            return True
        return False
    if base == EAS_BUILD_LOCAL:
        # eas build --local
        if "build" in rest and "--local" in rest:
            return True
        return False
    return False


def _is_docker_odoo(tk):
    """#998 — True if tk is a local `docker`/`podman` `pull`/`run`/`create` of an
    ODOO image (image ref whose final repository component starts with `odoo`,
    honoring the ticket's `odoo*`). A Claude-only box never runs odoo locally —
    it belongs on the erp-test box / prod. Accepted residual: a `--name odoo-x`
    VALUE on a non-odoo image can false-positive (rare on a Claude-only box,
    bypassable via `# airuleset:heavy-build-ok`)."""
    if not tk:
        return False
    if os.path.basename(tk[0]) not in ("docker", "podman"):
        return False
    rest = tk[1:]
    sub = next((t for t in rest if not t.startswith("-")), None)
    if sub not in ("pull", "run", "create"):
        return False
    for t in rest:
        if t.startswith("-"):
            continue
        # strip an @digest / :tag, take the final path component of the ref.
        comp = t.split("@", 1)[0].split(":", 1)[0]
        last = comp.rsplit("/", 1)[-1]
        if last.lower().startswith("odoo"):
            return True
    return False


# #1429: the JS/TS build + test toolchain and local odoo test runs, blocked ONLY
# on a shared-stream box (subdev runs Claude sessions, not builds; owner 3.12.).
JS_TOOLS = {"jest", "tsc", "eslint", "vitest"}
STREAM_BUILD_BASENAMES = JS_TOOLS | {"odoo-bin"}
NPM_BUILD_SUBS = {"ci", "install", "i", "add", "test", "t", "tst"}
NPM_BUILD_SCRIPTS = {"test", "build", "lint", "typecheck", "type-check", "tsc",
                     "test:ci", "test:unit", "e2e", "check"}
NPX_SKIP_VALUE = {"-p", "--package", "-c", "--call"}
# Package-manager options that take a VALUE before the subcommand / script
# (`npm --prefix frontline ci`, `pnpm --filter web build`, `yarn --cwd x test`).
# Per manager: `-w` is npm's --workspace but pnpm's value-less --workspace-root.
_COMMON_VALUE = {"--registry", "--loglevel", "--userconfig", "--cache"}
PM_VALUE_FLAGS = {
    "npm": _COMMON_VALUE | {"--prefix", "-C", "--workspace", "-w"},
    "pnpm": _COMMON_VALUE | {"-C", "--dir", "--filter", "-F"},
    "yarn": _COMMON_VALUE | {"--cwd"},
}
VERSION_FLAGS = {"-v", "--version", "-h", "--help"}


def _positionals(rest, skip_value):
    """The non-option tokens of rest, skipping `--` and every option in
    skip_value together with its value."""
    out = []
    i = 0
    while i < len(rest):
        t = rest[i]
        if t in skip_value:
            i += 2
            continue
        if t.startswith("-"):
            i += 1
            continue
        out.append(t)
        i += 1
    return out


def _tool_name(tok):
    """`jest@29` -> jest, `node_modules/.bin/tsc` -> tsc; scoped packages kept."""
    if tok.startswith("@"):
        return tok
    return os.path.basename(tok.split("@", 1)[0])


def _script_is_build(name):
    """`build`, `test:e2e`, `build:web`, `lint:fix` -> True (the part before ':')."""
    return name in NPM_BUILD_SCRIPTS or name.split(":", 1)[0] in NPM_BUILD_SCRIPTS


def _unwrap(tk):
    """Drop subshell / substitution / `if` wrappers: `(cd x && npm ci)`,
    `$(npm test)`, `if npm test; then`."""
    tk = [t.rstrip(")`") for t in tk]
    while tk and tk[0] in ("if", "while", "until", "!", "{"):
        tk = tk[1:]
    if tk:
        first = tk[0]
        if "$(" in first:
            first = first.split("$(", 1)[1]
        tk = [first.lstrip("(`")] + tk[1:]
    return [t for t in tk if t]


def _is_stream_build(tk):
    """True if tk runs the JS/TS build/test toolchain or a local odoo test run."""
    tk = _unwrap(tk)
    if not tk:
        return False
    base = os.path.basename(tk[0])
    rest = tk[1:]
    if base in STREAM_BUILD_BASENAMES:
        return True
    if base in ("node", "python", "python3"):
        pos = _positionals(rest, set())
        return bool(pos) and _tool_name(pos[0]) in STREAM_BUILD_BASENAMES
    if base in ("npx", "bunx"):
        pos = _positionals(rest, NPX_SKIP_VALUE)
        if not pos:
            return False
        tool = _tool_name(pos[0])
        if tool in JS_TOOLS:
            return True
        if tool == "playwright":
            return len(pos) > 1 and pos[1] == "test"
        return tool == "expo" and len(pos) > 1 and pos[1] == "export"
    if base in ("npm", "pnpm", "yarn"):
        opts = rest[:rest.index("--")] if "--" in rest else rest
        if any(t in ("-g", "--global", "--location=global") or t.startswith("--global=")
               for t in opts):
            return False
        pos = _positionals(rest, PM_VALUE_FLAGS[base])
        if not pos:
            # bare `yarn` installs; `yarn --version` / `--help` do not
            return base == "yarn" and not any(t in VERSION_FLAGS for t in rest)
        sub = pos[0]
        if sub in NPM_BUILD_SUBS:
            return True
        if sub in ("run", "run-script"):
            return len(pos) > 1 and _script_is_build(pos[1])
        if sub in ("exec", "x", "dlx"):
            return len(pos) > 1 and _tool_name(pos[1]) in JS_TOOLS
        if base == "yarn" and sub == "workspace":
            return len(pos) > 2 and (_script_is_build(pos[2]) or pos[2] in NPM_BUILD_SUBS
                                     or (pos[2] == "run" and len(pos) > 3
                                         and _script_is_build(pos[3])))
        if base in ("yarn", "pnpm") and _script_is_build(sub):
            return True
    return False

def cmd_is_heavy_build(tk):
    """tk is one command's tokens (prefix already stripped). Return a REASON
    string ("" = allow, "heavy-build" = a JVM/Android/VM toolchain, "docker-odoo"
    = a local odoo container, #998) — the caller picks the block message.
    #965: extended with indirect launches (npx expo, react-native, npm run android,
    eas build --local)."""
    if not tk:
        return ""
    base = os.path.basename(tk[0])
    if base in BLOCKED_BASENAMES:
        return "heavy-build"
    if base.startswith(QEMU_PREFIX):
        return "heavy-build"
    if base == "java":
        return "heavy-build" if _java_is_build_daemon(tk) else ""
    if _is_indirect_android_build(tk):
        return "heavy-build"
    if _is_docker_odoo(tk):
        return "docker-odoo"
    if BOX_CLASS == "shared-stream" and _is_stream_build(tk):
        return "stream-build"
    return ""


def _bypassed(seg):
    """The bypass marker disarms a segment ONLY when it appears after a `#`
    (a real comment), never as a quoted argument."""
    if "#" not in seg:
        return False
    return BYPASS in seg.split("#", 1)[1]


def classify(script):
    """The REASON string of the FIRST blocked segment ("" = nothing blocked):
    "heavy-build" or "docker-odoo" (#998)."""
    for seg in _split_segments(script):
        if _bypassed(seg):
            continue
        # #1429: a command substitution `$(...)` runs its own command. Backticks
        # are left out: prose in a --body "..." quotes commands in backticks.
        for inner_sub in re.findall(r"\$\(([^()]*)\)", seg):
            sub_reason = classify(inner_sub)
            if sub_reason:
                return sub_reason
        tk = strip_prefix(tokens_of(seg))
        inner = shell_dash_c_script(tk)
        if inner is not None:
            reason = classify(inner)
            if reason:
                return reason
            continue
        reason = cmd_is_heavy_build(tk)
        if reason:
            return reason
    return ""


# strip heredoc BODIES (documentation payload — a ticket comment / commit body
# quoting the banned shape), never command tokens. SAME shape as the siblings.
lines = text.split("\n")
heredoc_re = re.compile(r"<<-?\s*(['\"]?)(\w+)\1")
out = []
i, nlines = 0, len(lines)
while i < nlines:
    line = lines[i]
    mm = heredoc_re.search(line)
    out.append(line)
    i += 1
    if not mm:
        continue
    delim = mm.group(2)
    strip_leading = "<<-" in line
    while i < nlines:
        body_line = lines[i]
        check = body_line.lstrip("\t") if strip_leading else body_line
        i += 1
        if check == delim:
            break
cmd = "\n".join(out)

_reason = classify(cmd)
if _reason:
    sys.stdout.write(_reason)
    sys.exit(2)
sys.exit(0)
PYEOF
) || RC=$?

[ "$RC" -eq 2 ] || exit 0

if printf '%s' "$REASON" | grep -q "stream-build"; then
    cat >&2 <<'MSG'
BLOCKED: a JS/TS build or test run (jest / tsc / eslint / vitest / npm ci /
npm install / npm test / npm run build|lint|typecheck / expo export) or a local
odoo test run on the SHARED-STREAM box (#1429). subdev runs Claude sessions,
not builds: one stream's jest + tsc took 1.5 cores for 22 days and stalled every
other session (owner 3.12.: "subdevs su na beh claude a nie na buildovanie").

Do this instead:

  • Run it on dev2 (the build lane), or let CI run it on the PR.
  • odoo-erp frontline: `.claude/rules/frontline-offbox-verification.md`.

Genuine one-off exception: append `# airuleset:heavy-build-ok <reason>` to the
offending command as a trailing COMMENT.
MSG
    exit 2
fi

if printf '%s' "$REASON" | grep -q "docker-odoo"; then
    cat >&2 <<'MSG'
BLOCKED: a local `docker`/`podman` pull/run of an ODOO image on a Claude-only
box (#998). The gatekeeper / subdev / controller boxes exist ONLY to run Claude
sessions + git + light scripts; a local odoo container (odoo + postgres) belongs
on the erp-test box or prod, never here.

Do this instead:

  • Run/verify odoo on the erp-test box or prod (the odoo lane), not locally.
  • Read-only checks against a running instance are fine; a LOCAL container is not.

Genuine one-off exception: append `# airuleset:heavy-build-ok <reason>` to the
offending command as a trailing COMMENT.
MSG
    exit 2
fi

cat >&2 <<'MSG'
BLOCKED: a heavy build-toolchain / VM launch (gradle / gradlew / kotlinc /
aapt2 / sdkmanager / avdmanager / emulator / qemu-system*, or a java gradle/
kotlin build daemon) on a SHARED-STREAM box. #778 — this box (subdev) exists
ONLY to run Claude sessions + git + light scripts; a JVM/Android build daemon
here collapses the box (#774).

The owner's standing rule: Android / JVM / React-Native builds run on dev2.

Do this instead:

  • Run the build on dev2 (the build + emulator lane):
      ssh newlevel@dev2 'cd <repo> && ./gradlew assembleRelease'
  • Or wire it as a CI job (GitHub Actions / EAS) — dev2 is the owner-designated
    place, CI is the complement.

A heavy build toolchain is NEVER installed on a shared-stream box either — it
goes to the dev2 build lane.

Genuine one-off exception: append `# airuleset:heavy-build-ok <reason>` to the
offending command as a trailing COMMENT.
MSG
exit 2
