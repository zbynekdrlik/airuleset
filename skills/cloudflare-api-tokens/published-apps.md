# Our web UIs — fohmixer's standard (#1414, #1370)

Owner 1.12.2026 (issue 1414): "cloudflare a lokalny pristup mame na fohmixeri, iemmixeri ... to je nas standard a ma to byt airuleset pravidlo"; things must not need someone to keep fixing them.

**Every web UI we build** (reference: fohmixer#17/#26):
1. One name `<app>.newlevel.media` on the LAN and the internet.
2. Internet: a Cloudflare tunnel on the app's box (token in a file) behind a Cloudflare Access app (Access app FIRST, then ingress, then DNS).
3. Church LAN: ONE router entry, a CNAME to a local-only name (`<app>-lan.lan.`), never a plain A record, never public DNS to a private IP. mikrotik / mikrotik-nlm adds it after the owner confirms that app.
4. The app serves TLS on :443 with a Let's Encrypt cert by DNS-01, renewed in-process (12 h check, renew under 30 days, old cert keeps serving). Port fohmixer's modules. After every deploy: `check_lan_dns.py`.
5. Plain `http://<IP>:<port>` stays as the emergency path. Cert state in the app's own status endpoint. No external probe, no alert, no ticket: nobody watches it.
6. ACME token `<app>-acme · claude` (DNS Write + Zone Read, newlevel.media), sealed on the box; airuleset mints and declares it.

**Apps without own TLS (shading):** tunnel + Access + the venue-LAN bypass, an opt-in PER APP that only the OWNER confirms; Default = Access only; listed in `VENUE_BYPASS_APPS`; IPs synced by `venue-bypass-sync` every 3 min. New apps use the standard.

**Tool:** `python3 airuleset.py publish-app <host>.newlevel.media --tunnel <uuid> --origin https://127.0.0.1:443 [--venue-bypass] [--apply]` (controller; dry run by default). Who may log in = the owner pair + that host's extras in the controller's private `~/.config/airuleset/access-people.json`: `publish-app --sync-people [--apply]` (issue 1442).

**A project never builds the Cloudflare side itself and never asks the owner how:** it asks airuleset (`gh issue create -R zbynekdrlik/airuleset` or peer) for the tunnel + Access, the token and the router entry; airuleset asks the owner only to confirm that app.
