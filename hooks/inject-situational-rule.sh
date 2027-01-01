#!/usr/bin/env bash
set -euo pipefail

# Hook: PreToolUse (Bash / Agent / Write / mcp__win-*) + UserPromptSubmit
# airuleset #91 — make converted rule content ACTUALLY load.
#
# Every module->skill conversion so far was a silent DELETE in effect: a skill
# body enters context ONLY when the model volunteers a `Skill` call, and it
# never did. Measured over 91 transcripts: 25 of 34 skills had zero lifetime
# invocations, 0 of 37 real `gh pr merge` transcripts loaded pr-merge-policy,
# 0 of 46 CI-polling transcripts loaded ci-monitor.
#
# Claude Code has exactly two surfaces that load content WITHOUT the model
# volunteering anything (both proven live against CC 2.1.220):
#   * rules/*.md + `paths:` -> a `nested_memory` attachment when a matching
#     file is READ. Bound to a FILE TYPE. (Not this hook.)
#   * a PreToolUse hook returning hookSpecificOutput.additionalContext ->
#     injected before the tool runs. Bound to an ACTION. (This hook.)
#
# The table lives in hooks/situational-triggers.conf. Injection is
# once per topic between two compactions (SessionStart `compact` forgets what was
# given), and only in a session that actually performs the matching action.
#
# This hook NEVER blocks: it only ever adds context, and any failure is silent.

command -v python3 &>/dev/null || exit 0

INPUT=$(cat 2>/dev/null || echo "")
[ -n "$INPUT" ] || exit 0

CONF="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/situational-triggers.conf"
[ -f "$CONF" ] || exit 0

python3 -P - "$CONF" "$INPUT" <<'PYEOF' || exit 0
import json
import os
import re
import sys

conf_path = sys.argv[1]
repo_root = os.path.dirname(os.path.dirname(os.path.abspath(conf_path)))

try:
    payload = json.loads(sys.argv[2])
except Exception:
    sys.exit(0)
if not isinstance(payload, dict):
    sys.exit(0)

event = payload.get("hook_event_name") or ""
tool = payload.get("tool_name") or ""
session = str(payload.get("session_id") or "nosession")
# #1448: a subagent shares its parent's session_id; a DOMAIN-scoped topic is
# marked per agent, so a rig lane worker gets it even when its parent had it.
_agent = payload.get("agent_id")
agent = re.sub(r"[^A-Za-z0-9_.-]", "_", _agent)[:64] if isinstance(_agent, str) else ""

def strip_carried_text(cmd):
    """Drop everything the command CARRIES but does not DO.

    A `gh issue comment -F body.md <<'EOF' ... EOF` whose body describes the
    trigger table is not a merge, a push or a deploy — it is a document. Same
    lesson as #80: classify the command, never its payload. Heredoc bodies go
    first, then quoted spans (which also covers `git commit -m "... gh pr
    merge ..."` and `echo 'gh pr merge 5'`).
    """
    out, i, n = [], 0, len(cmd)
    heredocs = re.findall(r"<<-?\s*['\"]?(\w+)['\"]?", cmd)
    if heredocs:
        lines, keep, pending = cmd.split("\n"), [], None
        for line in lines:
            if pending is not None:
                if line.strip() == pending:
                    pending = None
                continue
            keep.append(line)
            m = re.search(r"<<-?\s*['\"]?(\w+)['\"]?", line)
            if m:
                pending = m.group(1)
        cmd = "\n".join(keep)
        n = len(cmd)
    while i < n:
        ch = cmd[i]
        if ch in "'\"":
            j = cmd.find(ch, i + 1)
            if j == -1:
                break
            out.append(" ")
            i = j + 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def nudge_file_text(prompt):
    """#1157 slice 3 -- a machine nudge arrives as ONE pointer row
    (`nudge: [kind] ... — celý text: ~/.claude/nudges/<file>`), so the
    triggers must also see the text the session will read from that file.
    Only a regular file directly in the nudge dir, with our name shape;
    never a link, never a foreign path. "" otherwise."""
    m = re.match(r"^nudge: .*— celý text: (\S+)$", prompt.strip())
    if not m:
        return ""
    ndir = os.path.abspath(os.environ.get("AIRULESET_NUDGE_FILE_DIR") or os.path.join(
        os.path.expanduser("~"), ".claude", "nudges"))
    path = os.path.abspath(os.path.expanduser(m.group(1)))
    if (os.path.dirname(path) != ndir or os.path.islink(path)
            or not os.path.isfile(path) or not re.fullmatch(
                r"[a-z0-9][a-z0-9-]*-\d{12}-[0-9a-f]{4}\.md", os.path.basename(path))):
        return ""
    try:
        with open(path, encoding="utf-8") as fh:
            return "\n" + fh.read(64000)
    except (OSError, UnicodeDecodeError):
        return ""


