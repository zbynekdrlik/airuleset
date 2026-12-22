"""model_fallback -- read which model a Claude Code session is REALLY running on,
and whether it silently fell back off the managed model (#1203).

The incident (iemmixer on dev1, 28.9.2026): an Opus 5.5 safeguard stop made
Claude Code append an assistant entry whose content is
`{"type":"fallback","from":{"model":"claude-opus-5-5"},"to":{"model":"claude-opus-4-8"}}`
and then continue the session on `claude-opus-4-8` for two days. The footer
showed only the model FAMILY (`opus`), and nothing compared the session's
current model with `MANAGED_MODEL`, so the switch was invisible.

Since 30.9. `CLAUDE_CODE_DISABLE_REFUSAL_FALLBACK=1` (cli_config) turns that switch
off, and none was seen since; this reader is the net below it. Only a switch Claude
Code made itself counts (#1527): any other model was somebody's choice. It serves the
statusline model token (`statusbar.model_segment`) and the PreToolUse gate
`gates.modelfallback`.

Shape of the evidence (verified on live transcripts, 2026-09-30):
  * the marker is a CONTENT BLOCK of an ASSISTANT entry, and that entry's
    `message.model` already names the fallback model;
  * every later assistant entry carries `message.model` = the fallback model;
  * a typed `/model <id>` is written as a `user` entry whose content is the
    `<command-name>/model</command-name> ... <command-args><id></command-args>`
    composite;
  * Claude Code's own synthetic assistant entries carry `"model":"<synthetic>"`
    (an API error, an interrupt) and are not a model signal.

The transcript read is BOUNDED (the last `TAIL_BYTES`): a session transcript can
be hundreds of MB, and the gate runs on every tool call. STDLIB ONLY, and no
import of airuleset (the gate must stay cheap): the managed model comes from
`model_lineup`.
"""
import json
import os
import re

TAIL_BYTES = 256 * 1024
FAMILIES = ("opus", "sonnet", "haiku", "fable")
SYNTHETIC_MODEL = "<synthetic>"

_SUFFIX_RE = re.compile(r"\[[^\]]*\]$")
# The ONE provider-prefix / served-date pair: airuleset.py's audit predicates
# import these (#1203 review: two copies had already drifted).
PROVIDER_PREFIX_RE = re.compile(r"^(?:(?:us|eu|apac|global)\.)?anthropic\.")
SERVED_DATE_SUFFIX_RE = re.compile(r"-\d{8}$")
# claude-opus-5-5, claude-fable-5-1, claude-sonnet-5, claude-haiku-4-5 (after the
# `claude-` prefix is stripped): family, major, optional 1-2 digit minor.
_NEW_RE = re.compile(r"^(%s)-(\d{1,2})(?:-(\d{1,2}))?(?:-v\d+(?::\d+)?)?$" % "|".join(FAMILIES))
# claude-3-5-sonnet (the pre-2025 naming): major, optional minor, family.
_OLD_RE = re.compile(r"^(\d{1,2})(?:-(\d{1,2}))?-(%s)$" % "|".join(FAMILIES))
# a display name: "Opus 4.8", "Fable 5.1", "Sonnet 5".
_DISPLAY_RE = re.compile(r"^(%s)\s*(\d{1,2})(?:\.(\d{1,2}))?" % "|".join(FAMILIES))
_MODEL_CMD_RE = re.compile(
    r"<command-name>\s*/model\s*</command-name>.*?<command-args>(.*?)</command-args>",
    re.S)


def norm_model_id(model):
    """Lower-case id without the `[1m]` context tag, a provider prefix
    (`us.anthropic.`) or a served `-YYYYMMDD` date. Any non-string -> ""."""
    if not isinstance(model, str):
        return ""
    m = model.strip().lower()
    m = _SUFFIX_RE.sub("", m)
    m = PROVIDER_PREFIX_RE.sub("", m)
    return SERVED_DATE_SUFFIX_RE.sub("", m)


