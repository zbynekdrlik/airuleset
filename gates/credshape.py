"""gates.credshape -- what a credential looks like in a text: one list, two readers.

  * ``gates.secrets`` refuses to stage a file that carries one (``scan_line``);
  * ``hooks/vault_output_redact.py`` masks one in the output of a command before
    Claude sees it and before the record of the session keeps it (``hide``, #1665:
    a value from ANOTHER machine is in no key folder of this one).

Issue 1137 B1 (owner 26.10.2026): a generic 32+ character or 40+ hex blob is NOT
a secret (every sampled block was a test class name, a receipt id, a tag sha or
a data URI). What counts is a KNOWN credential format, or a value given to a
name that says password / passphrase / secret / token / api key.
"""
import re
from typing import NamedTuple

MARK = "<<REDACTED>>"

_NAMES = (r"password|passphrase|passwd|secret|token|api[_-]?key"
          r"|(?:access|private|auth|client|signing)[_-]?key")
# `name = "value"`, `name: 'value'` and the JSON `"name": "value"` shape.
KV_PAT = re.compile(
    r"""(?i)(""" + _NAMES + r"""|(?<![A-Za-z])pat)["']?"""
    r"""[ \t]*[=:][ \t]*(['"])([^'"$<{\n]{8,})\2"""
)
# Shell / .env assignment: `ODOO_API_KEY=<value>`, `export TOKEN=<value>`.
BARE_ASSIGN_PAT = re.compile(
    r"""(?i)(?<![\w.-])[\w.-]*?(""" + _NAMES + r""")=([^\s'"`$<{}()\[\],;]{8,})""")
# A bare `key` / `auth` / `credentials` name holding a token-shaped value.
TOKEN_KEY_PAT = re.compile(
    r"""(?i)(?<![A-Za-z])(key|auth|bearer|credentials?)["']?[ \t]*[=:][ \t]*"""
    r"""["']([A-Za-z0-9_+/=-]{20,})["']""")
BEARER_PAT = re.compile(r"(?i)\b(bearer)[ \t]+([A-Za-z0-9._~+/=-]{20,})")
SSHPASS_PAT = re.compile(r"""sshpass\s+-p\s+(['"])([^'"\n]{4,})\1""")
# Where a format may begin: not in the middle of a word (`task-a1b2…` holds no
# `sk-…`, a picture in base64 no `AIza…`), but right behind a written `\n`.
_EDGE = r"(?:(?<![A-Za-z0-9])|(?<=\\[nrt]))"
# Known credential FORMATS. Checked first, so a real token counts on any line.
SECRET_PREFIX_PAT = re.compile(
    r"gh[oprsu]_[A-Za-z0-9]{20,}"
    r"|github_pat_[A-Za-z0-9_]{20,}"
    r"|glpat-[A-Za-z0-9_-]{20,}"
    r"|sk-ant-api\d{2}-[A-Za-z0-9_-]{20,}"
    r"|sk-proj-[A-Za-z0-9]{20,}"
    r"|sk-or-v\d-[A-Za-z0-9]{32,}"                          # OpenRouter
    r"|" + _EDGE + r"sk-[A-Za-z0-9]{20,}"
    r"|[rs]k_live_[A-Za-z0-9]{20,}"
    r"|" + _EDGE + r"pk_\d{5,}_[A-Z0-9]{24,}"               # ClickUp
    r"|" + _EDGE + r"AKIA[0-9A-Z]{16}"
    r"|" + _EDGE + r"AIza[0-9A-Za-z_-]{35}"
    r"|npm_[A-Za-z0-9]{36}"
    r"|xox[baprs]-[A-Za-z0-9-]{10,}"
    r"|discord(?:app)?\.com/api/webhooks/\d{5,}/[A-Za-z0-9_-]{20,}"
    r"|hooks\.slack\.com/services/T\w+/B\w+/[A-Za-z0-9]{20,}"
    r"|(?<![A-Za-z0-9])cfat_[A-Za-z0-9_-]{40,}"
    r"|(?<![\w:])\d{8,10}:[A-Za-z0-9_-]{35}(?![\w-])"       # a Telegram bot
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"|(?:(?<![A-Za-z0-9_-])|(?<=\\[nrt]))eyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"
)
# A Discord bot token: base64 user id . 6 chars . 27+ chars. Both outer parts
# carry a digit, so a dotted CamelCase identifier is not one.
DISCORD_PAT = re.compile(
    r"(?<![\w.-])([MN][A-Za-z0-9_-]{23,25})\.[A-Za-z0-9_-]{6}\.([A-Za-z0-9_-]{27,})")