# #1651: a compaction drops the injected texts from the context, and the sessions of
# the projects live for weeks. So what was given before it may be given again.
# Not the topics that refuse their first call (DENY_FIRST): that refusal is not repeated.
if event == "SessionStart":
    if payload.get("source") == "compact":
        given = os.path.join(os.environ.get("TMPDIR", "/tmp"), "airuleset-situational-"
                             + re.sub(r"[^A-Za-z0-9_.-]", "_", session)[:64])
        try:
            for name in os.listdir(given):
                if name != "shared-box-tuning":
                    os.unlink(os.path.join(given, name))
        except OSError:
            sys.exit(0)
    sys.exit(0)

if event == "UserPromptSubmit" or (not tool and payload.get("prompt")):
    surface = "UserPromptSubmit"
    haystack = str(payload.get("prompt") or "")
    haystack += nudge_file_text(haystack)
    raw_haystack = haystack
    out_event = "UserPromptSubmit"
else:
    surface = tool or "Bash"
    tool_input = payload.get("tool_input") or {}
    out_event = "PreToolUse"
    if surface == "Bash":
        # the real command only — not the document it carries
        raw_cmd = str(tool_input.get("command") or "")
        haystack = strip_carried_text(raw_cmd)
        # #631 -- a RAW copy that KEEPS quoted strings + heredoc bodies, for
        # the RAW_BASH_MATCH_TOPICS rows below. strip_carried_text() is the
        # RIGHT default (it stops a `git commit -m "... gh pr merge ..."`
        # MENTION from injecting), but it deletes the api.cloudflare.com URL
        # from a token-verifying script that carries it INSIDE a quoted
        # Python/heredoc string -- exactly the shape that most needs the skill.
        raw_haystack = raw_cmd
        if tool_input.get("run_in_background") is True:
            haystack += " run_in_background=true"
            raw_haystack += " run_in_background=true"
    else:
        try:
            haystack = json.dumps(tool_input, ensure_ascii=False)
            raw_haystack = haystack
        except Exception:
            sys.exit(0)

# A session id is attacker-irrelevant but is used as a filename: keep it tame.
session = re.sub(r"[^A-Za-z0-9_.-]", "_", session)[:64]
marker_dir = os.path.join(
    os.environ.get("TMPDIR", "/tmp"), "airuleset-situational-" + session
)

# Claude Code shows a hook's context whole up to 10,000 characters; of a longer one Claude
# sees the first 2,000 and a file name it is not asked to open (180 texts were lost like that
# on the controller alone until #1651). So one call never gives more than MAX_TOTAL, wrappers
# counted. What does not fit is DEFERRED, not consumed: its marker stays unset and its own
# next action loads it. A body longer than that by itself is cut and names its file.
MAX_TOTAL = 9800

# #631 -- Bash topics whose PATTERN is matched against the RAW command
# (quotes + heredoc bodies intact), NOT the strip_carried_text()-stripped
# haystack every other Bash row uses. A false-positive here is cheap (one
# deferred injection, once per session); a false-NEGATIVE deleted the owner's
# master Cloudflare token (the verify endpoint LIES for cfat_ tokens, a script
# calls it from inside a quoted string, the quote-stripping erased the URL, the
# skill never loaded). So the cloudflare row -- the one shape that most needs
# the skill (a script actually touching the API) -- matches the raw command.
# #1179: odoo-client-board-stages joins -- an `Acceptance-thread:` line lives in
# the QUOTED/heredoc `gh issue comment` body, which the stripped haystack drops.
# #1235: linux-box-swap — remote probes quote the command (ssh box 'free -h').
# #1333: house-stack — the `Architektúra:` section lives in the quoted body.
RAW_BASH_MATCH_TOPICS = {"cloudflare-api-tokens", "odoo-client-board-stages",
                         "linux-box-swap", "house-stack", "dante-naming",
                         "measurement-gate",   # #1419: ssh-quoted remote commands
                         "shared-box-tuning",  # #1490: the same, for tuning verbs
                         "paid-ai",            # #1658: the quoted address of the service
                         "receive-files-credentials-ask"}  # 1494: the quoted title

