---
paths:
  - "**/*openrouter*"
  - "**/*soniox*"
---

### Paid AI calls

The owner pays OpenRouter and Soniox from a prepaid credit of all projects together, and only when he knows what the money was for. His page shows every project's calls by purpose against a monthly budget.

- **Every call says what it is for**, in one short fixed word without names or people's text: OpenRouter in the request's field `user` (`deploy_check`), Soniox in `client_reference_id` as `<project> <place> <purpose>` (`presenter snv listening`).
- **A big job says its price before it runs.** A comparison of models, recordings or transcripts in bulk, a run over a whole library: measure the price on a few items, write the sum on the ticket, and above 1 USD tell airuleset with `peer_send` first. Above the project's budget the owner decides.
- **What was paid for is kept.** The same input is not sent twice, and a new prompt, voice or model does not make stored results again by itself: the old one serves until somebody needs the new one. Nothing is made ahead for the case that somebody might ask.
- **A check after a deploy is a question of a few tokens**, without the program's own prompt and without thinking: it proves that the key and the model answer.
- A key has a limit near the project's budget, so a loop stops by itself. airuleset makes the keys and sets the limits.