def short_name(model):
    """The versioned short name the footer shows: `claude-opus-5-5[1m]` ->
    `opus5.5`, `claude-opus-4-8` -> `opus4.8`, `claude-fable-5-1` -> `fable5.1`,
    `claude-sonnet-5` -> `sonnet5`, `claude-3-5-sonnet-20241022` ->
    `sonnet3.5`, a display name `Opus 4.8` -> `opus4.8`, a bare family word
    (`Fable`, `opus`) -> the family. "" for anything else (a foreign model, a
    non-string)."""
    m = norm_model_id(model)
    if not m:
        return ""
    core = m[len("claude-"):] if m.startswith("claude-") else m
    for rx, order in ((_NEW_RE, (0, 1, 2)), (_OLD_RE, (2, 0, 1)), (_DISPLAY_RE, (0, 1, 2))):
        hit = rx.match(core)
        if hit:
            fam, major, minor = (hit.group(i + 1) for i in order)
            return fam + major + ("." + minor if minor else "")
    return core if core in FAMILIES else ""


def same_model(a, b):
    """True iff two ids name the same model: equal short names when both are
    recognised, else equal normalised ids."""
    sa, sb = short_name(a), short_name(b)
    if sa and sb:
        return sa == sb
    na, nb = norm_model_id(a), norm_model_id(b)
    return bool(na) and na == nb


FALLBACK_SUFFIX = ".airuleset-model-fallback"      # beside the transcript


def _recorded_marker(path, last, marker, chosen):
    """The fallback in force for `last`, also when its marker is no longer in the tail
    (one long row can push it out): it is kept in a file beside the transcript until a
    reply on another model or a `/model` ends it. Without that file the tail alone counts."""
    side = os.fspath(path) + FALLBACK_SUFFIX
    try:
        if marker is None and not chosen and os.path.exists(side):
            with open(side, encoding="utf-8") as fh:
                marker = json.load(fh)
        if marker is not None and same_model(last["model"], marker.get("to")):
            if not os.path.exists(side):
                with open(side, "w", encoding="utf-8") as fh:
                    json.dump(marker, fh)
            return marker
        if os.path.exists(side):
            os.unlink(side)
        return None
    except (OSError, ValueError, AttributeError):   # airuleset:script-ok no file: the tail alone counts
        return marker if isinstance(marker, dict) else None


def _read_tail(path, max_bytes):
    """The last `max_bytes` of `path`, decoded, minus a partial first line.
    Raises OSError (the caller decides whether that fails open)."""
    size = os.path.getsize(path)
    with open(path, "rb") as fh:
        if size > max_bytes:
            fh.seek(size - max_bytes)
            fh.readline()
        return fh.read().decode("utf-8", "replace")


def _fallback_block(content):
    for block in content if isinstance(content, list) else ():
        if isinstance(block, dict) and block.get("type") == "fallback":
            frm = (block.get("from") or {}).get("model") if isinstance(block.get("from"), dict) else None
            to = (block.get("to") or {}).get("model") if isinstance(block.get("to"), dict) else None
            return {"from": frm if isinstance(frm, str) else "",
                    "to": to if isinstance(to, str) else ""}
    return None


_MODEL_SET_RE = re.compile(r"<local-command-stdout>\s*Set model to `([^`]{1,80})`")


def _model_cmd_args(content):
    """The model a local command `/model` picked, or None: the name Claude Code confirms
    (`Set model to `<Name>``, also from the menu, #1454), or typed args that name a model.
    A typo or `/model status` picks nothing."""
    if isinstance(content, list):
        content = " ".join(b.get("text", "") for b in content
                           if isinstance(b, dict) and isinstance(b.get("text"), str))
    if not isinstance(content, str):
        return None
    hit = _MODEL_SET_RE.search(content)
    if hit:
        return hit.group(1).strip()
    if "/model" not in content:
        return None
    hit = _MODEL_CMD_RE.search(content)
    return hit.group(1).strip() if hit and short_name(hit.group(1)) else None