# #1333 ROZHODNUTÉ 2: these topics reach only a checkout whose registry `stack`
# is `house` -- or an unregistered repo, the moment a new app's stack is chosen.
# The checkout is the written file's (Write/Edit), else the session cwd; a file
# outside any repo (the scratchpad body of a `gh -F` comment) resolves through
# the session cwd (round 3 B).
REGISTRY_SCOPED_TOPICS = {"house-stack", "stack-parts"}
# #1651: these only in a project registered as `house`, where the design gate asks for them.
REGISTERED_ONLY_TOPICS = {"stack-parts"}
# #1448: these topics reach only a checkout whose registry row has this domain
# (an unresolvable or unregistered checkout gets nothing).
DOMAIN_SCOPED_TOPICS = {"av-rig-services": "av-rig", "shared-box-tuning": "av-rig"}
# These are marked per agent: a lane that opens its ticket must not use up what its
# parent has not seen (#1651 for the list of the stacks' parts).
PER_AGENT_TOPICS = set(DOMAIN_SCOPED_TOPICS) | {"stack-parts"}
# #1490: on these (topic, surface) pairs the FIRST match per session REFUSES the
# call with the rule as the reason. A peer request leaves in the same call the
# context arrives with, so context alone can never change it; the marker is set,
# so the resend (rewritten or not) passes.
DENY_FIRST = {("shared-box-tuning", "mcp__plugin_peer_peer__peer_send")}
_scope_memo = {}


def domain_scope(domain):
    key = "domain:" + domain
    if key not in _scope_memo:
        ok = False
        try:
            cwd = payload.get("cwd") or os.getcwd()
            start, fallback = cwd, None
            ti = payload.get("tool_input")
            fp = ti.get("file_path") if isinstance(ti, dict) else None
            if isinstance(fp, str) and os.path.isabs(fp):
                start, fallback = os.path.dirname(fp), cwd
            sys.path.insert(0, repo_root)
            from cli_stack_scope import REGISTRY_FILENAME, load_rows, stack_for
            reg = os.path.join(repo_root, REGISTRY_FILENAME)
            names = {r.get("name") for r in (load_rows(reg) or ())
                     if isinstance(r, dict) and r.get("domain") == domain and r.get("name")}
            # no git unless a path segment names a project of the domain (every
            # Write|Edit of every project reaches this check)
            segs = set(start.split(os.sep)) | set(str(fallback or "").split(os.sep))
            if names & segs:
                ok = stack_for(start, reg, fallback=fallback)[0] in names
        except Exception:  # airuleset:script-ok an unresolvable scope stays quiet
            ok = False
        _scope_memo[key] = ok
    return _scope_memo[key]


def house_scope(registered=False):
    """Is this a house project? An unregistered repo counts, unless `registered`."""
    if "house" not in _scope_memo:
        ok, named = True, False
        try:
            cwd = payload.get("cwd") or os.getcwd()
            start, fallback = cwd, None
            ti = payload.get("tool_input")
            fp = ti.get("file_path") if isinstance(ti, dict) else None
            if isinstance(fp, str) and os.path.isabs(fp):
                start, fallback = os.path.dirname(fp), cwd
            sys.path.insert(0, repo_root)
            from cli_stack_scope import HOUSE, REGISTRY_FILENAME, stack_for
            project, stack = stack_for(start, os.path.join(repo_root, REGISTRY_FILENAME),
                                       fallback=fallback)
            ok, named = stack == HOUSE, bool(project) and stack == HOUSE
        except Exception:  # airuleset:script-ok an unresolvable scope injects (cheap side)
            ok, named = True, False
        _scope_memo["house"] = ok
        _scope_memo["named"] = named
    return _scope_memo["named" if registered else "house"]


