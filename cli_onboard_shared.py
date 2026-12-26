"""cli_onboard_shared.py — a house project's own copy of a part that a shared stack has (#1579).

The stacks exist so that a fault is mended once (`rules/house-stack.md`, "Shared parts"). A copy
shows by the dependency, or the browser call, that only such a part needs. A new part of a stack
that others still write for themselves gets its line in ``PARTS``. Reads through the injected
runner of the tray check, so ``--host`` checks the remote tree.
"""
import os

import cli_onboard_tray as _tray
from cli_stack_scope import SCAN_DEPTH, SKIP_DIRS

# dependency (or the call in own browser code): (what it does, the stack that has it)
PARTS = {
    "instant-acme": ("HTTPS under the public name", "wstack"),
    "rustls-acme": ("HTTPS under the public name", "wstack"),
    "tray-icon": ("the tray icon", "wstack"),
    "ksni": ("the tray icon", "wstack"),
    "registerProcessor": ("listening in the browser", "wstack"),
}
# A sound processor that has an output plays; one with inputs alone is a microphone.
PLAYER = ["-type", "f", "(", "-name", "*.js", "-o", "-name", "*.ts", "-o", "-name", "*.html", ")",
          "-exec", "grep", "-qF", "registerProcessor(", "{}", ";", "-exec", "grep", "-lE", r"process\([^)]*,", "{}", "+"]


def own_copies(path, name, host=None, run=None):
    """`own-copy` rows of the project ``name``; raises TrayCheckUnverified when it cannot be read."""
    root = os.path.normpath(str(path))
    found = set()
    for _manifest, doc in _tray._read_manifests(root, host=host, run=run):
        found |= _tray._deps(doc)[0]
    player = ["find", "-H", root, "-mindepth", "1", "-maxdepth", str(SCAN_DEPTH), "(", "-type", "d", "(",
              *_tray._or_names((*SKIP_DIRS, "target*", ".*")), ")", ")", "-prune", "-o", *PLAYER]
    if any(f.startswith("/") for f in _tray._find_stdout(player, root, host=host, run=run).splitlines()):
        found.add("registerProcessor")
    return [{"kind": "own-copy", "detail": "%s: %s comes from `%s` (rules/house-stack.md, Shared parts); a ticket for the move, or a line there why this is something else" % (part, what, owner)}
            for part, (what, owner) in PARTS.items() if part in found and name != owner]
