"""Every refusal of a guard of Bash calls that a test provokes must also be reachable through hooks/pre-bash.sh (#1586).

The door starts a guard only when one of its words occurs in the call. A guard that learns a new word passes its own
tests and would never run. So conftest.py watches ``subprocess.run`` here: a guard that refuses a Bash call without
standing in the answer of ``pre-bash.sh --which`` fails the test that provoked it."""
import json
import re
import subprocess
from pathlib import Path

import cli_config

DOOR = Path(__file__).resolve().parent.parent / "hooks/pre-bash.sh"
BEHIND = {name for name, _seconds in cli_config.bash_guards()}
_real_run = subprocess.run


def guard_of(args):
    """The guard behind the door that ``args`` starts by its file, or None."""
    words = [args] if isinstance(args, (str, bytes)) or not hasattr(args, "__iter__") else list(args)
    names = [m.group(1) for w in words for m in [re.search(r"(?:^|/)hooks/([\w-]+)\.sh$", str(w))] if m]
    return names[0] if len(names) == 1 and names[0] in BEHIND else None


def is_bash_call(payload):
    try:
        call = json.loads(payload)
    except ValueError:
        return False                    # a call nobody can read is the vault guard's, which always runs
    given = call.get("tool_input") if isinstance(call, dict) and call.get("tool_name", "Bash") == "Bash" else None
    return isinstance(given, dict) and isinstance(given.get("command"), str) and bool(given["command"])


def run(*args, **kw):
    done = _real_run(*args, **kw)
    name = guard_of(args[0] if args else kw.get("args"))
    if name and done.returncode == 2 and kw.get("input") and "fail-closed" not in str(done.stderr):       # a guard that broke judged no words
        text = kw["input"] if isinstance(kw["input"], str) else kw["input"].decode("utf-8", "replace")
        if is_bash_call(text):
            started = _real_run(["bash", str(DOOR), "--which"], input=text, capture_output=True, text=True, check=True).stdout.split()
            assert name in started, "%s refuses this call, but hooks/pre-bash.sh would not start it (add its word there): %s" % (name, text[:400])
    return done


def wired():
    """The text of settings/hooks.json with every guard behind the door as its own entry, for a test that asks whether a guard is on."""
    root = DOOR.parent.parent
    doc = json.loads((root / "settings/hooks.json").read_text(encoding="utf-8"))
    for group in doc.get("hooks", doc)["PreToolUse"]:
        if any(h["command"].endswith("/hooks/pre-bash.sh") for h in group["hooks"]):
            group["hooks"] += [{"type": "command", "command": "bash ~/devel/airuleset/hooks/%s.sh" % n, "timeout": s} for n, s in cli_config.bash_guards()]
    return json.dumps(doc, indent=2)
