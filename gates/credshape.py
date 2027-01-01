"""gates.credshape -- what a credential looks like in a text. Two readers:

  * ``gates.secrets`` refuses to stage a file that carries one (``find_values``);
  * ``hooks/vault_output_redact.py`` masks one in the output of a command before
    Claude sees it and before the record of the session keeps it (``hide``, #1665:
    a value from ANOTHER machine is in no key folder of this one).

Both know the same FORMATS. Behind a NAME that says password, secret, token or
key the gate is strict, because it stops a commit: a generic 32+ character or
40+ hex blob is not a secret (issue 1137 B1, owner 26.10.2026). The mask reads
more ways of writing `name … value`, because hiding a harmless text costs one
more look and a value in a record stays there.

Out of reach of the mask: a value without a name and a known format (`curl -u
a:b`, a cookie), one of only letters or only digits, shorter than 8 characters
or with a space.
"""
import re
from typing import NamedTuple

MARK = "<<REDACTED>>"

# --- known formats (both readers) --------------------------------------------

# Where a short prefix may begin: not inside a word, but right behind a `\n`.
_EDGE = r"(?:(?<![A-Za-z0-9])|(?<=\\[nrt]))"
SECRET_PREFIX_PAT = re.compile(
    r"gh[oprsu]_[A-Za-z0-9]{20,}"
    r"|github_pat_[A-Za-z0-9_]{20,}"
    r"|glpat-[A-Za-z0-9_-]{20,}"
    r"|sk-ant-[a-z]{2,6}\d{2}-[A-Za-z0-9_-]{20,}"
    r"|sk-proj-[A-Za-z0-9_-]{20,}"
    r"|sk-or-v\d-[A-Za-z0-9]{32,}"                          # OpenRouter
    r"|sk-[A-Za-z0-9]{20,}"
    r"|[rs]k_live_[A-Za-z0-9]{20,}"
    r"|" + _EDGE + r"pk_\d{5,}_[A-Z0-9]{24,}"               # ClickUp
    r"|AKIA[0-9A-Z]{16}"
    r"|AIza[0-9A-Za-z_-]{35}"
    r"|" + _EDGE + r"GOCSPX-[A-Za-z0-9_-]{20,}"
    r"|" + _EDGE + r"ya29\.[A-Za-z0-9_-]{30,}"
    r"|" + _EDGE + r"tskey-[a-z]+-[A-Za-z0-9-]{16,}"        # Tailscale
    r"|" + _EDGE + r"hf_[A-Za-z0-9]{30,}"
    r"|AGE-SECRET-KEY-1[A-Z0-9]{40,}"
    r"|npm_[A-Za-z0-9]{36}"
    r"|xox[baprs]-[A-Za-z0-9-]{10,}"
    r"|discord(?:app)?\.com/api/webhooks/\d{5,}/[A-Za-z0-9_-]{20,}"
    r"|hooks\.slack\.com/services/T\w+/B\w+/[A-Za-z0-9]{20,}"
    r"|(?<![A-Za-z0-9])cf(?:at|ut|k)_[A-Za-z0-9_-]{40,}"
    r"|(?<![\w:])\d{8,10}:[A-Za-z0-9_-]{35}(?![\w-])"       # a Telegram bot
    r"|-----BEGIN [A-Z ]*PRIVATE KEY(?: BLOCK)?-----"
)
JWT_PAT = re.compile(r"eyJ[A-Za-z0-9_-]{10,2000}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}")
# A Discord bot token: base64 user id . 6 chars . 27+ chars. Both outer parts
# carry a digit, so a dotted CamelCase identifier is not one.
DISCORD_PAT = re.compile(
    r"(?<![\w.-])([MN][A-Za-z0-9_-]{23,25})\.[A-Za-z0-9_-]{6}\.([A-Za-z0-9_-]{27,})")
SSHPASS_PAT = re.compile(r"""sshpass\s+-p\s+(?P<q>['"])([^'"\n]{4,})(?P=q)""")
URL_CRED_PAT = re.compile(r"(?i)\b[a-z][a-z0-9+.-]{1,20}:(?: {0,8}/){2}[^\s:/@'\"]*:([^\s/@'\"]{8,})@")

