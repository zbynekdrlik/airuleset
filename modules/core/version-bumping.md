### Versions

CI fails when the version on `dev` is not higher than on `main`. After `git fetch`, compare them, and if `dev` is not higher (right after a merge both are equal), make the bump your first commit. The project's `CLAUDE.md` names the version files.

The biggest change in a release decides (in Odoo behind the series): a fix raises the last number, a new function the middle one, a big rebuild the first, and those after it go to 0. A program in use is not `0.x`: its next ordinary release is 1.0.0, once nothing expects a leading `0.` or compares versions as text, its updater takes the step, and those who pin it know.
