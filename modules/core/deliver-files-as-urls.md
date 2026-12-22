### Files for the owner → skill `deliver-files-as-urls`

The owner cannot open paths on these machines. Send a file with `python3 ~/devel/airuleset/airuleset.py share <path>`, which prints one public HTTPS URL, or none and exit 1 when the public lane is down. Don't hand out a tailscale or LAN URL; `--private` is only for when the owner asks for it.

- A design for approval is `docs/mockups/<topic>-vN.html`, sent as a `raw.githack.com` URL pinned to the commit.
- A password or key is not a file: use `secret show` (`receive-files-via-upload-url.md`).
- A message about something the reader could open (a screen, record, report) carries its direct link, checked that it loads. A menu path alone is not enough.
- A web UI for the owner is published the fohmixer way: tunnel and Cloudflare Access outside, router CNAME on the LAN once the owner confirms it (`publish-app`). Ask airuleset about it, not the owner.