# --- a name and its value, as the staging gate asks --------------------------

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
# Review A6 (formats the retired entropy rule used to catch): an unquoted YAML
# value, an env NAME ending in KEY/PASS/…/SECRET (`MONKEY=` is not one), and
# the value of a header: Authorization, or `X-…` ending in key, token, secret.
YAML_PAT = re.compile(r"(?i)(?<![\w.-])[\w.-]*?(password|passwd|passphrase|secret|token|api[_-]?key)"
                      r"[ \t]*:[ \t]+([^\s'\"#,{}\[\]]{8,})[ \t]*(?:#.*)?$")
ENV_PAT = re.compile(r"(?<![\w$.-])((?:[A-Z0-9]+_)*(?:KEY|PASS|PASSWD|PASSWORD|TOKEN|SECRET))"
                     r"=[\"']?([^\s'\"`$<{}()\[\],;]{8,})")
HEADER_PAT = re.compile(r"(?i)\b(x-(?:[a-z0-9]+-){0,6}(?:key|token|secret)|authorization)[\"']?"
                        r"[ \t]*:[ \t]*[\"']?(?:(?:bearer|basic|token)[ \t]+)?"
                        r"([A-Za-z0-9._~+/=-]{16,})")
_NAMED = (BARE_ASSIGN_PAT, TOKEN_KEY_PAT, BEARER_PAT, YAML_PAT, ENV_PAT, HEADER_PAT)
_DIGIT_RE = re.compile(r"\d")
_LETTER_RE = re.compile(r"[A-Za-z]")
PLACEHOLDER_RE = re.compile(
    r"^\$|^<|^\{\{|^YOUR_|EXAMPLE|CHANGEME|PLACEHOLDER|^TODO$|^FIXME$|^REDACTED$"
    r"|^[^*]{0,12}\*{3,}[^*]{0,4}$",                        # masked by the tool itself
    re.I,
)


class Hit(NamedTuple):
    what: str
    start: int
    end: int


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


def _known(text):
    """What needs no name: a known format, a password in a URL."""
    prefix = "high-confidence secret token prefix"
    for m in SECRET_PREFIX_PAT.finditer(text):
        if not is_placeholder(m.group(0)):
            yield Hit(prefix, m.start(), m.end())
    if ".eyJ" in text:                 # the check keeps a long run of `eyJ…` cheap
        for m in JWT_PAT.finditer(text):
            yield Hit(prefix, m.start(), m.end())
    for m in DISCORD_PAT.finditer(text):
        if _DIGIT_RE.search(m.group(1)) and _DIGIT_RE.search(m.group(2)):
            yield Hit(prefix, m.start(), m.end())
    for m in URL_CRED_PAT.finditer(text):
        if not is_placeholder(m.group(1)) and m.group(1).lower() != "password":
            yield Hit("password in a URL", m.start(1), m.end(1))


def find_values(text):
    """Every credential the staging gate sees in one line."""
    yield from _known(text)
    for m in SSHPASS_PAT.finditer(text):
        if not is_placeholder(m.group(2)):
            yield Hit("sshpass literal password", m.start(2), m.end(2))
    for m in KV_PAT.finditer(text):
        if not is_placeholder(m.group(3)):
            yield Hit("literal " + m.group(1).lower() + " value", m.start(3), m.end(3))
    for pat in _NAMED:
        for m in pat.finditer(text):
            val = m.group(2)
            if token_like(val) and not val.startswith(("/", "~", ".", "ssh-")):
                yield Hit("literal %s value" % m.group(1).lower(), m.start(2), m.end(2))


def scan_line(text):
    """A short description of the first credential in one line, or None."""
    for hit in find_values(text):
        return hit.what
    return None


# --- a name and its value, as the mask asks ----------------------------------

# A name that says it: `DB_PASS`, `aws_secret_access_key`, `secretKey`,
# `AZURE_PAT`. `key`, `auth` and `credentials` alone say less (`weak`).
_WORD = (r"(?:(?P<word>pass(?:word|wd|phrase|code)?|pwd|secret|token|psk|pat"
         r"|(?:api|access|private|pre[_-]?shared|shared|auth|client|sign(?:ing)?|encrypt(?:ion)?"
         r"|secret|account|master|service|admin|license|webhook|app)[_-]?key)"
         r"|(?P<weak>key|auth|credentials?))(?:[_-]?(?:base|value|\d{1,3}))?(?![A-Za-z0-9_])")
