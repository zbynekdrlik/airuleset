---
name: deploy-ssh
description: Deploy binaries or scripts to remote machines via SSH. Covers the full stop-copy-start-verify cycle.
user-invocable: true
---

# Manual deploy

Host, user and login are in `TARGETS.md` in the project root (never committed). A project machine behind the `fleet` gateway gets its files with `remoteos-call <machine> put <local> <remote>` (`mcp-error-handling.md`).

#### 1. The source is a clean, committed ref

`git status --porcelain` is empty before anything is copied, because an uncommitted edit would go to production without review or record. Commit first, then deploy that commit, not the other way round.

- Copy from a clean checkout or an export of the ref: `git archive <ref> | tar -x -C <staging>`, then sync the staging directory. Build a binary from the clean tree and note its commit.
- `pre-deploy-clean-tree.sh` blocks `rsync`, `scp`, `sftp` and `sshpass` with a remote endpoint while the tree is dirty, in both directions; `--dry-run` passes. It does not see `docker build` of the working directory, streams (`tar c … | ssh host "tar x"`, `cat f | ssh host "cat > …"`) or `sftp -b batch host`. Check those yourself.
- To send files that really are outside a repo, use `AIRULESET_ALLOW_DIRTY_DEPLOY=1` or `# airuleset:deploy-dirty-ok` in the command. Not for source edits you did not commit.

#### 2. Stop, copy, start

| | Linux | Windows |
|---|---|---|
| Stop | `ssh USER@HOST "systemctl stop SERVICE"` | `ssh USER@HOST "taskkill /F /IM app.exe"` |
| Copy | `scp binary USER@HOST:/path/` | `scp binary USER@HOST:C:/path/` |
| Start | `ssh USER@HOST "systemctl start SERVICE"` | service: `sc start SERVICE`; desktop app: skill `windows-remote-gui` |

#### 3. Prove that the right bytes run

1. Compare every deployed file with the commit: `rsync --dry-run --checksum` shows no difference, or `git hash-object` equals the hash on the target.
2. Write the commit to the target (`DEPLOYED_SHA`, a version label or `/api/version`), so later drift can be seen.
3. Run the three checks of `post-deploy-verification`. When the service does not start: `journalctl -u SERVICE -n 50`.

The report's `Výstup:` token names the commit and the comparison, for example `Výstup: synced 9a048c5 to prod, all 5 files match HEAD`.
