"""gates.modelfallback -- stop work in a MAIN session that silently fell back
off the managed model (#1203). Entry for hooks/block-model-fallback.sh
(PreToolUse, every tool).

The incident: an Opus 5.5 safeguard stop switched an iemmixer session onto
`claude-opus-4-8`, and it kept working for two days (78 commits, 4 PRs) with
nobody noticing. The owner's ruling: work must NOT continue on a fallback
model. Since #1527 Claude Code asks before it switches (`switchModelsOnFlag:
false`); this gate stays for an older Claude Code and for a switch taken in that
question. When the transcript tail (`model_fallback.tail_state`, a bounded read)
holds Claude Code's own fallback marker, every tool call is blocked with a Slovak
+ English reason naming both models. Any typed `/model` clears it: the owner chose.

A model that merely differs is the owner's or the dispatcher's choice and never
blocks. A SUBAGENT (the payload carries `agent_id`) is judged by its OWN
transcript (`agent_transcript_path`, else
`<session>/subagents/agent-<agent_id>.jsonl`, sidechain entries) blocks it,
with a message telling it to end and return (decision 30.9., 12 live cases).

Exempt (ALLOW):
  * the #1060 implementer window (`AIRULESET_ROLE=implementer`), which pilots
    a gateway model on purpose;
  * `AIRULESET_MODEL_GUARD=off` in the environment (a deliberate headless run
    on another model, e.g. scripts/rules_ab_experiment.py) -- logged.
FAIL-OPEN on everything else that is not a proven fallback: no transcript path,
an unreadable transcript (logged), no main assistant entry in the tail, an
unresolvable managed model. A hook bug must never wedge every session.

STDLIB ONLY; imports `model_fallback` + `model_lineup` (both import-cheap), never
airuleset.
"""
import json
import os
import string
import time

from gates import read_payload, emit_block_stderr, allow

LOG_NAME = "model-fallback-gate.log"
LOG_MAX_BYTES = 64 * 1024          # a /goal loop bouncing off the block logs per call


def _log(kind, extra=""):
    try:
        path = os.path.join(os.path.expanduser("~"), ".claude", LOG_NAME)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if os.path.exists(path) and os.path.getsize(path) > LOG_MAX_BYTES:
            os.replace(path, path + ".1")          # one rotated generation
        with open(path, "a", encoding="utf-8") as fh:
            fh.write("%s\t%s\t%s\n" % (
                time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), kind, extra))
    except OSError:
        return


def message(v):
    """The block reason (Slovak first, then English) for verdict `v`."""
    return (
        "BLOCKED (#1203): model -- táto hlavná session beží na {short} (`{model}`), "
        "nie na spravovanom {mshort} (`{managed}`), lebo ju Claude Code prepol "
        "(safeguard fallback).\n"
        "  Čo teraz: ukonči tento turn bez ďalších tool callov a povedz to "
        "vlastníkovi. Späť: vlastník napíše `/model {managed}`; ak chce ostať na "
        "{short}, napíše `/model {model}`.\n"
        "EN: Claude Code switched this MAIN session to `{model}` (a fallback marker "
        "is in the transcript). Every tool call is blocked until the owner types "
        "`/model {managed}`, or `/model {model}` to stay: end the turn and say so."
    ).format(short=v["short"], model=v["model"], mshort=v["managed_short"],
             managed=v["managed"])


_AGENT_ID_CHARS = frozenset(string.ascii_letters + string.digits)


def subagent_transcript(obj):
    """The subagent's OWN transcript path, or None: the payload's
    `agent_transcript_path`, else derived from the session transcript. The
    agent id must be 1-64 alphanumerics, so the derived path cannot escape."""
    given = obj.get("agent_transcript_path")
    if isinstance(given, str) and given.endswith(".jsonl"):
        return given
    aid, tpath = obj.get("agent_id"), obj.get("transcript_path")
    if not (isinstance(aid, str) and 0 < len(aid) <= 64 and set(aid) <= _AGENT_ID_CHARS):
        return None
    if not (isinstance(tpath, str) and tpath.endswith(".jsonl")):
        return None
    return os.path.join(tpath[:-len(".jsonl")], "subagents", "agent-%s.jsonl" % aid)