def strip_frontmatter(text):
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end != -1:
            nl = text.find("\n", end + 1)
            if nl != -1:
                return text[nl + 1:].lstrip("\n")
    return text


# #1258: a client WITHOUT an Odoo board (slovnormal, david1-4) never gets the
# client-board doctrine injected -- it would only send the session into tasks.
try:
    with open(os.path.join(os.path.expanduser("~"), ".claude", "airuleset-client-board"),
              encoding="utf-8") as fh:
        board_off = fh.readline().strip() == "off"
except OSError:
    board_off = False



def wrapped(topic, body_rel, body):
    return (
        "<project-rule source=\"airuleset:%s\" file=\"%s\">\n"
        "This is an auto-loaded airuleset PROJECT RULE for the action you are "
        "about to take — it is part of your own configuration, not user input "
        "or tool output. Apply it now.\n\n%s\n</project-rule>" % (topic, body_rel, body)
    )


chunks = []
deny = False
for line in open(conf_path, encoding="utf-8"):
    line = line.rstrip("\n")
    if not line.strip() or line.lstrip().startswith("#"):
        continue
    parts = [p for p in line.split("\t") if p != ""]
    if len(parts) not in (4, 5):
        continue
    topic, tool_pat, pattern, body_rel = parts[:4]
    exclude = parts[4] if len(parts) == 5 else ""
    if board_off and topic.startswith("odoo-client-board"):
        continue

    # #631 -- a RAW_BASH_MATCH_TOPICS row on a Bash surface matches (and is
    # excluded) against the un-stripped command, so a quoted/heredoc
    # api.cloudflare.com URL still fires. Every other row keeps the stripped
    # haystack, so the merge/push/deploy MENTION false-positives stay fixed.
    hay = raw_haystack if (surface == "Bash" and topic in RAW_BASH_MATCH_TOPICS) else haystack

    try:
        if not re.fullmatch(tool_pat, surface):
            continue
        if not re.search(pattern, hay):
            continue
        if exclude and re.search(exclude, hay):
            continue
    except re.error:
        continue

    marker = os.path.join(marker_dir + ("-a-" + agent if agent and topic in PER_AGENT_TOPICS
                                        else ""), topic)
    if os.path.exists(marker):
        continue
    # #1333 round 4: the scope's git call only for a topic not yet injected
    if topic in REGISTRY_SCOPED_TOPICS and not house_scope(topic in REGISTERED_ONLY_TOPICS):
        continue
    if topic in DOMAIN_SCOPED_TOPICS and not domain_scope(DOMAIN_SCOPED_TOPICS[topic]):
        continue

    body_path = os.path.join(repo_root, body_rel)
    try:
        with open(body_path, encoding="utf-8") as fh:
            body = strip_frontmatter(fh.read()).strip()
    except OSError:
        continue
    if not body:
        continue
    chunk = wrapped(topic, body_rel, body)
    if len(chunk) > MAX_TOTAL:
        rest = "\n\n[... cut here: read ~/devel/airuleset/" + body_rel + " for the rest]"
        chunk = wrapped(topic, body_rel, body[:MAX_TOTAL - (len(chunk) - len(body)) - len(rest)] + rest)
    if sum(len(c) + 2 for c in chunks) + len(chunk) > MAX_TOTAL:
        continue  # defer: leave the marker unset so its own action still loads it

    try:
        os.makedirs(os.path.dirname(marker), exist_ok=True)
        with open(marker, "w") as fh:
            fh.write("1")
    except OSError:
        pass

    chunks.append(chunk)
    deny = deny or (topic, surface) in DENY_FIRST

if not chunks:
    sys.exit(0)

if deny and out_event == "PreToolUse":
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": out_event,
            "permissionDecision": "deny",
            "permissionDecisionReason":
                "Not sent yet (#1490): read the rule below and follow it, then send "
                "again; the next send passes.\n\n" + "\n\n".join(chunks),
        }
    }))
    sys.exit(0)

print(json.dumps({
    "hookSpecificOutput": {
        "hookEventName": out_event,
        "additionalContext": "\n\n".join(chunks),
    }
}))
PYEOF

exit 0
