---
name: deliver-files-as-urls
description: Deliver files as clickable public URLs via airuleset.py share — never /tmp paths. Load when producing a file the user needs.
user-invocable: false
---

### Sending a file to the owner

```bash
python3 ~/devel/airuleset/airuleset.py share <path-to-file>
```

It copies the file to the box's file-drop service, checks that the link answers and prints one URL, `https://drop-<box>.newlevel.media/s/<token>/<name>`. The token in the link is the permission. Use it for anything they should open or download: a recording, a screenshot, a PDF, an export, an archive, a report. A file attachment may be sent as well, not instead.

- **No URL and exit 1:** the public lane is missing or down. Repair it (`airuleset.py drop-gateway`, `airuleset.py filedrop status`). Don't fall back to a path or to a tailscale or LAN address; `--private` prints those only when the owner asks for one.
- **A file with credentials** is not shared this way: `secret show` (`skills/receive-files-credentials/DEEP.md`).
- **For somebody else** (who posts the clip, a customer): `share --public <path>`. The link opens without a login for anybody who has it, and ends after 14 days. Use it when the owner wants to pass the file on or publish it, not for private data. An ordinary link shows them a login page.
- **A file from the owner** comes through `airuleset.py upload` (`receive-files-via-upload-url.md`).

#### A design or proposal for approval

1. Make one standalone HTML page (doctype, charset, viewport, inline CSS) with visual mockups of the screens, committed as `docs/mockups/<topic>-vN.html` on the work branch, in a docs-only commit.
2. Send `https://raw.githack.com/<owner>/<repo>/<commit-sha>/docs/mockups/<file>.html`. Pinned to the commit, it does not change under the owner. Check first that it returns `200 text/html`. A revision is a new `-v2` file and a new commit.
3. raw.githack serves only public repos. For a private repo use `share`. A public page contains no secrets and no exploitable detail.
4. Not a claude.ai artifact (private to the account of the CLI, their browser cannot open it) and not a plain-text gist.