# Review A6 (formats the retired entropy rule used to catch): a URL/DSN
# password, an unquoted YAML value, an env NAME ending in KEY/PASS/…/SECRET
# (`MONKEY=` is not one), and the value of a header: Authorization, or an
# `X-…` one whose name ends in key, token or secret.
URL_CRED_PAT = re.compile(r"(?i)\b[a-z][a-z0-9+.-]{1,20}://[^\s:/@'\"]+:([^\s/@'\"]{8,})@")
YAML_PAT = re.compile(r"(?i)(?<![\w.-])[\w.-]*?(password|passwd|passphrase|secret|token|api[_-]?key)"
                      r"[ \t]*:[ \t]+([^\s'\"#,{}\[\]]{8,})[ \t]*(?:#.*)?$")
ENV_PAT = re.compile(r"(?<![\w$.-])((?:[A-Z0-9]+_)*(?:KEY|PASS|PASSWD|PASSWORD|TOKEN|SECRET))"
                     r"=[\"']?([^\s'\"`$<{}()\[\],;]{8,})")
HEADER_PAT = re.compile(r"(?i)\b(x-(?:[a-z0-9]+-){0,6}(?:key|token|secret)|authorization)[\"']?"
                        r"[ \t]*:[ \t]*[\"']?(?:(?:bearer|basic|token)[ \t]+)?"
                        r"([A-Za-z0-9._~+/=-]{16,})")
_NAMED = (BARE_ASSIGN_PAT, TOKEN_KEY_PAT, BEARER_PAT, YAML_PAT, ENV_PAT, HEADER_PAT)
_PATHS = ("/", "~", ".", "ssh-")      # no value: where one lies, or a public key
_DIGIT_RE = re.compile(r"\d")
_LETTER_RE = re.compile(r"[A-Za-z]")

PLACEHOLDER_RE = re.compile(
    r"^\$|^<|^\{\{|^YOUR_|EXAMPLE|CHANGEME|PLACEHOLDER|^TODO$|^FIXME$|^REDACTED$|\*{3}",
    re.I,
)


class Hit(NamedTuple):
    """One credential in a line. `sure`: its format alone says so, no name needed."""
    what: str
    start: int
    end: int
    sure: bool


def is_placeholder(val):
    v = (val or "").strip()
    if not v:
        return True
    if PLACEHOLDER_RE.search(v):
        return True
    if re.fullmatch(r"(.)\1{3,}", v):  # xxxxxxxx / aaaaaaaa filler
        return True
    return False


def token_like(val):
    return bool(_DIGIT_RE.search(val) and _LETTER_RE.search(val)
                and not is_placeholder(val))


def find_values(text):
    """Every credential in one line, the sure ones first."""
    known = "high-confidence secret token prefix"
    for m in SECRET_PREFIX_PAT.finditer(text):
        if not is_placeholder(m.group(0)):
            yield Hit(known, m.start(), m.end(), True)
    for m in DISCORD_PAT.finditer(text):
        if _DIGIT_RE.search(m.group(1)) and _DIGIT_RE.search(m.group(2)):
            yield Hit(known, m.start(), m.end(), True)
    for m in SSHPASS_PAT.finditer(text):
        if not is_placeholder(m.group(2)):
            yield Hit("sshpass literal password", m.start(2), m.end(2), True)
    for m in KV_PAT.finditer(text):
        if not is_placeholder(m.group(3)):
            yield Hit("literal " + m.group(1).lower() + " value", m.start(3), m.end(3), False)
    for pat in _NAMED:
        for m in pat.finditer(text):
            val = m.group(2)
            if token_like(val) and not val.startswith(_PATHS):
                yield Hit("literal %s value" % m.group(1).lower(), m.start(2), m.end(2), False)
    for m in URL_CRED_PAT.finditer(text):
        if not is_placeholder(m.group(1)) and m.group(1).lower() != "password":
            yield Hit("password in a URL", m.start(1), m.end(1), True)


