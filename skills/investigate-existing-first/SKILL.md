---
name: investigate-existing-first
description: Investigate existing libraries/frameworks/OCA repos before proposing custom development. Load before recommending custom work.
user-invocable: false
---

### Look for an existing solution first

Custom scope is usually overestimated when nobody opened the existing solution, and the owner then pays for maintaining code that did not have to exist.

1. **The owner's own projects:** `gh search code <term> --owner zbynekdrlik`, `gh repo list zbynekdrlik`, and the matching repo's `.claude/rules/`. Reuse the code and its verified findings and research only what is missing.
2. **Other candidates by name:** libraries, npm/PyPI/crates packages, framework built-ins, Odoo and OCA modules, what this project already has.
3. **Read their source,** not only the registry page: manifest, model and view definitions, type stubs, the README in the repository, recent issues for known gaps. `curl -s https://raw.githubusercontent.com/...` is enough.
4. **Sort every piece of the planned work:** provided already, configuration or data only (e-mail templates, access groups, report layouts often are), or really custom code.
5. **Report the honest size,** with the files you read: what is configuration, how many lines of code, and which gap each custom part closes. When a solution covers most of the need, say what is missing, why it cannot be configured, and whether the fix can go upstream.
