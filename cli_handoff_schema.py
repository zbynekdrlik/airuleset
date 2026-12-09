"""#1445: the hand-off gate's field labels, read from the target repo.

odoo-erp publishes a generated, CI-checked copy of its gate constants at
``scripts/handoff_gate/handoff-schema.json`` (odoo-erp PR 11105). The composer
reads it from ``develop`` (streams hand off against develop; the file reaches
main only at a release) over the same ``gh api`` contents channel as the
template probe, so a renamed or added gate field reaches the composer with no
airuleset change. A missing (404), unreadable or malformed file falls back to
the labels below, the ONE in-repo copy.
"""
from __future__ import annotations

import base64
import json
import os
import sys
from typing import Callable, NamedTuple, Optional

SCHEMA_PATH = "scripts/handoff_gate/handoff-schema.json"
FALLBACK_REQUIRED = (("branch", "Branch"), ("head", "HEAD"), ("stack", "Stack"),
                     ("verified_at_utc", "Verified-at-UTC"), ("harness", "Harness"))
FALLBACK_OPTIONAL = {"no_code": "No-code", "harness_e2e_exempt": "Harness-e2e-exempt",
                     "shared_benefit": "Shared-benefit", "evidence_head": "Evidence-HEAD",
                     "gate_dry_run": "Gate-dry-run"}


class Schema(NamedTuple):
    required: tuple          # ((key, label), ...) in the gate's order
    optional: dict           # key -> label
    source: str              # "schema" | "fallback"
    why: str = ""            # why the fallback was used (printed by load_live)

    def label(self, key: str) -> str:
        """A field's label by key: the schema's (required or optional), else the built-in one."""
        return (dict(self.required).get(key) or self.optional.get(key)
                or dict(FALLBACK_REQUIRED).get(key) or FALLBACK_OPTIONAL[key])

    def required_labels(self) -> tuple:
        return tuple(lbl for _, lbl in self.required)


def fallback(why: str = "") -> Schema:
    return Schema(FALLBACK_REQUIRED, dict(FALLBACK_OPTIONAL), "fallback", why)


def _pairs(rows) -> Optional[tuple]:
    if not isinstance(rows, list):
        return None
    out = []
    for r in rows:
        if not (isinstance(r, dict) and isinstance(r.get("key"), str) and r["key"]
                and isinstance(r.get("label"), str)
                and len(r["label"].strip().splitlines()) == 1):   # the gate splits by splitlines()
            return None
        out.append((r["key"], r["label"].strip()))
    return tuple(out)


def parse(text: str) -> Optional[Schema]:
    """A Schema from the file's JSON text, or None when the shape is not the gate's."""
    try:
        d = json.loads(text)
    except (ValueError, TypeError, RecursionError):
        return None
    if not isinstance(d, dict):
        return None
    req = _pairs(d.get("required_fields"))
    opt = _pairs(d.get("optional_fields", []))
    if not req or opt is None:
        return None
    return Schema(req, dict(opt), "schema")


def load(repo: str, run: Callable) -> Schema:
    """The target repo's schema, else the fallback. ``run(argv)`` returns a
    CompletedProcess (``cli_handoff_template._run``; tests pass a fake)."""
    path = "repos/%s/contents/%s?ref=develop" % (repo, SCHEMA_PATH)
    r = run(["gh", "api", path, "-q", ".content"])
    if getattr(r, "returncode", 1) != 0:
        return fallback("gh api rc=%s: %s" % (getattr(r, "returncode", "?"),
                                              (getattr(r, "stderr", "") or "").strip()[:120]))
    try:
        text = base64.b64decode(r.stdout or "").decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        return fallback("undecodable content")
    return parse(text) or fallback("not the gate's schema shape")


def load_live(repo: str, run: Callable) -> Schema:
    """``load`` for the CLI path. Under pytest the real runner is never used
    (#1136 class: a composer test must not reach GitHub); tests call ``load``
    with a fake runner or pass a Schema."""
    if os.environ.get("PYTEST_CURRENT_TEST"):   # the push gate's unittest pass sets it too
        return fallback("under test")
    schema = load(repo, run)
    if schema.why:
        print("handoff: %s gate schema unavailable (%s); using the built-in field labels"
              % (repo, schema.why), file=sys.stderr)
    return schema


def required_lines(schema: Schema, values: dict, always=()) -> tuple:
    """``(lines, emitted_keys, error)``: one ``<label>: <value>`` line per
    required field in the schema's order, then every ``always`` key the schema
    does not require (the composer never drops a field it always sent, e.g. a
    ``branch`` the gate moved to optional). A required key with no value in
    ``values`` (None counts as none) is a BLOCK naming the label, before the
    gate would bounce the hand-off."""
    unknown = [lbl for key, lbl in schema.required if values.get(key) is None]
    if unknown:
        return None, (), ("handoff BLOCK: the repo's hand-off gate requires %s, which "
                          "the composer cannot fill. Author the full gate-compliant body "
                          "and post it with `airuleset.py handoff --body-file <body.md>`."
                          % ", ".join("`%s:`" % u for u in unknown))
    keys = [k for k, _ in schema.required] + [k for k in always if k not in dict(schema.required)]
    return ["%s: %s" % (schema.label(k), values[k]) for k in keys], set(keys), None
