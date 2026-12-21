"""Issue 1494 — the exact `airuleset.py secret relay` argv, for rule E.

`python3 ~/devel/airuleset/airuleset.py secret relay --from <name>:<root>/a
--to <name>:<root>/b` copies a key file between two fleet accounts and prints
only metadata (cli_vault_relay.py), so its two VALUES name the key-file root
by design. This pure token parser decides whether a tokenized segment is that
command and returns the indices of the two values; vault_keyroot accounts them
and adds the segment-level conditions (command position, no input redirect,
nothing piped into it, piped out only into text filters).

Kept apart from vault_keyroot (already past its ~1000-line budget). It never
imports it: the caller passes the fd-redirect pattern it already owns.

The shape, every part required:
- token 0 is a bare `python3` / `python3.N` (no path, no interpreter option,
  nothing in front: an assignment, `env`, `sudo` or `timeout` would make
  token 0 something else);
- token 1 is `airuleset.py`, `./airuleset.py` or `~/devel/airuleset/
  airuleset.py` (or `/home/<user>/devel/...`), never another script path;
- tokens 2-3 are `secret relay`;
- the rest is exactly one `--from V` / `--from=V` and one `--to V` / `--to=V`
  (V non-empty, not an option), apart from fd dups and /dev/null discards.
"""
import re

INTERPRETER_RE = re.compile(r"python3(?:\.\d+)?")
SCRIPT_RE = re.compile(r"(?:\./)?airuleset\.py"
                       r"|(?:~|/home/[a-z_][a-z0-9_-]*)/devel/airuleset/airuleset\.py")
FLAGS = ("--from", "--to")


def relay_value_indices(tk, noise_re):
    """The two value indices of a relay argv `tk`, else an empty set.

    `noise_re` matches the redirect tokens that cannot write anywhere
    (vault_keyroot.SAFE_REDIRECT_RE); every other extra token refuses."""
    if (len(tk) < 4 or not INTERPRETER_RE.fullmatch(tk[0])
            or not SCRIPT_RE.fullmatch(tk[1]) or tk[2:4] != ["secret", "relay"]):
        return set()
    found, i = {}, 4
    while i < len(tk):
        tok = tk[i]
        if noise_re.match(tok):
            i += 1
            continue
        key, eq, inline = tok.partition("=")
        if key not in FLAGS or key in found:
            return set()
        if eq:
            idx, value, i = i, inline, i + 1
        elif i + 1 < len(tk):
            idx, value, i = i + 1, tk[i + 1], i + 2
        else:
            return set()
        if not value or value.startswith("-") or noise_re.match(value):
            return set()
        found[key] = idx
    return set(found.values()) if len(found) == len(FLAGS) else set()
