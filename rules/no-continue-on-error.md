---
paths:
  - ".github/workflows/*.yml"
  - ".github/workflows/*.yaml"
---

### CI steps pass or fail

- `continue-on-error: true` needs the owner's written consent; CI's test-integrity check looks for it.
- No step that checks something and passes whatever the result, and no step that only informs. When a check cannot be made reliable, remove it, so that a green build means what it says.
