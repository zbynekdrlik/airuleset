"""#1063 — every keystroke that revives a session names a RECOVERY kind.

A recovery delivery that relies on the machine default (`goal-sweep`) is switched off with the
machine reminders on every account, and nobody notices: that is how one stayed dead for three
days in September 2026. The list is kept by hand: the source cannot say "this function is a
recovery delivery", so a new one is added here when it is written.
"""

import ast
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

import watchdog as wd  # noqa: E402

# The PINNED recovery-delivery call-site list (design item 3): file -> the
# functions whose keystroke/send delivery is a session revival, never a prompt.
RECOVERY_DELIVERY_SITES = {
    # #1084 L2: `watchdog/compact.py::_compact_submit_verified` was the machine
    # /compact recovery-delivery site — DELETED with the callback-compact removal,
    # so compact.py no longer has a recovery-delivery call site to pin here.
    "watchdog/__init__.py": ["_send_stuckcheck_verified"],
    "watchdog/parked_wake.py": ["deliver_wake"],
    "watchdog/limit_dialog.py": ["deliver_dismiss"],   # #1086 Job 6 dialog branch
}


def _module_str_constants(tree):
    """Top-level `NAME = "literal"` string constants (e.g. WAKE_PARKED_NUDGE),
    for resolving a `nudge=NAME` reference to its value."""
    out = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant) \
                and isinstance(node.value.value, str):
            for t in node.targets:
                if isinstance(t, ast.Name):
                    out[t.id] = node.value.value
    return out


def _find_func(tree, name):
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) \
                and node.name == name:
            return node
    return None


def _func_param_nudge_default(fn):
    """The string default of a `nudge` parameter, if any (a signature default
    is real nudge evidence — the kind actually delivered when the caller omits
    it)."""
    args = fn.args
    # positional-or-keyword defaults align to the tail of args.args
    for arg, default in zip(reversed(args.args),
                            reversed(args.defaults or [])):
        if arg.arg == "nudge" and isinstance(default, ast.Constant) \
                and isinstance(default.value, str):
            return default.value
    for arg, default in zip(args.kwonlyargs, args.kw_defaults or []):
        if arg.arg == "nudge" and isinstance(default, ast.Constant) \
                and isinstance(default.value, str):
            return default.value
    return None


def _recovery_kinds_threaded(fn, mod_consts):
    """The set of nudge kinds `fn` delivers with, resolvable statically, plus
    the set of `nudge=` references it could NOT resolve (a bare local var)."""
    kinds, unresolved = set(), set()
    param_default = _func_param_nudge_default(fn)
    if param_default is not None:
        kinds.add(param_default)
    for node in ast.walk(fn):
        if not isinstance(node, ast.Call):
            continue
        for kw in node.keywords:
            if kw.arg != "nudge":
                continue
            v = kw.value
            if isinstance(v, ast.Constant) and isinstance(v.value, str):
                kinds.add(v.value)
            elif isinstance(v, ast.Name):
                if v.id == "nudge" and param_default is not None:
                    kinds.add(param_default)      # the function's own param
                elif v.id in mod_consts:
                    kinds.add(mod_consts[v.id])    # module const (WAKE_PARKED_NUDGE)
                else:
                    unresolved.add(v.id)
    return kinds, unresolved


class TestRecoveryPathNudgeGuard(unittest.TestCase):
    def test_every_pinned_recovery_delivery_threads_a_recovery_kind(self):
        for rel, funcs in RECOVERY_DELIVERY_SITES.items():
            tree = ast.parse((REPO / rel).read_text(encoding="utf-8"))
            mod_consts = _module_str_constants(tree)
            for name in funcs:
                fn = _find_func(tree, name)
                self.assertIsNotNone(fn, "%s: pinned recovery function %s not "
                                     "found" % (rel, name))
                kinds, unresolved = _recovery_kinds_threaded(fn, mod_consts)
                self.assertFalse(
                    unresolved,
                    "%s.%s threads an unresolvable nudge=%r — pin it to a "
                    "literal or a module constant" % (rel, name, unresolved))
                self.assertTrue(
                    kinds,
                    "%s.%s delivers with NO explicit recovery nudge= (it relies "
                    "on a machine default — the #1063 bug). Thread an explicit "
                    "RECOVERY_NUDGE_KINDS kind." % (rel, name))
                self.assertTrue(
                    kinds <= set(wd.RECOVERY_NUDGE_KINDS),
                    "%s.%s threads non-recovery nudge kind(s) %r — a recovery "
                    "delivery must never be staged off (#1063)"
                    % (rel, name, kinds - set(wd.RECOVERY_NUDGE_KINDS)))


if __name__ == "__main__":
    unittest.main()
