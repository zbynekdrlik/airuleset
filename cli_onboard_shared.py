"""cli_onboard_shared.py — a house project's own copy of a part that a shared stack has (#1579).

The stacks exist so that a fault is mended once (`rules/house-stack.md`, "Shared parts"). A copy
shows by the dependency, or the browser call, that only such a part needs. A new part of a stack
that others still write for themselves gets its line in ``PARTS``. Reads through the injected
runner of the tray check, so ``--host`` checks the remote tree.
"""
import os

import cli_onboard_tray as _tray

# dependency (or the call in own browser code): (what it does, the stack that has it)
PARTS = {
    "instant-acme": ("HTTPS under the public name", "wstack"),
    "tray-icon": ("the tray icon", "wstack"),
    "registerProcessor": ("listening in the browser", "wstack"),
}


def own_copies(path, name, host=None, run=None):
    """`own-copy` rows of the project ``name``; raises TrayCheckUnverified when it cannot be read."""
    root = os.path.normpath(str(path))
    found = set()
    for _manifest, doc in _tray._read_manifests(root, host=host, run=run):
        found |= _tray._deps(doc)[0]
    worklet = _tray._pruned_find(root, ["-type", "f", "(", "-name", "*.js", "-o", "-name", "*.rs", ")",
                                        "-exec", "grep", "-l", "registerProcessor(", "{}", "+"])
    if any(f.endswith((".js", ".rs")) for f in _tray._find_stdout(worklet, root, host=host, run=run).split()):
        found.add("registerProcessor")
    return [{"kind": "own-copy", "detail": "%s: %s comes from `%s` (rules/house-stack.md, Shared parts); a ticket for the move, then the copy goes" % (part, what, owner)}
            for part, (what, owner) in PARTS.items() if part in found and name != owner]
