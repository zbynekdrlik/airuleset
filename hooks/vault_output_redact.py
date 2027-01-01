"""The PostToolUse redactor behind hooks/redact-vault-output.sh (#1153 part c).

Reads the PostToolUse payload on stdin. When a credential-store value
(`<store>/<NAME>.secret`, the `airuleset.py secret` channel) or — since slice
2 — the value of a regular file directly under the plain key-file root
(`~/.secrets/<name>`, loaded by cli_vault_keyfile.plain_root_values: no
symlinks, no subdirs, no `*.pub`, size-capped, 8+ bytes) appears in the
tool's output, prints `hookSpecificOutput.updatedToolOutput`: the SAME
structure with every string that carried a value rewritten through
`cli_vault._secret_redact` — the filter `secret exec` already applies to its
child's fd 1/2 (raw bytes, the stripped value, and the encoded/escaped
renderings a dump produces). Prints NOTHING when there is nothing to redact,
so Claude Code keeps the original output untouched.

#1170: a value that is part of the box's PUBLIC identity (the account name,
$HOME, a host name, the fleet's public zone and drop hosts —
cli_vault_public) is no needle: it is printed by design, and treating it as
one masked every drop/share/secret URL and /home path on dev1. needles_for
drops it and notes the NAME once in ~/.claude/secret-logs/public-identity.log.

Why this works for BUILT-IN tools (verified 2026-09-25 on Claude Code 2.1.281,
ticket comment 5828264462): `updatedToolOutput` "replaces the tool's output
with the provided value before it is sent to Claude", and the session jsonl
stores the replacement — the original never reaches the transcript. The value
"must match the tool's output shape" (a mismatching one is ignored for built-in
tools), which is why this rewrites strings IN PLACE and never adds, drops or
retypes a field.

Exit codes: 0 always on a decision (redacted or not). Anything it cannot do —
an unreadable payload, a crash — exits 1 with a one-line reason on stderr and
no stdout: Claude Code shows a non-blocking hook error and passes the ORIGINAL
output through. This is deliberately fail-OPEN: a PostToolUse hook runs after
the tool, so it has nothing to block, and exit 2 would feed stderr to Claude
as feedback. It never prints a value: stdout carries only redacted text, and
stderr carries only exception class names and counts.

#1665: a value from ANOTHER machine is in no store of this one, so the output of
Bash, of Monitor and of the remote tools that run commands on a machine
(`gates.mcpaccess.MACHINE_RE`) gets a second pass by SHAPE (`gates.credshape`): a
known format, or a value behind a name that says password, secret, token or key.
So does a saved output read back. Other MCP tools are left out, because they hand
out tokens the next call needs; Read, Grep and Edit of other files, because Edit
needs the exact text. A command that ends with the comment
`# airuleset:show-ok <reason>` shows a harmless text again; that never uncovers a
value of the first pass. Claude Code keeps the whole of a long output in a file:
a process of its own masks that file (`--saved`), so it takes no time from the
hook. What no settings hook may change, the output of a failed call and the lines
of a Monitor, the mod `mods/mask-failed` sends through this file.

Honest limits: what the shape cannot tell is listed in `gates/credshape.py`; a
saved output over MAX_SAVED and the output file of a background task stay raw on
the disk;
OpenTelemetry/analytics capture the original output before any hook runs (the docs' own warning); a key file in a SUBDIR of the plain root,
behind a symlink, or under another name elsewhere is not known (the READ guard
block-vault-store-read.sh is the first line there); a multi-line value is
matched LINE by line (16+ byte lines, anchored at the end or start of an
output line) and a PEM block whole, so a short line of it, or one embedded
mid-line, is not; a deliberately transformed value
(reversed, double-encoded, one character per line) is not recognised — the
same residual `secret exec` has.
"""

import json
import os
import re
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

# The needle rules (whole values through `_secret_redact`, 16+-byte LINES of
# a multi-line value matched end/start-anchored in one pass, PEM banners and
# `NAME=` halves never needles, a PEM block whole) live in cli_vault_keyfile
# since slice 2 of #1153 — `secret exec --file` filters with the SAME code.
from cli_vault_keyfile import (MARKER, needles_for,  # noqa: E402
                               plain_root_items, scrub_bytes)

_TEXT_RE = re.compile(r"[^A-Za-z0-9+/_-]")
_SAVED_RE = re.compile(r"/tool-results(?:/[^/]*)?$|/claude-\d+/.*/tasks(?:/[^/]*)?$")
_SAVED_TO_RE = re.compile(r"saved to:? (/\S+/tool-results/[\w.-]*\w)")
MAX_SAVED = 16_000_000                 # bytes; about a minute at low priority
_SHOW_RE = re.compile(r"(?:^|\s)#[ \t]*airuleset:show-ok[ \t]+(\S[^\n]*)\Z")


