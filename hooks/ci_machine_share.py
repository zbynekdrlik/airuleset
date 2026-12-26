"""#1576: one CI run takes at most half of the machines that all projects of the account share.

GitHub gives the account about 40 machines at a time and hands them out in the order of arrival,
so a matrix without `max-parallel` stops every other project (26.12.2026: 333 mutation shards, three
hours). `pre-push-lint.sh` calls this with the root of the repository that is pushed.

Counted are the matrix jobs of one workflow file on GitHub's own machines, all together, because
they can run at the same time. A file the branch did not change is not looked at: a stream cannot
mend the main branch. Exit 3 = refused; every other end lets the push through.
"""
import subprocess
import sys
from pathlib import Path

SHARE = 20
PER_MATRIX = 10
REFUSED = 3
HOSTED = ("ubuntu", "windows", "macos", "${{")


def _labels(runs_on):
    if isinstance(runs_on, dict):
        runs_on = runs_on.get("labels")
    return [str(x) for x in (runs_on if isinstance(runs_on, list) else [runs_on])]


def _on_github(job):
    labels = _labels(job.get("runs-on"))
    return "uses" in job or ("self-hosted" not in labels and any(x.startswith(HOSTED) for x in labels))


def _size(matrix):
    """How many jobs `matrix` makes, or None when only the run knows."""
    if not isinstance(matrix, dict):
        return None
    size, include = 1, matrix.get("include", [])
    for name, values in matrix.items():
        if name not in ("include", "exclude"):
            if not isinstance(values, list):
                return None
            size *= len(values)
    return max(size, len(include)) if isinstance(include, list) else None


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
    except yaml.YAMLError:
        return None                      # GitHub says what is wrong with it
    jobs = parsed.get("jobs") if isinstance(parsed, dict) else None
    held = {name: _at_once(job) for name, job in jobs.items() if isinstance(job, dict)} if isinstance(jobs, dict) else {}
    held = {name: at_once for name, at_once in held.items() if at_once != (0, 0)}
    if all(n is not None for n, _size in held.values()) and sum(n for n, _size in held.values()) <= SHARE:
        return None
    said = ", ".join("%s (%s)" % (name, "%d at once" % n if n is not None else "as many as the run computes")
                     for name, (n, _size) in held.items())
    return ("one run can take more than %d of the about 40 GitHub machines that all projects of the account share: "
            "%s. Add `max-parallel: %d` to the `strategy` of each large matrix." % (SHARE, said, PER_MATRIX))


def _changed(root):
    """The workflow files the branch changed against the main branch; all of them without one."""
    folder = Path(root, ".github", "workflows")
    files = sorted(p for p in folder.glob("*.y*ml") if p.is_file())
    for base in ("origin/HEAD", "origin/main", "origin/master") if files else ():
        r = subprocess.run(["git", "-C", str(root), "diff", "--name-only", base + "...HEAD", "--", str(folder)],
                           capture_output=True, text=True, timeout=30)
        if r.returncode == 0:
            names = {line.rpartition("/")[2] for line in r.stdout.splitlines()}
            return [p for p in files if p.name in names]
    return files


def main(root):
    files = _changed(root)
    if not files:
        return 0
    try:
        import yaml  # noqa: F401
    except ImportError:
        print("Pre-push lint: PyYAML is missing, the machine share of the workflows is not checked (#1576).")
        return 0
    refused = [(p, why) for p in files for why in [verdict(p.read_text(encoding="utf-8", errors="replace"))] if why]
    for p, why in refused:
        print("BLOCKED: .github/workflows/%s: %s" % (p.name, why))
    return REFUSED if refused else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
