### Models

The main session runs Opus 5.6 (`claude-opus-5-6[1m]`, `airuleset.MANAGED_MODEL`). That is the owner's choice, so don't suggest switching it.

Subagent model, type and count are your decision; a bare dispatch inherits the main model. Also allowed: Sonnet 5.6 (`claude-sonnet-5-6`), Sonnet/Opus 5.5, `claude-sonnet-5`, `claude-opus-4-8`. Blocked by `hooks/block-banned-model.sh`: Opus 5 (`claude-opus-5`, bare `opus`/`opusplan`) and Fable (`claude-fable-*`); the owner may pick `claude-fable-5-2` as the main model.
