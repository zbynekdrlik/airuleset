### Versions

CI fails when the version on `dev` is not higher than on `main`. After `git fetch`, compare them, and if `dev` is not higher (right after a merge both are equal), make the bump your first commit. The project's `CLAUDE.md` names the version files.

A fix raises the last number, a new function the middle one and sets the last to 0, a big rebuild the first. A program in use is not `0.x`: its next ordinary release is 1.0.0, once you checked that nothing expects a leading `0.` or compares versions as text.