# What stands between: `=`, `: `, ` => `, `:-`, `["NAME"] = `, `NAME: str = `,
# `('NAME', 'value')`, `NAME 'value'`, `<name>value<`; behind a flag a space.
_BETWEEN = (r"""(?P<mid>(?P<close>(?:["'\])}][ \t]{0,8}){0,3})[ \t]{0,40}(?:"""
            r"""(?P<sep>:[ \t]*[&?\w.<>\[\]|]{1,40}[ \t]+=[ \t]+|=>|:=|=|:-|:(?!:))[ \t]{0,40}"""
            r"""|(?P<comma>,[ \t]*|)(?=["'`])|(?P<xml>>))|[ \t]{1,40}(?P<flag>)(?![-=:"'`|<\[(]))""")
_VALUE = (r"""(?:(?:[A-Za-z_][\w.:]{0,40}\([ \t]*)?[bBrRfFuUL@$]{0,2}"""
          r"""(?:"(?P<dq>[^"\n]{8,2000})|'(?P<sq>[^'\n]{8,2000})|`(?P<bq>[^`\n]{8,2000}))"""
          r"""|(?P<bare>(?:(?!</\w)[^\s'"`]){8,400}))""")
NAME_VALUE_PAT = re.compile("(?i)" + _WORD + _BETWEEN + _VALUE)
AUTH_PAT = re.compile(r"""(?i)\bauthorization["']{0,2}[ \t]*[:=,][ \t]*["'`]?(?:([a-z]{3,12})[ \t]+)?"""
                      r"""([^\s"'`]{8,})""")
# `NAME   value` as a table prints it: `reg query`, `Get-ChildItem env:`, setx.
TABLE_PAT = re.compile(r"(?m)(?:^|[\"'])[ \t]*(?:setx[ \t]+)?(?:[A-Z0-9]+_)+(?:PASS(?:WORD|WD)?|TOKEN|SECRET|KEY|PAT)"
                       r"[ \t]+(?:REG_\w+[ \t]+)?([^\s'\"`]{8,400})[ \t]*(?=$|[\"'])")
# `name: API_TOKEN` and, in the next field or line, `value: …`.
PAIR_PAT = re.compile(r"""(?i)\bname["']?[ \t]*[:=][ \t]*["']?[ \t]*[\w.-]{0,60}?""" + _WORD
                      + r"""["']?[\s,]{1,60}["']?[ \t]*value["']?[ \t]*[:=][ \t]*["']?[ \t]*"""
                      r"""(?P<val>[^\s"'`,}]{8,400})""")
LOGIN_PAT = re.compile(r"(?i)\blogin[ \t]+[\w.@+-]{1,100}[ \t]+password[ \t]+([^\s\"'`(][^\s\"'`]{3,})")
SSHPASS_BARE_PAT = re.compile(r"sshpass[ \t]+-p[ \t]*([^\s'\"`$]\S{3,})")

_NAME_BEFORE_RE = re.compile(r"[\w.-]*$")
_BARE_RE = re.compile(r"(?:(?!</\w)[^\s'\"`])*")       # `</event>` closes the line of a Monitor
_CUT_RE = re.compile(r"[,;&(){}\[\]]")
# A cursor, a marker of a tokenizer, a public half: no secret, whatever follows.
_HARMLESS_NAME_RE = re.compile(
    r"(?i)(?:next|prev(?:ious)?|page|cursor|continuation|sync|start|end|pad|eos|bos|unk|cls|sep|mask)[_-]?token$"
    r"|(?:public|pub|primary|foreign|sort|cache|partition|object|restore|row|host|dedup|idempotency)[_-]?key(?:[_-]?token)?$"
    r"|(?:by|com|over|sur|tres)pass$")
