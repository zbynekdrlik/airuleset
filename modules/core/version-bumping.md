### Version bump

CI fails when the version on `dev` is not higher than on `main`. After `git fetch`, compare them, and if `dev` is not higher, make the bump your first commit. This is most often missed right after a merge, when both are equal again. The project's `CLAUDE.md` names the version files.
