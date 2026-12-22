### Pushing → skill `ci-push-discipline`

Before a push: merge the base (`git fetch && git merge origin/<base>`) and run the linter. After it: most repos do not cancel a superseded run, so cancel the old one yourself. Put all fixes for one CI failure into one push. Building and testing locally is fine; CI stays the merge gate.
