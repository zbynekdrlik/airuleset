### URL Hygiene — No Dead Links, No Localhost

**Every URL you give the user opens for them, from their remote machine, at the moment you give it.** Done means:

- never `localhost` / `127.0.0.1`: a file or a published app goes out as its public URL (`deliver-files-as-urls.md`); only a dev preview uses the machine's own address (`hostname -I | awk '{print $1}'`);
- `curl -s -o /dev/null -w "%{http_code}" <url>` returned 200 (or the right success code) just before you presented it; a server started earlier in the session is re-checked, and a dead one is restarted BEFORE you show the URL, not after the user reports it broken.

This covers every URL: visual companion, dev servers, dashboards, preview mockups, deploy targets. Hook: `stop-check-prose-violations.sh` blocks a `localhost`/`127.0.0.1`/`0.0.0.0` URL on a `🌐` line only (the completion report's user-clickable marker); elsewhere this stays discipline. History: `.claude/rules-reference/no-localhost-urls-history.md` (#1461).