_TEMPLATE_RE = re.compile(r"\$[{(]|\{\{|\{\w*\}|%[(s]|<[a-z_ -]+>")
_ENV_NAME_RE = re.compile(r"[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+")
_DATE_RE = re.compile(r"\d{4}-\d\d-\d\d(?:[T ]|$)")
_FINGERPRINT_RE = re.compile(r"[0-9a-f]{7,12}")
_HASH_RE = re.compile(r"(?:sha\d+[:-])?(?:[0-9a-f]{40}|[0-9a-f]{64})")
_CALL_RE = re.compile(r"\{?[A-Za-z_$][\w$]*(?:(?:\.|::|->|\?\.)[A-Za-z_$][\w$]*)*[(\[<]")
_METHOD_RE = re.compile(r"[a-z_]+(?:\.[a-z_]+)+\(")
_CODE_RE = re.compile(r"\[[^\]]{1,40}\]|\{\d+,?\d*\}|\(\?|\\[wdsbAZ]|::|\(&|\w\(\)|^/\^|\$/$")
_ATTRIBUTE_RE = re.compile(r"[A-Za-z_$][\w$]*(?:(?:\.|::|->|\?\.)[A-Za-z_$][\w$]*)+")
_WORDS_RE = re.compile(r"(?:[A-Za-z]+\d{0,4}|v?\d+)(?:[-_./:@+]+(?:[A-Za-z]+\d{0,4}|v?\d+)){2,}")
_TWO_WORDS_RE = re.compile(r"[A-Za-z]+\d{0,4}[-_./:@+#][A-Za-z]+\d{0,4}")
_IDENTIFIER_RE = re.compile(r"[A-Za-z_$][A-Za-z_$]*\d{0,3}[A-Za-z_$]*")
_PATH_RE = re.compile(r"(?:~|\.{1,2})?/(?:$|home|etc|var|run|tmp|opt|usr|srv|dev|mnt|root|proc|sys|data|app|api|v\d)"
                      r"|~/|\.{1,2}/|[A-Za-z]:\\|[a-z][a-z0-9+.-]*://|ssh-(?:rsa|ed25519|dss)")


def _is_value(val, word, caps=False, bare=False, loose=False):
    """Is this text behind that name a value, or code, a path, a label?

    `caps`: the name is written as an env name; `bare`: the text has no quotes;
    `loose`: besides, it stands behind `: ` or ` = `, in a source file mostly an
    expression."""
    if len(val) < 8 or re.search(r"\s", val) or not token_like(val):
        return False
    if (_TEMPLATE_RE.search(val) or _ENV_NAME_RE.fullmatch(val) or _DATE_RE.match(val)
            or _PATH_RE.match(val) or (val[0] == "/" and _WORDS_RE.fullmatch(val[1:]))
            or (bare and (_METHOD_RE.match(val) or (loose or not caps) and _CALL_RE.match(val)))):
        return False
    if word and word.lower().startswith(("pass", "pwd")):
        return not (loose and _ATTRIBUTE_RE.fullmatch(val))
    if _FINGERPRINT_RE.fullmatch(val) or _CODE_RE.search(val) or (
            loose and re.match(r"[a-z]\w*=\w", val)):
        return False
    if word is None and (_WORDS_RE.fullmatch(val) or val.count("-") > 2 or not caps and (     # a UUID, a cache key
            len(val) < 20 or _HASH_RE.search(val) or not re.fullmatch(r"[\w+/=.-]+", val))):
        return False
    return not (bare and not caps and (
        all(_IDENTIFIER_RE.fullmatch(part) for part in re.split(r"\.|::|->", val))
        or loose and any(p.fullmatch(val) for p in (_ATTRIBUTE_RE, _WORDS_RE, _TWO_WORDS_RE))))


