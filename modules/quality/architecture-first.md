### Architecture first

- Follow the patterns already in the codebase. When the structure itself is wrong, fix it instead of adding a workaround on top; if that is too big for this change, file one `architecture-rework` ticket.
- Before you blame a library, read its source or documentation. If an approach should work and does not, find out why instead of trying the next one.
- Code that runs unattended, touches production data or serves another component is production software from the first commit: structure, error paths, tests. "Just a script" describes its size, not its quality.
- **A new service, CLI, daemon or other long-lived component** starts by looking for something that already does it (our own repos, then libraries), by name. The ticket's design comment has an `Architektúra:` section with the structure and the framework chosen, or why none fits, based on source you read. A new standalone app uses the house stack (`~/.claude/rules/house-stack.md`) unless the owner approved a deviation; an existing project keeps its stack.
