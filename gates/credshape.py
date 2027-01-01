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
a:b`, a cookie, a column of a table), one of only letters or only digits, shorter than 8 characters
or with a space, and, unless it is a password, 7 to 12 hex digits (a fingerprint).
"""
import re
import string
from array import array
from bisect import bisect_left, bisect_right
from functools import lru_cache
from typing import NamedTuple

MARK = "<<REDACTED>>"

# --- known formats (both readers) --------------------------------------------

# Where a short prefix may begin: not inside a word, but right behind a `\n`.
_EDGE = r"(?:(?<![A-Za-z0-9])|(?<=\\[nrt]))"
SECRET_PREFIX_PAT = re.compile(
    r"gh[oprsu]_[A-Za-z0-9]{20,}"
    r"|github_pat_[A-Za-z0-9_]{20,}"
    r"|gl(?:pat|rt|dt|cbt)-[A-Za-z0-9_-]{20,}(?:\.[0-9a-z]{2}\.[0-9a-z]{9})?"
    r"|sk-ant-[a-z]{2,6}\d{2}-[A-Za-z0-9_-]{20,}"
    r"|sk-(?:proj|svcacct|admin)-[A-Za-z0-9_-]{20,}"
    r"|sk-or-v\d-[A-Za-z0-9]{32,}"                          # OpenRouter
    r"|sk-[A-Za-z0-9]{20,}"
    r"|[rs]k_live_[A-Za-z0-9]{20,}"
    r"|" + _EDGE + r"pk_\d{5,}_[A-Z0-9]{24,}"               # ClickUp
    r"|A[KS]IA[0-9A-Z]{16}"
    r"|AIza[0-9A-Za-z_-]{35}"
    r"|" + _EDGE + r"GOCSPX-[A-Za-z0-9_-]{20,}"
    r"|" + _EDGE + r"ya29\.[A-Za-z0-9_-]{30,}"
    r"|" + _EDGE + r"tskey-[a-z]+-[A-Za-z0-9-]{16,}"        # Tailscale
    r"|" + _EDGE + r"hf_[A-Za-z0-9]{30,}"
    r"|AGE-SECRET-KEY-1[A-Z0-9]{40,}"
    r"|npm_[A-Za-z0-9]{36}"
    r"|" + _EDGE + r"(?:whsec_[A-Za-z0-9+/]{24,}|SG\.[\w-]{16,}\.[\w-]{16,}|dckr_pat_[\w-]{20,}|pypi-[\w-]{50,}"
    r"|hvs\.[\w-]{20,}|gsk_[A-Za-z0-9]{40,}|xai-[A-Za-z0-9]{40,}|shp(?:at|ca|pa|ss)_[a-f0-9]{32})"
    r"|xox[baprs]-[A-Za-z0-9-]{10,}"
    r"|discord(?:app)?\.com/api/webhooks/\d{5,}/[A-Za-z0-9_-]{20,}"
    r"|hooks\.slack\.com/services/T\w+/B\w+/[A-Za-z0-9]{20,}"
    r"|(?<![A-Za-z0-9])cf(?:at|ut|k)_[A-Za-z0-9_-]{40,}"
    r"|(?<![\w:])\d{8,10}:[A-Za-z0-9_-]{35}(?![\w-])"       # a Telegram bot
    r"|-----BEGIN [A-Z ]*PRIVATE KEY(?: BLOCK)?-----"
)
JWT_PAT = re.compile(r"eyJ[A-Za-z0-9_-]{10,9000}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}")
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
                      r"[ \t]*:[ \t]+([^\s'\"#,{}\[\]]{8,})(?=[ \t]*(?:#.*)?$)")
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
    r"|^[^*]{0,12}\*{8,}[^*]{0,4}$",                        # masked by the tool itself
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

# A name that says it: `DB_PASS`, `aws_secret_access_key`, `secretKey`, `AZURE_PAT`,
# `API_TOKEN_PROD`. `key`, `auth` and `credentials` alone say less (`weak`).
_WORD = (r"(?:(?P<word>(?:api|access|private|pre[_-]?shared|shared|auth|client|sign(?:ing)?|encrypt(?:ion)?"
         r"|secret|account|master|service|admin|license|webhook|app)[ _-]?key"
         r"|pass(?:word|wd|phrase|code|wort)?|pwd|pswd|pw|heslo|secret|token|psk|pat)"
         r"|(?P<weak>key|auth|credentials?))(?P<more>\d{1,3}|(?:[_-]{1,2}[A-Za-z0-9]{1,30}){1,4}"
         r"|(?-i:(?:[A-Z][a-z0-9]{1,20}){1,3})|s|)(?![A-Za-z0-9_])")
_PASS_RE = re.compile("(?i)pass|pw|pswd|heslo")
# A name that goes on so is of something else: `TOKEN_FILE`, `secretName`.
_OTHER_THINGS = frozenset(
    "file files path dir name names url uri id ids ttl type len length count size limit max min exp expires expiry "
    "expiration at age hash field label prefix suffix policy version ref env var re regex pattern pat format hint reset "
    "required valid status error budget usage used cache provider store manager arn fingerprint source class input "
    "with no column param header placeholder command cmd script check scope kind user owner is in by for from to".split())
# What stands between: `=`, `: `, ` => `, `:-`, `["NAME"] = `, `NAME: str = `,
# `('NAME', 'value')`, `NAME 'value'`, `<name>value<`; behind a flag a space.
_BETWEEN = (r"""(?P<mid>(?P<close>(?:["'\])}*][ \t]{0,8}){0,4})[ \t]{0,40}(?:"""
            r"""(?P<sep>[!?]?:[ \t]*[&?\w.<>\[\]|']{1,40}(?:[ \t]str)?(?:[ \t]+=[ \t]+|=(?=["'`]))|=>|:=|:-"""
            r"""|(?:[=!]==?|\|\||\?\?|or|string[ \t]+=)(?=[ \t]*["'`])|(?:is|je):?(?=[ \t])|=|:(?!:))(?:\*\*)?[ \t]{0,40}"""
            r"""|(?P<comma>,[ \t]*|)(?=["'`])|(?P<xml>>))|[ \t]{1,40}(?P<flag>)(?![-=:"'`|<\[(]))""")
_BARE = r"""(?:(?!</\w)[^\s'"`])"""                        # `</event>` closes the line of a Monitor
NAME_VALUE_PAT = re.compile("(?i)" + _WORD + _BETWEEN + r"""(?:(?:[A-Za-z_][\w.:]{0,40}\([ \t]*|[\[{(][ \t]*)?[bBrRfFuUL@$]{0,2}"""
                            r"""(?P<quote>["'`])|(?P<bare>""" + _BARE + "{8,240}))")
AUTH_PAT = re.compile(r"""(?i)\bauthorization["']{0,2}[ \t]*[:=,][ \t]*["'`]?(?:([a-z][a-z0-9-]{2,20})[ \t]+)?"""
                      r"""([^\s"'`]{8,})""")
LOGIN_PAT = re.compile(r"(?i)\blogin(?:[ \t]+[\w.@+-]{1,100}[ \t]+password[ \t]+([^\s\"'`(][^\s\"'`]{3,})"
                       r"|\s{1,40}[\w.@+-]{1,100}\s{1,40}password[ \t]+(?=\S*\d)(?=\S*[A-Za-z])([^\s\"'`(]{8,}))")
SSHPASS_BARE_PAT = re.compile(r"sshpass[ \t]+-p[ \t]*([^\s'\"`$]\S{3,})")
STATEMENT_PAT = re.compile(r"""(?i)(?:\bIDENTIFIED[ \t]+BY|ConvertTo-SecureString)[ \t]+(?:-String[ \t]+)?["']([^"'\s]{8,})""")

# A name and its value as two cells or two fields: `name`, `val`, `q` a quote before it.
_NAME = r"(?P<name>[\w.-]{0,60}?" + _WORD + ")"
_LONG_NAME = _NAME.replace("[\\w.-]", "[\\w./:-]")           # `/prod/db_password`, `Smtp:Password`
_VAL = r"""(?P<q>["'`]?)(?P<val>""" + _BARE + "{8,400})"
_IS = r"""["']?[ \t]*[:=][ \t]*"""
_ROWS = [re.compile("(?im)" + pat) for pat in (
    # `reg query`, `Get-ChildItem env:`, setx; psql, markdown; a flag and the next item of a list
    r"""(?:^|["'])[ \t]*(?:setx[ \t]+)?""" + _NAME + r"(?P<gap>[ \t]+(?:REG_\w+[ \t]+)?)" + _VAL + r"""[ \t]*(?=$|["'])""",
    r"""(?:^|[|│┃"'])[ \t]*[`*]{0,3}""" + _NAME + r"[`*]{0,3}[ \t]*[|│┃][ \t]*" + _VAL.replace(r"\s'", r"\s|│┃'")
    + r"""[`*]{0,3}[ \t]*(?=$|[|│┃"'])""",
    r"""(?:^|["'])[ \t]*(?:-[ \t]+)?["']?--?""" + _NAME + r"""["']?,?[ \t]*\\?\n[ \t]*(?:-[ \t]+)?""" + _VAL + r"""["']?,?[ \t]*(?=$|["'])""",
    r"""(?:^|["'])[ \t]*(?:-[ \t]+)?["']?""" + _NAME + r"""["']?:[ \t]*[|>]?[-+]?[ \t]*\n[ \t]+""" + _VAL + r"""["']?[ \t]*(?=$|["'])""",
    r"""/v[ \t]+["']?""" + _NAME + r"""["']?[ \t]+(?:/t[ \t]+REG_\w+[ \t]+)?/d[ \t]+""" + _VAL,
    # `{"key": "DB_PASSWORD", "sensitive": true, "value": "…"}`, yaml, xml, and the other way round
    r"\b(?:name|key|variable|field)" + _IS + r"""["']?[ \t]*""" + _LONG_NAME + r"""["']?[\s,]{1,60}"""
    r"""(?:["']?\w{1,30}""" + _IS + r"""[^\s,{}]{1,60}[\s,]{1,60}){0,3}["']?(?:value|text|string)""" + _IS + _VAL,
    r"\b(?:value|text|string)" + _IS + _VAL + r"""["'`]?[\s,]{1,60}["']?(?:name|key|variable)""" + _IS + r"""["']?""" + _LONG_NAME,
    r"<key>" + _NAME + r"</key>\s{0,60}<string>" + _VAL,
)]

_WORD_LAST_RE = re.compile("(?i)" + _WORD + "$")
_NAME_SIGNS = string.ascii_letters + string.digits + "_.-"
_BARE_RE = re.compile(_BARE + "*")
_CUT_RE = re.compile(r"[,;&(){}\[\]]")
_NEXT_FIELD_RE = re.compile(r"[,;&][A-Za-z_][\w.-]{0,40}[=:]")
# A cursor, a marker of a tokenizer, a public half: no secret, whatever follows.
_HARMLESS_NAME_RE = re.compile(
    r"(?i)(?:next|prev(?:ious)?|page|cursor|continuation|sync|start|end|pad|eos|bos|unk|cls|sep|mask)[_-]?token$"
    r"|(?:public[ _-]?|(?:pub|primary|foreign|sort|cache|partition|object|restore|row|host|dedup|idempotency)[_-]?)key"
    r"(?:[_-]?token)?$|(?:by|com|over|under|sur|tres|pk|high|low|band|all|multi|single|render)pass$")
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
_IDENTIFIER_RE = re.compile(r"[A-Za-z_$][A-Za-z_$]*\d{0,5}[A-Za-z_$]*")
_TURN_RE = re.compile(r"(?<=[a-z])[A-Z0-9]|(?<=[A-Z])[a-z0-9]|(?<=[0-9])[A-Za-z]")
_PATH_RE = re.compile(r"(?:~|\.{1,2})?/(?:$|home|etc|var|run|tmp|opt|usr|srv|dev|mnt|root|proc|sys|data|app|api|v\d)"
                      r"|~/|\.{1,2}/|[A-Za-z]:\\|[a-z][a-z0-9+.-]*://|ssh-(?:rsa|ed25519|dss)|id_(?:rsa|ed25519|ecdsa)"
                      r"|[\w./-]{1,200}\.(?:key|pem|crt|cer|pub|txt|json|ya?ml|env|asc|p12|pfx)$")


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
    if word and _PASS_RE.match(word):
        return not (loose and _ATTRIBUTE_RE.fullmatch(val))
    if _FINGERPRINT_RE.fullmatch(val) or _CODE_RE.search(val) or (
            loose and re.match(r"[a-z]\w*=\w", val)):
        return False
    if word is None and (_WORDS_RE.fullmatch(val) or val.count("-") > 2 or not caps and (     # a UUID, a cache key
            len(val) < 20 or _HASH_RE.search(val) or not re.fullmatch(r"[\w+/=.-]+", val))):
        return False
    if caps or not bare or not (
            all(_IDENTIFIER_RE.fullmatch(part) for part in re.split(r"\.|::|->", val))
            or loose and any(p.fullmatch(val) for p in (_ATTRIBUTE_RE, _WORDS_RE, _TWO_WORDS_RE))):
        return True
    return len(_TURN_RE.findall(val)) > 0.42 * len(val)                       # random signs turn more often


@lru_cache(4096)
def _says(before, word, weak, more):
    """(does this name speak of a credential, its word: None for one that says less)."""
    stem = word or weak
    if _HARMLESS_NAME_RE.search(before + stem):
        return False, None
    if (not word or word.lower() in ("pat", "psk")) and before[-1:].isalpha() and not (
            before[-1:].islower() and stem[0].isupper()) and not (before + stem).isupper():
        return False, None                               # `monkey`, `compat`, but `gitHubPat`
    if re.fullmatch(r"(?i)(?:[_-]?(?:base|value|\d{1,3}))?", more):
        return True, word
    parts = {part.lower() for part in re.findall(r"[A-Z]?[a-z]+|[A-Z]+", more)}
    if not word or parts & _OTHER_THINGS or re.search("(?i)secret|token|key|pass|pwd", more):
        return False, None                               # the last word of a name counts: `password_reset_token`
    return True, word if _PASS_RE.match(word) else None


def _reads(name):
    """`_says` for a whole name: `AuthToken` speaks of a token."""
    pos = 0
    while m := _WORD_LAST_RE.search(name, pos):
        says = _says(name[:m.start()], *m.group("word", "weak", "more"))
        if says[0] or not m.group("more"):
            return says
        pos = m.start("more")
    return False, None


def _named(view, base, line):
    """(start, end) in the view of each value that stands behind a name in one line."""
    pos = 0
    while m := NAME_VALUE_PAT.search(line, pos):
        word, mid = m.group("word"), m.start("mid")
        pos = m.start("more") if m.group("more") else mid
        lead = line[max(0, m.start() - 80):m.start()]
        before = lead[len(lead.rstrip(_NAME_SIGNS)):]
        at = m.start() - len(before)                     # where the name begins
        ahead = line[at - 1] if at else ""
        lead = "public " if not before and lead[-7:].lower() == "public " else ""
        name = before + line[m.start():mid]
        known, word = _says(lead + before, word, m.group("weak"), m.group("more"))
        if (not known or m.group("flag") is not None and not before.startswith("-")
                or name == "PASS" and line[mid:mid + 2] == ": "                 # the result of a test
                or m.group("comma") and not re.search("[\"']", m.group("close"))
                # `"$password" 2>x`, `'[id="password"]').fill("x")`: the quote ends the text with the name
                or m.group("comma") == "" and line[m.end("comma") - 1] not in " \t"):
            continue
        quote, sep = m.group("quote"), m.group("sep") or ""
        if m.group("comma") == "" and len(word or "") < 5 and (quote == "`" or not before):     # after its pass `…`
            continue
        bare = quote in (None, "`")
        loose = bare and m.group("flag") is None and (
            sep[:1] == ":" or m.start("sep") > 0 and line[m.start("sep") - 1] in " \t" or quote == "`")
        in_url = ahead in ("?", "&") and bool(name)
        if quote:
            start = m.end("quote")
            ends = [end - base for end in view.closings(base + start, quote, base + len(line))]
        else:
            start, end = m.span("bare")
            if name.isupper() and sep == "=" and ahead in ("", " ", "\t", "'", '"'):
                end = start + len(line[start:end].rstrip(")]},;"))              # `DB_PASSWORD=a(b,c` in a shell
            else:
                end = _bare_end(line, start, end, "&#" if in_url else "<" if m.group("xml") else "")
            if m.group("flag") is not None and re.match(r"\w+=[^=\s]", line[start:end]):      # `--secret id=x`
                continue
            ends = (end,)
        for end in ends:
            first = start + len(line[start:end]) - len(line[start:end].lstrip())
            last = first + len(line[first:end].rstrip())
            val = line[first:last]
            if m.group("comma") == "" and m.group("flag") is None and _WORDS_RE.fullmatch(val):
                continue                                                        # secret "app-tls-2024" not found
            if _is_value(val, word, name.isupper(), bare and not in_url and m.group("flag") is None, loose):
                if not quote and last == m.end("bare"):
                    last = _BARE_RE.match(line, last).end()
                yield base + first, base + last
                pos = last
                break


def _bare_end(line, start, end, stops):
    """Where a value without quotes ends: a password may hold any sign, but in
    `f(token=…, x=1)`, in a URL and in a minified script the next part begins."""
    for stop in stops:
        end = (line.find(stop, start, end) + 1 or end + 1) - 1
    if after := _NEXT_FIELD_RE.search(line, start, end):
        end = after.start()
    if re.search(r"[(){}\[\]=]", line[start:end].rstrip(")]},;=")):
        cut = _CUT_RE.search(line, start, end)
        if cut and cut.start() - start >= 8 and cut.group(0) in ",;&)]}":
            end = cut.start()
    return start + len(line[start:end].rstrip(")]},;:"))


def _unnamed_forms(view):
    """The few forms a name does not stand right in front of its value."""
    text = view.text
    for m in AUTH_PAT.finditer(text):
        if not is_placeholder(m.group(2)) and not _TEMPLATE_RE.search(m.group(2)) and (
                token_like(m.group(2)) or (m.group(1) or "").lower() == "basic"):
            yield m.span(2)
    for m in BEARER_PAT.finditer(text):
        if token_like(m.group(2)):
            yield m.span(2)
    for pat in (LOGIN_PAT, SSHPASS_BARE_PAT, SSHPASS_PAT, STATEMENT_PAT):
        for m in pat.finditer(text):
            if not is_placeholder(m.group(m.lastindex)) and not _TEMPLATE_RE.search(m.group(m.lastindex)):
                yield m.span(m.lastindex)
    for pat in _ROWS:
        for m in pat.finditer(text):
            name, gap = m.group("name"), m.groupdict().get("gap")
            known, word = _reads(name)
            if gap and "REG_" not in gap.upper():
                caps = name.isupper() and "_" in name
                known = known and (caps or len(gap) > 2 or "\t" in gap)
                word = word if "\t" in gap or word and _PASS_RE.match(word) else "token" if caps else None
            start, end = m.span("val")
            if known and name != "PASS" and _is_value(m.group("val"), word, bool(gap is None and name.isupper()), True, gap is not None):
                if m.group("q"):
                    end = max(end, view.closings(start, m.group("q"), len(text))[0])
                yield start, end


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
            stop = view.find("-----", m.end(), m.end() + MAX_KEY_CHARS)       # never past the next banner
            for pos, line in _lines(view, m.end(), stop if stop > 0 else min(len(view), m.end() + MAX_KEY_CHARS)):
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
            low = max(done, view.rfind("-----", max(0, m.start() - MAX_KEY_CHARS), m.start()), m.start() - MAX_KEY_CHARS)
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
_HINTS = ("pass", "pw", "psk", "secret", "token", "key", "auth", "credential", "bearer", "://", "identified", "securestring", "heslo", "pswd",
          "ghp_", "gho_", "ghs_", "ghr_", "ghu_", "glpat-", "glrt-", "gldt-", "glcbt-", "sk-", "k_live_", "pk_", "akia",
          "asia", "aiza", "gocspx-", "ya29.", "hf_", "npm_", "xox", "webhooks/", "hooks.slack", "cfat_", "cfut_", "cfk_",
          ".eyj", "whsec_", "sg.", "dckr_pat_", "pypi-", "hvs.", "gsk_", "xai-", "shpat_", "shpca_", "shppa_", "shpss_")
_HINT_RE = re.compile(r"\d{8}:[\w-]{35}|:(?: {1,8}/){2}|(?<![A-Za-z])[Pp][Aa][Tt](?![A-Za-z])|[MN][\w-]{23,25}\.[\w-]{6}\.")
# A code of a colour, or an escape in the JSON of a remote tool, any number of times over.
_ESCAPE_RE = re.compile(r"(?:\x1b|(?<!\\)\\+(?:u001[bB]|x1[bB]|033|e))\[[0-9;]{0,12}[mK]"
                        r"|(?<!\\)\\+(u00[2-7][0-9a-fA-F]|u250[23]|[\"'nrt/])")
_REST_RE = re.compile(r"[A-Za-z0-9_-]{0,200}")
MAX_VALUE = 20_000


class _View:
    """A text as it reads once its escapes are undone and its colours are gone:
    `\"` is a quote, `\n` ends a line. `span` carries a place back to the source."""

    def __init__(self, text):
        self._from, self._gone = array("q", [0]), array("q", [0])   # from this place on so many signs are missing
        self._width, self._level = array("q", [0]), array("b", [0])  # of the escaped sign that ends there
        if "\\" in text or "\x1b" in text:
            done, out, last, size = [], [], 0, 0
            for m in _ESCAPE_RE.finditer(text):
                out.append(text[last:m.start()])
                size += m.start() - last
                last, esc, level = m.end(), m.group(1), 0
                if esc:
                    sign = chr(int(esc[1:], 16)) if esc[0] == "u" else {"n": "\n", "r": " ", "t": "\t"}.get(esc, esc)
                    n = m.start(1) - m.start()
                    if sign in "\"'":                    # once more inside a text: 0, 1, 3, 7 … backslashes
                        level = n.bit_length() if esc[0] == "u" else (n ^ (n + 1)).bit_length() - 1
                    out.append(sign)
                    size += 1
                self._from.append(size)
                self._gone.append(last - size)
                self._width.append(last - m.start() if esc else 0)
                self._level.append(min(level, 99))
                if len(out) > 20_000:                    # small pieces cost more memory than their text
                    done.append("".join(out))
                    out = []
            text = "".join(done) + "".join(out) + text[last:]
        self.text = text.replace("\r", " ")

    def _place(self, i):
        return i + self._gone[bisect_right(self._from, i) - 1]

    def _escape(self, i, what):
        k = bisect_left(self._from, i + 1)
        return what[k] if 0 < k < len(self._from) and self._from[k] == i + 1 else 0

    def level(self, i):
        return self._escape(i, self._level)

    def span(self, start, end):
        return self._place(start), self._place(end - 1) + (self._escape(end - 1, self._width) or 1)

    def closings(self, start, quote, stop):
        """Where the text may end whose opening quote stands before `start`, the likely
        place first: a quote escaped more often than that one belongs to the text,
        unless it is followed by what follows the end of a text."""
        own, pos, stop = self.level(start - 1), start, min(stop, start + MAX_VALUE)
        near = self.text.find(quote, start, stop)
        if near < 0:                                     # cut off: to the end of the line
            return (stop,)
        while (pos := self.text.find(quote, pos, stop)) >= 0 and self.level(pos) > own:
            pos += 1
        far = pos if pos >= 0 else stop
        return (near, far) if self.text[near + 1:near + 2] in ("", *" \n\t,:;)]}") else (far, near)


def _hinted(text):
    low = text.lower()
    return any(h in low for h in _HINTS) or _HINT_RE.search(text) is not None


def hide(text, mark=MARK):
    """(`text` with each credential replaced by `mark`, how many)."""
    view = _View(text)
    if not _hinted(view.text):
        return text, 0
    spans = list(_key_bodies(view.text)) + list(_unnamed_forms(view))
    pos = 0
    for line in view.text.split("\n"):
        if _hinted(line):
            for hit in _known(line):
                if line.startswith("-----BEGIN", hit.start) or (      # a `task-…`, `disk-…`
                        line.startswith("sk-", hit.start) and line[max(0, hit.start - 1):hit.start].isalnum()):
                    continue
                spans.append((pos + hit.start, pos + _REST_RE.match(line, hit.end).end()))
            spans += _named(view, pos, line)
        pos += len(line) + 1
    if not spans:
        return text, 0
    merged = []
    for start, end in sorted(view.span(*s) for s in spans):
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
    known, word = _reads(name)
    if known and _is_value(text, word, name.isupper()):
        return MARK, 1
    return hide(text)


def field_names(obj):
    """What each field of an object is about: in `{"key": "DB_PASSWORD", "value":
    "…"}` the name of the value is the text of the other field."""
    low = {str(k).lower(): v for k, v in obj.items()}
    label = next((low[k] for k in ("name", "key", "variable") if isinstance(low.get(k), str)), "")
    return {k: label if label and str(k).lower() in ("value", "text", "string") else str(k) for k in obj}