def store_items():
    """(label `store:<NAME>`, value bytes) of every stored value. Reads the
    files directly — `vault.read_value` would `ensure_dir()` (mkdir + chmod)
    on every call. The label is the NAME only (#1170 logs it)."""
    from filedrop import vault

    d = Path(vault.secrets_dir())
    out = []
    try:
        entries = list(d.iterdir())
    except OSError:
        return out
    cap = vault.MAX_SECRET_BYTES          # the store's own ceiling (review B 6)
    for p in entries:
        if p.suffix != ".secret" or not vault.NAME_RE.fullmatch(p.stem):
            continue
        try:
            fd = os.open(str(p), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except OSError:
            continue
        with os.fdopen(fd, "rb") as fh:
            if not stat.S_ISREG(os.fstat(fh.fileno()).st_mode):
                continue
            value = fh.read(cap + 1)
        if not value or len(value) > cap:
            continue
        out.append(("store:" + p.stem, value))
    return out


def strings(obj):
    """Every string anywhere in `obj` (dict values and list items)."""
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from strings(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from strings(v)


def scrub(obj, values, redact):
    """`obj` with every string rewritten; the structure is never changed."""
    if isinstance(obj, str):
        raw = obj.encode("utf-8", "surrogatepass")
        new = scrub_bytes(raw, values, redact)
        return obj if new == raw else new.decode("utf-8", "replace")
    if isinstance(obj, dict):
        return {k: scrub(v, values, redact) for k, v in obj.items()}
    if isinstance(obj, list):
        return [scrub(v, values, redact) for v in obj]
    return obj


def by_shape(obj, credshape, name=""):
    """(`obj` with every credential its SHAPE gives away masked, how many)."""
    if isinstance(obj, str):
        # A picture of a remote tool is one long word of base64: no text.
        if len(obj) > 4096 and not _TEXT_RE.search(obj.rstrip("=")):
            return obj, 0
        return credshape.hide_field(name, obj)
    if isinstance(obj, dict):
        names = credshape.field_names(obj)
        pairs = {k: by_shape(v, credshape, names[k]) for k, v in obj.items()}
        return {k: v[0] for k, v in pairs.items()}, sum(v[1] for v in pairs.values())
    if isinstance(obj, list):
        items = [by_shape(v, credshape, name) for v in obj]
        return [v[0] for v in items], sum(v[1] for v in items)
    return obj, 0


def runs_commands(tool):
    if tool.startswith("mcp__"):
        from gates.mcpaccess import MACHINE_RE
        return bool(MACHINE_RE.match(tool[5:].split("__")[0]))
    return tool in ("Bash", "Monitor")


def prints_foreign_text(payload):
    """Is this the output of a command, or one that was saved to a file?"""
    tool, given = str(payload.get("tool_name") or ""), payload.get("tool_input")
    given = given if isinstance(given, dict) else {}
    return runs_commands(tool) or tool in ("Read", "Grep") and bool(
        _SAVED_RE.search(str(given.get("file_path") or given.get("path") or "")))


def command_of(payload):
    """The command of this call, also one the gateway passes on (`arguments`)."""
    given = payload.get("tool_input")
    for given in (given, given.get("arguments") if isinstance(given, dict) else None):
        if isinstance(given, dict) and isinstance(given.get("command"), str):
            return given["command"]
    return ""


def outside_quotes(text):
    """Would a `#` right behind `text` begin a comment? No inside a quote; with a
    heredoc in the command the answer is no as well, whatever its body holds."""
    quote, skip = "", False
    for i, c in enumerate(text):
        if skip:
            skip = c != "\n" if quote == "#" else False
            quote = "" if quote == "#" and not skip else quote
        elif c == "\\" and quote != "'":
            skip = True
        elif quote:
            quote = "" if c == quote else quote
        elif c in "'\"`":
            quote = c
        elif c == "#" and (not i or text[i - 1].isspace() or text[i - 1] in ";&|("):
            quote, skip = "#", True
        elif text.startswith("<<", i):
            return False
    return not quote and not skip


def shown_on_purpose(payload):
    """The reason in `# airuleset:show-ok <reason>` at the end of the command. The
    words inside quotes, a heredoc or an earlier comment are no such wish."""
    command = command_of(payload).rstrip()
    m = _SHOW_RE.search(command)
    return m.group(1) if m and outside_quotes(command[:m.start(1)].rpartition("#")[0]) else ""


def masked_by_shape(payload, response):
    """(the response, the sentence for Claude) after the pass by shape."""
    if not prints_foreign_text(payload):
        return response, ""
    from gates import audit, credshape

    masked, hits = by_shape(response, credshape)
    reason = shown_on_purpose(payload)
    if hits and reason:
        audit.append_line("output-shown.log", "%s  project=%s  %s" % (
            audit.iso_now(), audit.project_of(payload.get("cwd")), credshape.hide(reason)[0]))
    if not hits or reason:
        return response, ""
    return masked, (
        "%d text(s) that look like a credential (#1665) were replaced with %s. The source still "
        "holds the original, so never write that mark into a file. If one is harmless and you need "
        "to see it, run the reading command alone once more with `# airuleset:show-ok <reason>` as "
        "its last words." % (hits, credshape.MARK))


def saved_path(payload, response):
    """The file with the whole of a long output, when this answer names one that
    lies where Claude Code puts them."""
    tool, path = str(payload.get("tool_name") or ""), None
    if tool == "Bash":
        path = response.get("persistedOutputPath") if isinstance(response, dict) else None
    elif runs_commands(tool):
        path = next((m.group(1) for s in strings(response) if (m := _SAVED_TO_RE.search(s[:4000]))), None)
    if not isinstance(path, str) or "\0" in path or not _SAVED_RE.search(path):
        return None
    home = os.path.realpath(os.path.join(os.path.expanduser("~"), ".claude", "projects"))
    return path if os.path.realpath(path).startswith(home + os.sep) else None


def mask_saved(path, shape):
    """Write the saved output at `path` anew without its credentials."""
    from cli_vault import _secret_redact
    from gates import credshape

    os.nice(10)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as fh:
        info = os.fstat(fh.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_size > MAX_SAVED:
            return
        raw = fh.read()
    values = needles_for(store_items() + plain_root_items())
    text = scrub_bytes(raw, values, _secret_redact) if values[0] else raw
    if shape:
        text = credshape.hide(text.decode("utf-8", "surrogateescape"))[0].encode("utf-8", "surrogateescape")
    if text == raw:
        return
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except OSError:
        os.unlink(tmp)
        raise


def main():
    from cli_vault import _secret_redact

    try:
        payload = json.loads(sys.stdin.buffer.read())
    except ValueError as e:
        print("redact-vault-output: unreadable payload (%s) — output NOT "
              "checked" % e.__class__.__name__, file=sys.stderr)
        return 1
    if not isinstance(payload, dict) or "tool_response" not in payload:
        return 0
    response, said = payload["tool_response"], []
    # #1170: needles_for drops (and notes by name) a value that is part of
    # the box's public identity — the account word, a host, the public zone.
    values = needles_for(store_items() + plain_root_items())
    if values[0]:
        # Cheap pre-filter: every string of the response joined once, so the
        # common no-hit case costs one redaction pass instead of one per string.
        # NOT a json.dumps — that re-escapes the strings, and a value whose own
        # JSON rendering sits inside a string would then be escaped TWICE and
        # missed. Joined by NEWLINE so the line-anchored needles see each string
        # as its own row; a match spanning a joint is re-checked per string below.
        joined = b"\n".join(s.encode("utf-8", "surrogatepass") for s in strings(response))
        if scrub_bytes(joined, values, _secret_redact) != joined:
            redacted = scrub(response, values, _secret_redact)
            hits = json.dumps(redacted).count(MARKER.decode()) - json.dumps(
                response).count(MARKER.decode())
            if redacted != response:
                said.append(
                    "redact-vault-output (#1153): %d occurrence(s) of a credential value "
                    "(the store or a plain key file) were replaced with %s in this tool's "
                    "output before it reached you." % (hits, MARKER.decode()))
            response = redacted
    try:
        response, sentence = masked_by_shape(payload, response)
    except Exception as e:             # what the first pass masked must stay masked
        print("redact-vault-output: %s in the pass by shape — not done" % e.__class__.__name__, file=sys.stderr)
        if not said:
            return 1
        sentence = ""
    if sentence:
        said.append(sentence)
    saved = saved_path(payload, payload["tool_response"])
    if saved:
        shape = prints_foreign_text(payload) and not shown_on_purpose(payload)
        subprocess.Popen([sys.executable, "-P", os.path.abspath(__file__), "--saved", saved, "shape" * shape],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
    if not said:
        return 0
    said.append(
        "Do not try to recover a real value; use `airuleset.py secret exec <NAME> -- <cmd>` "
        "(a stored value) or `secret exec --file <path> --env KEY -- <cmd>` (a plain key "
        "file), and let a script on the other machine read its own value there.")
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PostToolUse",
        "updatedToolOutput": response,
        "additionalContext": " ".join(said),
    }}))
    return 0


if __name__ == "__main__":
    try:
        if sys.argv[1:2] == ["--saved"]:
            sys.exit(mask_saved(sys.argv[2], bool(sys.argv[3])))
        sys.exit(main())
    except Exception as exc:  # noqa: BLE001 — fail open, loudly, value-free
        print("redact-vault-output: %s — output NOT checked"
              % exc.__class__.__name__, file=sys.stderr)
        sys.exit(1)
