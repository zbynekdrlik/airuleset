### GitHub CLI recipes

`gh <cmd> --help` once is cheaper than a guessed flag. `create`, `edit`, `comment` and `close` have no `--json`; only `gh issue|pr list|view` (and `gh run list|view`) do.

**Create and keep the number** (the command prints the URL; the number is its last part):

```bash
num=$(gh issue create -t "Title" -F body.md -l bug | grep -oE '[0-9]+$')
num=$(gh pr create -t "Title" -F body.md -B main | grep -oE '[0-9]+$')
```

**Body from a file.** Write it with a quoted heredoc (`cat > body.md <<'EOF'`), so `$`, backticks and `%` stay as they are, then pass `-F body.md` (`-F -` reads stdin). Write the file in its own Bash call, not chained with the command that uses it: when a hook blocks the compound command, the file is not written either, and a later retry silently posts an older version of it.

**In `gh api` the case of the flag matters.** `-F`/`--field` reads the file when the value starts with `@`; `-f`/`--raw-field` always sends the literal string, and nothing warns you.

```bash
gh api repos/OWNER/REPO/issues/N/comments -F body=@/tmp/body.md     # posts the content of the file
gh api repos/OWNER/REPO/issues/N/comments -f body=@/tmp/body.md     # posts the string "@/tmp/body.md"
```

**Read fields:**

```bash
gh issue view "$num" --json number,title,state,url
gh issue list --json number,title,labels --jq '.[].number'
gh pr view "$num" --json mergeable,mergeStateStatus,statusCheckRollup
```

**Labels:** `-l name` (repeatable) on create, `gh issue edit <N> --add-label x --remove-label y` later. A reduced-authority stream that files a core or shared-infra ticket (a foreign `stream:` label) adds `-l needs-gatekeeper` and a line `Stream-routing: <reason>` in the body; the filing hook refuses it otherwise.

**Edit the title or body of a PR** through the API. `gh pr edit --title/--body` on the fleet's gh 2.45.0 fails on a retired GraphQL field, prints only a warning, exits 0 and changes nothing. `gh pr edit --add-label`, `--add-reviewer` and `--base` work.

```bash
gh api -X PATCH repos/OWNER/REPO/pulls/"$num" -f title="New title" -F body=@body.md
gh pr view "$num" --json title,body     # read it back
```

**Auto-close ignores negation.** On merge GitHub closes `#N` when the PR title or body has close/closes/closed, fix/fixes/fixed or resolve/resolves/resolved right before it, so "does NOT close #N" closes it. Write "leaves #N open".
