"""The tables of `airuleset.py publish-app`: who may log in by default, and the apps without a login.

Pure data, zero imports.
"""

# host -> where the owner confirmed it is published PUBLIC: NO Access app at all
# (issue 1403). The app itself must limit what this hostname serves.
PUBLIC_APPS = {
    "listen.newlevel.media":
        "owner 27.11.2026, issue 1403 comment 'ROZHODNUTÉ ... PUBLIC, no "
        "Cloudflare Access app' (answer 'ano'); presenter guest page, port 8099",
    "listen-pp.newlevel.media":
        "owner 28.11.2026, issue 1407 comment 'ROZHODNUTÉ ... public, no "
        "Access, same as SNV' (answer '1'); PP presenter guest page, port 8099",
}

# The default allow list of a published app: the owner + marek (the same pair
# as the `claudy` webterm Access app; a test locks the two together).
PUBLISH_ALLOWED_EMAILS = ("drlik.zbynek@gmail.com", "drlik.marek@gmail.com")
PUBLISH_SESSION_DURATION = "730h"
PUBLISH_ALLOW_POLICY_NAME = "published app allowed users (#1370)"