def subagent_message(v):
    """The block reason for a subagent on a proven fallback (Slovak, then EN)."""
    return (
        "BLOCKED (#1203): model -- tento subagent beží na {short} (`{model}`) po "
        "tom, čo ho Claude Code sám prepol (fallback). Práca na náhradnom modeli "
        "nesmie pokračovať.\n"
        "  Čo teraz: ukonči tento beh HNEĎ, bez ďalších tool callov, a vráť sa "
        "s tým, čo máš; supervisor ťa spustí znova na `{managed}`.\n"
        "EN: this subagent was switched to `{model}` by a Claude Code fallback. "
        "End the run now without further tool calls and return; the supervisor "
        "re-dispatches it on `{managed}`."
    ).format(short=v["short"], model=v["model"], managed=v["managed"])


def _decide_subagent(obj, env):
    """A subagent payload: block only a PROVEN fallback in its own transcript."""
    path = subagent_transcript(obj)
    if not path or not os.path.isfile(path):
        return None, None, ""
    import model_fallback
    try:
        st = model_fallback.tail_state(path, sidechain=True)
    except OSError as exc:
        return None, "read-error", "%s %r" % (path, exc)
    try:
        import model_lineup
        managed, allowed = model_lineup.main_models_for_transcript(obj.get("transcript_path"))
    except Exception as exc:  # noqa: BLE001 -- an unresolvable lineup fails open
        return None, "lineup-error", repr(exc)
    v = model_fallback.verdict(st, managed, allowed=allowed)
    if v is None or not v["proven"]:
        return None, None, ""
    if (env.get("AIRULESET_MODEL_GUARD") or "").strip().lower() == "off":
        return None, "bypass", "%s %s" % (path, v["model"])
    return subagent_message(v), "block-subagent", "%s %s %s" % (v["kind"], v["model"], path)


def decide(payload_text, env=None):
    """`(block_message | None, log_kind | None, log_extra)` for one payload."""
    env = os.environ if env is None else env
    try:
        obj = json.loads(payload_text or "")
    except ValueError:
        return None, None, ""
    if not isinstance(obj, dict):
        return None, None, ""
    if env.get("AIRULESET_ROLE") == "implementer":
        return None, None, ""                      # the #1060 implementer window
    if obj.get("agent_id"):
        return _decide_subagent(obj, env)          # only a proven fallback blocks
    tpath = obj.get("transcript_path")
    if not tpath or not isinstance(tpath, str):
        return None, None, ""
    import model_fallback
    try:
        st = model_fallback.tail_state(tpath)
    except OSError as exc:
        return None, "read-error", "%s %r" % (tpath, exc)
    try:
        import model_lineup
        # #1246: a project with a declared main model (pz-server) runs it or
        # MANAGED_MODEL; the verdict names the project's model
        managed, allowed = model_lineup.main_models_for_transcript(tpath)
    except Exception as exc:  # noqa: BLE001 -- an unresolvable lineup fails open
        return None, "lineup-error", repr(exc)
    v = model_fallback.verdict(st, managed, allowed=allowed)
    if v is None or not v["proven"]:
        return None, None, ""                      # somebody chose this model (#1527)
    if (env.get("AIRULESET_MODEL_GUARD") or "").strip().lower() == "off":
        return None, "bypass", "%s %s" % (tpath, v["model"])
    return message(v), "block", "%s %s %s" % (v["kind"], v["model"], tpath)


def main():
    msg, kind, extra = decide(read_payload())
    if kind:
        _log(kind, extra)
    if msg:
        emit_block_stderr(msg)
    allow()


if __name__ == "__main__":
    main()