def _named(line):
    """(start, end) of each value that stands behind a name in one line."""
    pos = 0
    while m := NAME_VALUE_PAT.search(line, pos):
        pos = m.start("mid")
        before = _NAME_BEFORE_RE.search(line, max(0, m.start() - 80), m.start()).group(0)
        word, name = m.group("word"), before + line[m.start():pos]
        whole = (word or "").lower() in ("", "pass", "pat", "psk", "pwd")     # `bypass`, `monkey`, but `dbPass`
        inside = before[-1:].isalpha() and not name.isupper() and not (
            before[-1:].islower() and line[m.start()].isupper())
        if ((whole and inside) or _HARMLESS_NAME_RE.search(name)
                or m.group("flag") is not None and not before.startswith("-")
                or name == "PASS" and line[pos:pos + 2] == ": "                 # the result of a test
                or m.group("comma") and not re.search("[\"']", m.group("close"))
                # `"$password" 2>x`, `'[id="password"]').fill("x")`: the quote ends the text with the name
                or m.group("comma") == "" and line[m.end("comma") - 1] not in " \t"):
            continue
        kind = next(k for k in ("dq", "sq", "bq", "bare") if m.group(k) is not None)
        start, end = m.span(kind)
        bare = kind == "bare"
        if bare:
            end = _bare_end(line, start, end, "&#" if line[:m.start() - len(before)][-1:] in ("?", "&") and name
                            else "<" if m.group("xml") else "")
            if m.group("flag") is not None and re.match(r"\w+=", line[start:end]):
                continue
        val = line[start:end]
        start += len(val) - len(val.lstrip())
        end -= len(val) - len(val.rstrip())
        if kind == "bq":                                 # mostly prose: the key `…`, after its pass `…`
            if whole and m.group("comma") == "":
                continue
            bare = True
        sep = m.group("sep") or ""
        loose = bare and m.group("flag") is None and (
            sep[:1] == ":" or m.start("sep") > 0 and line[m.start("sep") - 1] in " \t" or kind == "bq")
        if _is_value(line[start:end], word, name.isupper(), bare, loose):
            if bare and end == m.end(kind):
                end = _BARE_RE.match(line, end).end()
            yield start, end
            pos = end


def _bare_end(line, start, end, stops):
    """Where a value without quotes ends: a password may hold any sign, but in
    `f(token=…, x=1)`, in a URL and in a minified script the next part begins."""
    for stop in stops:
        end = (line.find(stop, start, end) + 1 or end + 1) - 1
    if re.search(r"[(){}\[\]=]", line[start:end].rstrip(")]},;=")):
        cut = _CUT_RE.search(line, start, end)
        if cut and cut.start() - start >= 8 and cut.group(0) in ",;&)]}":
            end = cut.start()
    return start + len(line[start:end].rstrip(")]},;"))


def _unnamed_forms(view):
    """The few forms a name does not stand right in front of its value."""
    for m in AUTH_PAT.finditer(view):
        if not is_placeholder(m.group(2)) and not _TEMPLATE_RE.search(m.group(2)) and (
                token_like(m.group(2)) or (m.group(1) or "").lower() == "basic"):
            yield m.span(2)
    for m in BEARER_PAT.finditer(view):
        if token_like(m.group(2)):
            yield m.span(2)
    for m in TABLE_PAT.finditer(view):
        if _is_value(m.group(1), "token", bare=True, loose=True):
            yield m.span(1)
    for m in PAIR_PAT.finditer(view):
        if _is_value(m.group("val"), m.group("word")):
            yield m.span("val")
    for pat in (LOGIN_PAT, SSHPASS_BARE_PAT, SSHPASS_PAT):
        for m in pat.finditer(view):
            if not is_placeholder(m.group(m.lastindex)):
                yield m.span(m.lastindex)


# --- a private key -----------------------------------------------------------

_BANNER_RE = re.compile(r"-----(BEGIN|END) [A-Z ]*PRIVATE KEY(?: BLOCK)?-----")
_KEY_RUN_RE = re.compile(r"[A-Za-z0-9+/=]{16,}")
_KEY_REST_RE = re.compile(r"[\s>|+:\d-]*([A-Za-z0-9+/]{1,15}={0,2})")     # the short last line
_KEY_HEAD_RE = re.compile(r"[\s>|+:\d-]*(?:[A-Z][A-Za-z-]+: [^\n]*)?")    # `Proc-Type: …` or nothing
MAX_KEY_CHARS = 20_000


def _lines(view, pos, end):
    while pos < end:
        stop = view.find("\n", pos, end) + 1 or end
        yield pos, view[pos:stop]
        pos = stop


def _lines_back(view, pos, low):
    while pos > low:
        start = max(low, view.rfind("\n", low, pos - 1) + 1)
        yield start, view[start:pos]
        pos = start


