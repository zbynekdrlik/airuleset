### Architecture first

- Follow the patterns already in the codebase. When the structure itself is wrong, fix it instead of working around it; if that is too big here, file one `architecture-rework` ticket.
- Before you blame a library, read its source or documentation. If an approach should work and does not, find out why instead of trying the next one.
- Code that runs unattended, touches production data or serves another component is production software from the first commit: structure, error paths, tests.
- **A new long-lived component (service, CLI, daemon), or a part others need too,** starts with what already does it, by name: our stacks (`wstack` pages, `astack` sound, `vstack`, `dstack`, `nstack`), our repos, libraries. The design comment's `Architektúra:` section has the structure and the framework, or why none fits, from source you read. A new standalone app uses the house stack (`~/.claude/rules/house-stack.md`) unless the owner approved a deviation; an existing project keeps its stack, but takes shared parts too.