def tail_state(path, max_bytes=TAIL_BYTES, sidechain=False):
    """What the transcript tail says about the MAIN session's model, or None
    when the tail holds no main assistant entry. Raises OSError on a read
    failure (so the gate can log it and fail open).

    Returns a dict:
      model      -- `message.model` of the LAST main assistant entry;
      fallback   -- `{"from","to"}` when that last entry IS a fallback marker;
      marker     -- the LAST fallback marker in the tail that is still in
                    force (no later reply on another model), else None;
      timestamp / uuid -- of the last main assistant entry;
      model_cmd  -- the args of a `/model` command typed AFTER that entry
                    (the model was switched but has not answered yet), else None.
    Sidechain entries (an old-style subagent inside the main transcript) and
    `<synthetic>` entries are skipped. `sidechain=True` reads them instead: it
    is for a subagent's OWN transcript, where every entry is a sidechain entry
    (#1203 subagent slice)."""
    text = _read_tail(path, max_bytes)
    last = None
    marker = None
    model_cmd = None
    chosen = None
    for line in text.splitlines():
        if '"assistant"' not in line and "/model" not in line and "Set model to" not in line:
            continue
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if not isinstance(e, dict) or bool(e.get("isSidechain")) != sidechain:
            continue
        msg = e.get("message") if isinstance(e.get("message"), dict) else {}
        if e.get("type") == "user":
            args = _model_cmd_args(msg.get("content"))
            if args:                       # empty args = the menu; its stdout follows
                model_cmd = args
            continue
        if e.get("type") != "assistant":
            continue
        model = msg.get("model")
        if not isinstance(model, str) or not model or model == SYNTHETIC_MODEL:
            continue
        if model_cmd is not None:
            chosen, marker = model_cmd, None   # the owner chose; older markers are moot
        fb = _fallback_block(msg.get("content"))
        if fb is not None:
            marker = dict(fb, uuid=e.get("uuid"), timestamp=e.get("timestamp"))
        elif marker is not None and not same_model(model, marker["to"]):
            marker = None          # a later reply left the fallback model: undone
        last = {"model": model, "fallback": fb, "uuid": e.get("uuid"),
                "timestamp": e.get("timestamp")}
        model_cmd = None
    if last is None:
        return None
    if model_cmd is not None:                  # not answered yet, and already a decision
        chosen, marker = model_cmd, None
    last["marker"] = _recorded_marker(path, last, marker, chosen)
    last["model_cmd"] = model_cmd
    return last


def transcript_model(path, max_bytes=TAIL_BYTES):
    """(the model the transcript says the MAIN session runs on or None, whether Claude
    Code switched to it): a `/model` after the last reply wins, then the fallback
    marker's target, then the last reply's model."""
    if not path or not isinstance(path, str):
        return None, False
    try:
        st = tail_state(path, max_bytes)
    except OSError:
        return None, False
    if not st:
        return None, False
    return (st["model_cmd"] or (st["fallback"] or {}).get("to") or st["model"],
            bool(st["marker"]) and not st["model_cmd"])


def verdict(state, managed):
    """None, or the fallback Claude Code made and nobody undid: `{kind, model, short,
    managed, managed_short}`; `kind` is `marker` (the last entry IS the marker) or
    `model` (work went on after it). A `/model` after the last reply ends it, and a
    fallback onto the managed model itself stops no work (the footer still shows it)."""
    if not isinstance(state, dict) or not state.get("marker") or state.get("model_cmd"):
        return None
    model = state.get("model") or ""
    if not (short_name(managed) or norm_model_id(managed)) or same_model(model, managed):
        return None
    return {"kind": "marker" if state.get("fallback") else "model",
            "model": model, "short": short_name(model) or model,
            "managed": managed, "managed_short": short_name(managed) or managed}