def _key_bodies(view):
    """(start, end) of the lines of a private key, next to a banner of it: a
    whole key, one cut by `head` or `tail`, or behind the prefix of grep or diff."""
    done = 0
    for m in _BANNER_RE.finditer(view):
        if m.group(1) == "BEGIN":
            start = end = None
            for pos, line in _lines(view, m.end(), min(len(view), m.end() + MAX_KEY_CHARS)):
                run = _KEY_RUN_RE.search(line)
                if run:
                    start = pos + run.start() if start is None else start
                    end = pos + run.end()
                elif start is not None and (rest := _KEY_REST_RE.match(line)):
                    end = pos + rest.end()
                    break
                elif not _KEY_HEAD_RE.fullmatch(line.rstrip("\n")):
                    break
            if start is not None:
                done = end
                yield start, end
        elif m.start() > done:
            low = max(done, m.start() - MAX_KEY_CHARS)
            first = last = None
            for pos, line in _lines_back(view, m.start(), low):
                run = _KEY_RUN_RE.search(line)
                if run:
                    first, last = pos + run.start(), last or pos + run.end()
                elif last is None and line.strip() and (rest := _KEY_REST_RE.match(line)):
                    first, last = pos + rest.start(1), pos + rest.end()
                elif line.strip() and last is not None:
                    break
            if last is not None and _KEY_RUN_RE.search(view, first, last):
                done = m.end()
                yield first, last


# --- masking -----------------------------------------------------------------

# A cheap look before the patterns: without one of these none can match.
_HINTS = ("pass", "pwd", "psk", "secret", "token", "key", "auth", "credential", "bearer", "://",
          "ghp_", "gho_", "ghs_", "ghr_", "ghu_", "glpat-", "sk-", "k_live_", "pk_", "akia", "aiza", "gocspx-",
          "ya29.", "hf_", "npm_", "xox", "webhooks/", "hooks.slack", "cfat_", "cfut_", "cfk_", ".eyj")
_HINT_RE = re.compile(r"\d{8}:[\w-]{35}|:(?: {1,8}/){2}|(?<![A-Za-z])[Pp][Aa][Tt](?![A-Za-z])|[MN][\w-]{23,25}\.[\w-]{6}\.")
# An escape in the JSON of a remote tool, any number of times over.
_ESCAPE_RE = re.compile(r"(?<!\\)\\+(u00(?:2[267]|3[cdeCDE])|[\"'nrt/])")
_COLOUR_RE = re.compile(r"(?:\x1b|\\+(?:u001[bB]|x1[bB]|033|e))\[[0-9;]{0,12}m")
_REST_RE = re.compile(r"[A-Za-z0-9_-]{0,200}")


def _plain_view(text):
    """`text` as it reads once its JSON escapes are undone, the same length, so a
    place found here is the same place there: `\\"` is a quote, `\\n` ends a line.
    The codes of colours become spaces."""
    def undo(m):
        pad = " " * (len(m.group(0)) - 1)
        esc = m.group(1)
        if esc[0] == "u":
            esc = chr(int(esc[1:], 16))
        return esc + pad if esc in "\"'" else pad + {"n": "\n", "r": " ", "t": " "}.get(esc, esc)
    if "[" in text:
        text = _COLOUR_RE.sub(lambda m: " " * len(m.group(0)), text)
    if "\\" in text:
        text = _ESCAPE_RE.sub(undo, text)
    return text.replace("\r", " ")


def _hinted(text):
    low = text.lower()
    return any(h in low for h in _HINTS) or _HINT_RE.search(text) is not None


def hide(text, mark=MARK):
    """(`text` with each credential replaced by `mark`, how many)."""
    view = _plain_view(text)
    if not _hinted(view):
        return text, 0
    spans = list(_key_bodies(view)) + list(_unnamed_forms(view))
    pos = 0
    for line in view.split("\n"):
        if _hinted(line):
            for hit in _known(line):
                if line.startswith("-----BEGIN", hit.start) or (      # a `task-…`, `disk-…`
                        line.startswith("sk-", hit.start) and line[:hit.start][-1:].isalnum()):
                    continue
                end = hit.end if hit.what == "password in a URL" else _REST_RE.match(line, hit.end).end()
                spans.append((pos + hit.start, pos + end))
            spans += [(pos + a, pos + b) for a, b in _named(line)]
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


def hide_field(name, text):
    """`hide` for a text whose NAME is the field of an object, not in the text."""
    m = re.search("(?i)" + _WORD + "$", name)
    if m and not _HARMLESS_NAME_RE.search(name) and _is_value(text, m.group("word"), name.isupper()):
        return MARK, 1
    return hide(text)
