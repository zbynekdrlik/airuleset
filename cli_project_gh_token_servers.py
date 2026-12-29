"""#1593: the projects' own servers, which are no project account of #1184 (nobody
bootstraps them), but work on GitHub like one. Each gets the same two tokens, so no
personal login lies there: one for its repositories, one for airuleset's issues.

The server side is set once, as its user: ``render_gh_app_shim`` as
``~/.local/bin/gh-app-shim`` (mode 755), then ``airuleset.py install``, which chains
``gh`` over it, then git's helper for github.com:
``!$HOME/.local/bin/gh-app-shim auth git-credential``. Proof:
``airuleset.py project-gh-token verify <name>``.
"""

# the name in cli_fleet.REMOTE_HOSTS -> its repositories
SERVERS = {
    "admin@forestshop-dev": {"repo": "zbynekdrlik/forestshop-app",
                             "extra_repos": ["zbynekdrlik/parovanie-produktov"]},
    "spinbike-vps": {"repo": "zbynekdrlik/spinbike"},
}


def spec(name):
    """The declaration the minter works from, like ``account_spec``."""
    return dict(SERVERS[name], github_app=True)


def target(name):
    import cli_fleet
    return next((h for h in cli_fleet.REMOTE_HOSTS if h["name"] == name), None)


def is_pending(name):
    """Paused by the owner, or no longer in the fleet: never contacted."""
    row = target(name)
    return row is None or bool(row.get("pending") or row.get("paused"))
