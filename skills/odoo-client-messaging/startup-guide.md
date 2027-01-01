# Štartovací Introduction v produkte

Each tenant has one „Introduction / Začíname“ guide in the product, from which a new person can start without help. Build it with the feature and keep it current: a pull request that changes a screen also updates the guide, or says `Navody: n/a — <why>`.

- Static self-contained HTML in the repo, `docs/<tenant>/navody-<oblasť>.html`, served under a token path, with screenshots from a copy of the tenant's PROD. Not an Odoo `ir.attachment`: its CSP breaks the images.
- One section per device (kiosk with Fully Kiosk; own computer or phone through OTP), and contacts for the AI helper and IT.
- Check that a new user finds the guide from the product itself.
- The fact is in `.claude/streams/<stream>.md`: `navody_url: https://…` or `navody_url: NONE — #<ticket>`.
- The handover that links to it: `handover-compose.md`. Bypass of `gates/navody.py` for API-only work: `# airuleset:intro-link-ok <dôvod>`.
