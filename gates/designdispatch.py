"""gates.designdispatch -- how a `Design-by:` stamp reads, and which models count as
the main session that may write one (#1061, owner escalation 2026-09-17; the
owner's standing #871 rule). Used by gates.designbypost and the design-by audit
(scripts/audit_bounce_rule_updates.py). The checks that refused a dispatch by it
are retired (issues 1137 and 1585); the commit-time
block-commit-without-design.sh keeps design-first.

STDLIB ONLY at import; airuleset (MANAGED_MODEL) is imported lazily.
"""
import re

from gates import ticketrefs

# Ticket-number parsing lives in gates/ticketrefs.py (#1165 split);
# `issue_numbers` is re-exported for callers + tests.
issue_numbers = ticketrefs.issue_numbers

# A `Design-by: <role> <model>` line, leading-bullet + bold tolerant (the
# MINOR-3 lesson shared with the design classifiers): a `**Design-by:**` /
# `- **Design-by:**` form has `**` before the label AND after the colon, so
# `\**` is allowed at both spots.
# #1064: tolerate + capture an optional ` (served: <id>)` audit suffix. The
# stamp now records the CONFIGURED (launch) model as `<model>` and the API-SERVED
# model in the suffix; `<model>` is still the FIRST token after the role (a
# `\S+` stops at the space before `(served:`), so the accept/refuse decision
# keys on the configured id unchanged.
_DESIGN_BY_RE = re.compile(
    r"(?im)^[ \t>*#-]*\**[ \t]*Design-?by\**[ \t]*:[ \t]*\**[ \t]*"
    r"(?P<role>main|worker)\b[ \t]*(?P<model>\S+)?"
    r"(?:[ \t]*\(served:[ \t]*(?P<served>[^)]*)\))?")


def _norm_model(m):
    """A model id normalised for the exact-id match: `[..]` context tag stripped,
    lowercased. `claude-fable-5-1[1m]` and `claude-fable-5-1` both -> the tier
    id (the SAME tolerance airuleset.is_allowed_model applies)."""
    m = (m or "").strip().lower()
    return re.sub(r"\[[^\]]*\]$", "", m)


def _fable_id():
    try:
        import model_lineup
        return model_lineup.FORMER_MAIN_MODEL
    except Exception:
        return "claude-fable-5-1"


def _accepted_main_ids():
    """The set of NORMALISED model ids accepted as a MAIN-authored design stamp
    (#1061/#1119): the CURRENT managed main (derived from MANAGED_MODEL — Opus
    5.6 since #1504) AND the prior mains (Opus 5.5, #1504; Fable 5.1). They stay
    accepted because running sessions keep the model they launched with and old
    tickets keep their stamp. The ids come from
    model_lineup (MANAGED_MODEL + PREVIOUS_MAIN_MODEL + FORMER_MAIN_MODEL; Fable
    is BANNED to dispatch, #1248). Degrades to the known ids when airuleset is
    unimportable (the dependency-light gate path)."""
    try:
        import airuleset
        import model_lineup
        return {_norm_model(airuleset.MANAGED_MODEL), _norm_model(_fable_id()),
                _norm_model(model_lineup.PREVIOUS_MAIN_MODEL)}      # #1504: Opus 5.5
    except Exception:
        return {_norm_model("claude-opus-5-6"), _norm_model("claude-opus-5-5"),
                _norm_model("claude-fable-5-1")}
