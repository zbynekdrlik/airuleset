"""Issue 1494 — the exact `airuleset.py secret relay` argv, for rule E.

`python3 ~/devel/airuleset/airuleset.py secret relay --from <name>:<root>/a
--to <name>:<root>/b` copies a key file between two fleet accounts and prints
only metadata (cli_vault_relay.py), so its two VALUES name the key-file root
by design. This pure token parser decides whether a tokenized segment is that
command and returns the indices of the two values; vault_keyroot accounts them
and adds the segment-level conditions (command position, no input redirect,
nothing piped into it, piped out only into the same inert sinks as a #1160
repo consumer, no rebound name).

Kept apart from vault_keyroot (already past its ~1000-line budget). It never
imports it: the caller passes the fd-redirect pattern it already owns.

The shape, every part required:
- token 0 is a bare `python3` / `python3.N` (no path, no interpreter option,
  nothing in front: an assignment, `env`, `sudo` or `timeout` would make
  token 0 something else);
- token 1 is `airuleset.py`, `./airuleset.py` or `~/devel/airuleset/
  airuleset.py` (or `/home/<user>/devel/...`), never another script path;
- tokens 2-3 are `secret relay`;
- then exactly one `--from V` / `--from=V` and one `--to V` / `--to=V`, each
  V the `<fleet name>:<root>/<file>` shape the CLI itself takes (plain
  characters only: no glob, no expansion, no `..`);
- fd dups and `>/dev/null`-style discards only at the END, a bare `2>` only
  as the very last token (what the splitter leaves of `2>&1`), so a redirect
  can never take a flag or a value as its target.

What this cannot see, as for every named consumer (#1160): code planted in
the cwd (`cd /tmp/x && python3 airuleset.py …`) or an exported PYTHONPATH
from an earlier command runs whatever it likes. Such code never needs the
root in its argv, so this allowance gives it nothing it did not have; the
guard exists to keep a session from printing a value by accident.
"""
import re

INTERPRETER_RE = re.compile(r"python3(?:\.\d+)?")
SCRIPT_RE = re.compile(r"(?:\./)?airuleset\.py"
                       r"|(?:~|/home/[a-z_][a-z0-9_-]*)/devel/airuleset/airuleset\.py")
_PART = r"[A-Za-z0-9_.+@=,-]+"
VALUE_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.@-]*:(?:~/)?\.secrets/%s(?:/%s)*"
                      % (_PART, _PART))
BARE_OP_RE = re.compile(r"\d*>&?")      # a redirect operator without its target
FLAGS = ("--from", "--to")


def _plain_value(value):
    return bool(VALUE_RE.fullmatch(value)) and ".." not in value


def relay_value_indices(tk, noise_re):
    """The two value indices of a relay argv `tk`, else an empty set.

    `noise_re` matches the redirect tokens that cannot write anywhere
    (vault_keyroot.SAFE_REDIRECT_RE); they may only trail the two flags."""
    if (len(tk) < 4 or not INTERPRETER_RE.fullmatch(tk[0])
            or not SCRIPT_RE.fullmatch(tk[1]) or tk[2:4] != ["secret", "relay"]):
        return set()
    found, i, tail = {}, 4, False
    while i < len(tk):
        tok = tk[i]
        if noise_re.match(tok):
            if BARE_OP_RE.fullmatch(tok) and i != len(tk) - 1:
                return set()
            tail, i = True, i + 1
            continue
        if tail:
            return set()
        key, eq, inline = tok.partition("=")
        if key not in FLAGS or key in found:
            return set()
        if eq:
            idx, value, i = i, inline, i + 1
        elif i + 1 < len(tk):
            idx, value, i = i + 1, tk[i + 1], i + 2
        else:
            return set()
        if not _plain_value(value):
            return set()
        found[key] = idx
    return set(found.values()) if len(found) == len(FLAGS) else set()
