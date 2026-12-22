---
paths:
  - "**/docs/**/navody*"
  - "**/docs/**/navody/**"
  - "**/docs/**/build-*-guide.py"
  - "**/docs/**/navody_*_sections.py"
  - "**/docs/**/*-qa.json"
---

### A guide section is an agent-eval fixture (#1077)

A client guide (Návody) is finished when the tenant's AI assistant answers the same questions correctly, and carries out the executable steps, on a copy and as the client persona, before the client sees the guide. Otherwise the guide and the assistant would tell the client different things.

1. **Fixture.** Every new or changed section of a tenant that has an assistant gets an entry in `docs/<tenant>/navody/<sekcia>-qa.json`: `guide`, `section`, `entries[{id, question, expected_answer, anchor}]`, and `instruction` + `expected_effect` for a step the assistant must carry out. Question and answer paraphrase the section.
2. **Run** it on a copy with the project's own runner `services/agent/scripts/eval_navody.py` (it refuses a production target and reverts the effects). Do not write another runner.
3. **Report** it in the READY-FOR-REVIEW hand-off. Both files must exist in the tree:

```
AI-eval: docs/<tenant>/navody/<sekcia>-qa.json → <rubric tally> (docs/ai-agent/eval-navody-<sekcia>-<dátum>.md)
```

A wrong answer is fixed in the guide (the text was unclear or wrong) or gets a ticket for the assistant's prompt or tools.

A tenant without an assistant, or with one that cannot run on a copy, writes the reason and the blocking ticket:

```
AI-eval: n/a — <prečo> (blokované #<ticket>)
```

When `.claude/streams/<stream>.md` has the line `agent_eval: NONE — <prečo>`, a bare `AI-eval: n/a` is enough. `airuleset.py handoff` refuses a change of guide sources without an `AI-eval:` line.
