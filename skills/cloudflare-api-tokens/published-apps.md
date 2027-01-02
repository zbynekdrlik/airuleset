# Publishing our web UIs — the fohmixer standard

Reference: fohmixer#17 and #26, also iemmixer. The aim is that nobody has to keep repairing it.

**Every web UI we build**

1. One name `<app>.newlevel.media`, on the LAN and on the internet.
2. Internet: a Cloudflare tunnel on the app's box (token in a file) behind a Cloudflare Access app. Order: Access app first, then DNS, and the ingress only when the login answers at the name (it takes up to a minute), so the app is never open.
3. Church LAN: one router entry, a CNAME to a local-only name (`<app>-lan.lan.`), never a plain A record and never public DNS to a private IP. mikrotik / mikrotik-nlm adds it after the owner confirms that app.
4. The app serves TLS on :443 with a Let's Encrypt certificate over DNS-01, renewed in-process (check every 12 h, renew under 30 days, the old one keeps serving). Port fohmixer's modules. Run `check_lan_dns.py` after every deploy.
5. Plain `http://<IP>:<port>` stays as the emergency path. The certificate state is in the app's own status endpoint; no external probe, alert or ticket, because nobody watches one.
6. The ACME token is `<app>-acme · claude` (DNS Write and Zone Read on newlevel.media), sealed on the box; airuleset mints and declares it.

A box whose :443 already belongs to an HTTPS front (nginx with certbot on the strih computers, installed by camera-box) keeps that one front. The app is one more site of it, serves plain HTTP behind it, and points 4 and 6 do not apply. The project that installs the front adds the site and its certificate. The name goes into the box's running tunnel, with `--origin-server-name` set to the app's own name.

**No app opens without a login because of the address it is asked from.** On the church LAN the router's entry (point 3) leads to the app itself. One exception is still in use and stays for now: presenter's own on `prsnv` and `prpp` (zbynekdrlik/presenter#1152).

**Tool** (on the controller, prints the plan without `--apply`):

```bash
python3 airuleset.py publish-app <host>.newlevel.media --tunnel <uuid> --origin https://127.0.0.1:443 [--apply]
```

**Before `--apply` compare the tunnel with the box.** The plan's `tunnel:` line has the connector; on the box `http://127.0.0.1:20241/ready` (the `--metrics` address of its `cloudflared`) must give the same `connectorId`. A tunnel of another computer gives the same login page, and only the owner sees the error behind it. Afterwards `/config` there shows the new name.

**Load the page under its public name before the owner gets it**, in a browser that leads the name to the app itself (Chromium's `--host-resolver-rules="MAP <host> <address>:<port>"`, opened with the scheme the app itself speaks, `http://` for a plain port), because the login hides what comes behind it. An app on `wstack-state` refuses its own scripts under a name outside `.lan` and `.local` until it says `Door::domains(&["newlevel.media"])`. Everybody behind the tunnel comes from `127.0.0.1`, so an app that lets programs of its own computer do more has to treat a request with `Cf-Connecting-Ip` as one from outside.

**Who may log in:** the default pair (the owner and marek), plus the extra people of that host in the controller's private `~/.config/airuleset/access-people.json`. An entry `{"only": [...]}` is the whole list, without the owner's default pair; write it before the first publish. Edit the file, then `publish-app --sync-people` (plan) and `--sync-people --apply`. No address goes into git or a ticket.

**Apps for a changing crew** (phones of volunteers, no list of e-mails; owner 23.12.2026): the app decides, not Cloudflare, so its name is published with `--public` and a row in `PUBLIC_APPS`, which the owner confirms. A new phone gives a name and waits; the question stands at the bottom right of the operator's screen without taking the focus; after a yes the phone comes in by itself and stays approved until a year without a login. The server refuses the connection of a phone that is not approved, keeps only a hash of its key (`HttpOnly` cookie), and the operator can take a phone off the list. It works without the internet. Port it from intercom: `hub/src/phone_access.rs` and the window of `intercom-tray`.

**A project asks airuleset** (`gh issue create -R zbynekdrlik/airuleset` or a peer message) for the tunnel and Access, the token and the router entry. It does not build the Cloudflare side itself and does not ask the owner how; airuleset asks them only to confirm that app.
