"""The repositories of this account, and the pace of a sweep over them.

`_sweep_due` lets a job run once per interval, `_repo_sweep_batch` takes a few repositories per
sweep: each costs a network round trip, and a poll that is killed half way must lose little.
"""
import os


def discover_managed_repos(home=None, max_depth=4, run=None):
    """Every `.git` directory under `home` (default `$HOME`), `max_depth`
    levels deep, EXCLUDING dependency/build noise -- the real corpus for any
    job that must sweep "every repo on this box", per #138's own correction
    (the intuitive `~/devel` guess silently missed a real repo). Returns a
    sorted list of repo ROOT paths (parent of `.git`), deduped. Best-effort:
    an unreadable subtree is skipped, never raised."""
    home = home or os.environ.get("HOME") or os.path.expanduser("~")
    skip_names = {"node_modules", ".cache", ".local", "venv", ".venv",
                  "__pycache__", ".npm", ".cargo", "target", "dist", "build"}
    roots = set()
    base_depth = str(home).rstrip("/").count("/")
    for dirpath, dirnames, _filenames in os.walk(home, topdown=True):
        depth = dirpath.rstrip("/").count("/") - base_depth
        if depth >= max_depth:
            dirnames[:] = []
            continue
        dirnames[:] = [d for d in dirnames if d not in skip_names]
        if ".git" in dirnames:
            roots.add(dirpath)
            dirnames.remove(".git")   # never descend into .git itself
    return sorted(roots)


def _sweep_due(state, key, now, interval):
    """True once per `interval`, tracked in `state[key]`. The cadence gate of the
    per-repo jobs."""
    last = state.get(key)
    elapsed = None
    if last is not None:
        try:
            elapsed = now - float(last)
        except (TypeError, ValueError):
            elapsed = None    # unusable stamp -- treat as "due", never crash
    if elapsed is not None and elapsed < interval:
        return False
    return True


REPO_SWEEP_BATCH_MAX = 3          # env AIRULESET_REPO_SWEEP_BATCH


def _repo_sweep_batch(repos, state, cursor_key, max_repos=None):
    """Round-robin slice of `repos` (already deduped) bounded to `max_repos`
    per sweep. `repos` MUST be the same stable order every call (the caller
    passes a sorted list) or the cursor drifts. Returns the batch AND does
    NOT mutate `repos` itself -- only `state[cursor_key]` advances.

    #172 (reopened) finding 2: `max_repos <= 0` (the obvious spelling for
    "disable batching" -- `AIRULESET_REPO_SWEEP_BATCH=0`, or any negative
    value) must NEVER silently sweep the FULL repo list -- that re-arms the
    exact pathological cost this cap exists to prevent, via the knob an
    operator is most likely to reach for. Clamp to the documented default
    instead of trusting the value verbatim.

    #172 (reopened) smaller item: the short-list fast path (batch size >=
    repo count, whether from a small `max_repos` or a transient short
    `repos` list) must NOT reset the cursor to 0. `discover_managed_repos`
    is explicitly best-effort -- a mount hiccup or a permissions blip that
    makes ONE sweep see only 2 repos instead of 40 must not rewind the
    whole rotation once the real count comes back, or the tail of the list
    is starved another full rotation for nothing."""
    if max_repos is None:
        try:
            max_repos = int(os.environ.get("AIRULESET_REPO_SWEEP_BATCH",
                                           REPO_SWEEP_BATCH_MAX))
        except ValueError:
            max_repos = REPO_SWEEP_BATCH_MAX
    if max_repos <= 0:
        max_repos = REPO_SWEEP_BATCH_MAX
    n = len(repos)
    if n == 0 or max_repos >= n:
        # Leave state[cursor_key] untouched -- see the finding-2/short-list
        # docstring note above. Nothing to rotate through when the whole
        # list fits in one batch anyway.
        return list(repos)
    try:
        start = int(state.get(cursor_key, 0) or 0) % n
    except (TypeError, ValueError):
        start = 0
    end = start + max_repos
    if end <= n:
        batch = repos[start:end]
    else:
        batch = repos[start:n] + repos[0:end - n]
    state[cursor_key] = end % n
    return batch