def scan_line(text):
    """A short description of the first credential in one line, or None."""
    for hit in find_values(text):
        return hit.what
    return None


# --- masking -----------------------------------------------------------------

# A cheap look before the patterns: without one of these no pattern can match.
HINT_RE = re.compile(
    r"(?i)pass|secret|token|key|(?<![a-z])pat(?![a-z])|auth|bearer|credential|://|gh[oprsu]_|glpat-|sk-|k_live_"
    r"|pk_\d|AKIA|AIza|npm_|xox[baprs]-|webhooks/|hooks\.slack|cfat_|\d{8}:[\w-]|eyJ"
    r"|(?<![\w.-])[MN][\w-]{23,25}\.")
# An escape in the JSON of a remote tool, any number of times over.
_ESCAPE_RE = re.compile(r"(?<!\\)\\+([\"'nrt])")
_BANNER_RE = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")
_KEY_LINE_RE = re.compile(r"(?:[A-Za-z0-9+/=]{16,}|[A-Za-z-]+: .*)?")
_REST_RE = re.compile(r"[A-Za-z0-9_-]*")
MAX_KEY_CHARS = 20_000


def _plain_view(text):
    """`text` as it reads once its JSON escapes are undone, the same length, so a
    place found here is the same place there: `\\"` is a quote, `\\n` ends a line."""
    def undo(m):
        pad = " " * (len(m.group(0)) - 1)
        return m.group(1) + pad if m.group(1) in "\"'" else pad + ("\n" if m.group(1) == "n" else " ")
    return _ESCAPE_RE.sub(undo, text.replace("\r", " "))


def _key_bodies(view):
    """(start, end) of what stands between the banners of a private key; of a
    key cut in the middle (`head -3`), the lines that still look like one."""
    done = 0
    for m in _BANNER_RE.finditer(view):
        if m.start() < done:
            continue
        body = view[m.end():m.end() + MAX_KEY_CHARS]
        size = body.find("-----END")
        if size < 0:
            size = 0
            for line in body.splitlines(keepends=True):
                if not _KEY_LINE_RE.fullmatch(line.strip()):
                    break
                size += len(line)
        body = body[:size]
        start = m.end() + len(body) - len(body.lstrip())
        done = m.end() + len(body.rstrip())
        if done > start:
            yield start, done


def hide(text, every=False, mark=MARK):
    """(`text` with each credential replaced by `mark`, how many).

    A hit by name alone counts only when the value has letters and digits, no
    space and is no path, so a label or a sentence behind the word `password`
    stays readable; `every` takes all hits (the staging gate quoting its line)."""
    if not HINT_RE.search(text):
        return text, 0
    view = _plain_view(text)
    spans = list(_key_bodies(view)) if "PRIVATE KEY" in view else []
    pos = 0
    for line in view.split("\n"):
        if HINT_RE.search(line):
            for hit in find_values(line):
                val = line[hit.start:hit.end]
                start = pos + hit.start + len(val) - len(val.lstrip())
                end = pos + hit.end - (len(val) - len(val.rstrip()))
                val = val.strip()
                if val.startswith("-----BEGIN"):
                    continue
                if hit.sure:
                    end += len(_REST_RE.match(view, end).group(0))
                elif not every and (re.search(r"\s", val) or not token_like(val)
                                    or val.startswith(_PATHS)):
                    continue
                spans.append((start, end))
        pos += len(line) + 1
    if not spans:
        return text, 0
    merged = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    out, last = [], 0
    for start, end in merged:
        out += [text[last:start], mark]
        last = end
    return "".join(out) + text[last:], len(merged)
