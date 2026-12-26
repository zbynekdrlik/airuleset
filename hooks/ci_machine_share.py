"""#1576: one CI run takes at most half of the machines that all projects of the account share.

GitHub gives the account about 40 machines at a time and hands them out in the order of arrival,
so a matrix without `max-parallel` stops every other project (26.12.2026: 333 mutation shards, three
hours). `pre-push-lint.sh` calls this with the root of the repository that is pushed.

Counted are the matrix jobs of one workflow file on GitHub's own machines, all together, because
they can run at the same time. Looked at is the commit, and only a file the branch itself changed: a
stream cannot mend the main branch. Exit 3 = refused; every other end lets the push through.
"""
import itertools
import subprocess
import sys

SHARE = 20
PER_MATRIX = 10
REFUSED = 3
HOSTED = ("ubuntu", "windows", "macos", "${{")
FOLDER = ".github/workflows"
BASES = [r + "/" + b for r in ("upstream", "origin") for b in ("HEAD", "main", "master", "develop", "dev", "staging")]


def _on_github(job):
    runs_on = job.get("runs-on")
    if isinstance(runs_on, dict):
        runs_on = runs_on.get("labels")
    labels = [str(x).lower() for x in (runs_on if isinstance(runs_on, list) else [runs_on])]
    return "uses" in job or (not any("self-hosted" in x for x in labels) and any(x.startswith(HOSTED) for x in labels))


def _size(matrix):
    """How many jobs `matrix` makes by GitHub's rules, or None when only the run knows."""
    if not isinstance(matrix, dict):
        return None
    axes = {k: v for k, v in matrix.items() if k not in ("include", "exclude")}
    include, exclude = matrix.get("include", []), matrix.get("exclude", [])
    if not all(isinstance(v, list) for v in (*axes.values(), include)):
        return None
    include, exclude = ([e for e in entries if isinstance(e, dict)] for entries in (include, exclude if isinstance(exclude, list) else []))
    jobs = [dict(zip(axes, values)) for values in itertools.islice(itertools.product(*axes.values()), 1000)] if axes else []
    for gone in exclude:
        jobs = [j for j in jobs if not all(j.get(k) == v for k, v in gone.items())]
    # an entry that fits a job extends it, any other one is a job of its own
    return len(jobs) + sum(not any(all(j[k] == v for k, v in more.items() if k in j) for j in jobs) for more in include)


def _at_once(job):
    """(machines one job of the workflow can hold at once, or None without a limit; its matrix size)."""
    strategy = job.get("strategy")
    if not isinstance(strategy, dict) or not strategy.get("matrix") or not _on_github(job):
        return 0, 0
    size, cap = _size(strategy["matrix"]), strategy.get("max-parallel")
    if type(cap) is not int or cap < 1:
        return size, size
    return (cap if size is None else min(size, cap)), size


def verdict(text):
    """Why a workflow with this text is refused, or None."""
    import yaml
    try:
        parsed = yaml.safe_load(text)
    except (yaml.YAMLError, ValueError):
        return None                      # GitHub says what is wrong with it
    jobs = parsed.get("jobs") if isinstance(parsed, dict) else None
    held = {name: _at_once(job) for name, job in jobs.items() if isinstance(job, dict)} if isinstance(jobs, dict) else {}
    held = {name: at_once for name, at_once in held.items() if at_once != (0, 0)}
    if all(n is not None for n, _size in held.values()) and sum(n for n, _size in held.values()) <= SHARE:
        return None
    large = [name for name, (n, _size) in held.items() if n is None or n > PER_MATRIX]
    room = SHARE - sum(n for name, (n, _size) in held.items() if name not in large)
    if not large or room < len(large):     # the others leave no room: a number for all of them
        large, room = list(held), SHARE
    said = ", ".join("%s (%s)" % (name, "%d at once" % n if n is not None else "as many as the run computes")
                     for name, (n, _size) in held.items())
    return ("one run can take more than %d of the about 40 GitHub machines that all projects of the account share: "
            "%s. Write `max-parallel: %d` into the `strategy` of %s." % (
                SHARE, said, max(1, min(PER_MATRIX, room // len(large))), ", ".join(large)))


def _git(root, *args):
    r = subprocess.run(["git", "-C", root, *args], capture_output=True, timeout=30)
    return r.stdout.decode("utf-8", "replace") if r.returncode == 0 else None


def _workflows(said):
    return {n for n in (said or "").split("\0") if n.endswith((".yml", ".yaml"))}


def _changed(root):
    """The workflow files of HEAD that differ from where the branch left EVERY integration branch."""
    files = _workflows(_git(root, "ls-tree", "-z", "--name-only", "HEAD", FOLDER + "/"))
    for base in BASES if files else ():
        said = _git(root, "diff", "-z", "--name-only", base + "...HEAD", "--", FOLDER)
        if said is not None:
            files &= _workflows(said)
    return sorted(files)


def main(root):
    files = _changed(root)
    if not files:
        return 0
    try:
        import yaml  # noqa: F401
    except ImportError:
        print("Pre-push lint: PyYAML is missing, the machine share of the workflows is not checked (#1576).")
        return 0
    refused = [(name, why) for name in files for why in [verdict(_git(root, "show", "HEAD:" + name) or "")] if why]
    for name, why in refused:
        print("BLOCKED: %s: %s" % (name, why))
    return REFUSED if refused else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
