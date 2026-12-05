"""airuleset — box-to-box file fetch (#1299).

A session on one box `share`s a file (`https://drop-<box>[-<acct>].newlevel.media
/s/<token>/<name>`); a session on another box runs

    airuleset.py fetch <share-url> [<dest>]

and gets it without the owner carrying it. Each drop lane's `<host>/s/` path has
its own Cloudflare Access app (`cli_drop_golive.share_fetch_app_payload`) that
admits ONE fleet Access service token next to the human include. That token sits
on every account as `~/.secrets/cf-fleet-fetch` (JSON `{client_id,
client_secret}`, 0600), delivered at push time by `provision_fleet_fetch_credential`
through the existing per-account delivery (`cli_remote._deliver_secret_to_hosts`).

Guarantees: only `https://drop-*.newlevel.media/s/<token>/<name>` URLs are
fetched (refused before the token is read); the token goes only into the two
`CF-Access-Client-*` request headers, never argv or output; redirects are never
followed (an Access login 302 is an error, not a page saved as the file); the
download lands 0600, never overwrites, and is checked against Content-Length.

Stdlib-only leaf (#433): no airuleset import at module level.
"""
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

FETCH_CREDS_PATH = Path.home() / ".secrets" / "cf-fleet-fetch"
UPLOADS_DIR = Path.home() / "uploads"
_DROP_HOST = re.compile(r"drop-[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.newlevel\.media")
_CHUNK = 1 << 20
_TIMEOUT = 60


MAX_BYTES = 8 * 1024 ** 3   # review r1: a lane without Content-Length cannot fill the disk


class FetchError(Exception):
    """A refused or failed fetch; the message never carries the token."""


def validate_share_url(url):
    """Return the file name of a `share` URL, or raise FetchError. Only
    `https://drop-*.newlevel.media/s/<token>/<name>` (no port, credentials,
    query or fragment; a name that is a plain file name)."""
    p = urllib.parse.urlsplit(url or "")
    if p.scheme != "https" or not _DROP_HOST.fullmatch(p.hostname or "") \
            or p.port is not None or p.username or p.password \
            or p.query or p.fragment or p.netloc != p.hostname:
        raise FetchError("refusing %r: only https://drop-*.newlevel.media/s/... "
                         "share URLs are fetched" % url)
    parts = p.path.split("/")
    if len(parts) < 4 or parts[0] != "" or parts[1] != "s" \
            or not re.fullmatch(r"[A-Za-z0-9_-]+", parts[2]) or not parts[-1]:
        raise FetchError("refusing %r: not a /s/<token>/<name> share URL" % url)
    name = urllib.parse.unquote(parts[-1])
    if name in (".", "..") or "/" in name or "\\" in name or "\x00" in name:
        raise FetchError("refusing %r: unsafe file name" % url)
    return name


def load_fetch_credentials(path=None):
    """`(client_id, client_secret)` from the fleet token file, or FetchError."""
    path = Path(path) if path is not None else FETCH_CREDS_PATH
    try:
        if os.stat(path).st_mode & 0o077:
            raise FetchError("fleet fetch token %s is readable by others — chmod 600" % path)
        data = json.loads(path.read_text())
    except OSError as e:
        raise FetchError("fleet fetch token %s unreadable (%s) — push delivers it "
                         "once the owner stored it on the controller"
                         % (path, type(e).__name__)) from None
    except ValueError:
        raise FetchError("fleet fetch token %s is not JSON" % path) from None
    cid = data.get("client_id") if isinstance(data, dict) else None
    sec = data.get("client_secret") if isinstance(data, dict) else None
    if not (isinstance(cid, str) and cid and isinstance(sec, str) and sec):
        raise FetchError("fleet fetch token %s lacks client_id/client_secret" % path)
    return cid, sec


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None                  # surface 3xx as HTTPError, never follow


def _default_opener():
    return urllib.request.build_opener(_NoRedirect)


def _default_urlopen():
    return _default_opener().open


def _target(name, dest, uploads_dir):
    if dest is None:
        base = Path(uploads_dir) if uploads_dir is not None else UPLOADS_DIR
        base.mkdir(mode=0o700, parents=True, exist_ok=True)
        return base / name
    d = Path(os.path.expanduser(str(dest)))
    return d / name if d.is_dir() else d


def _explain(code):
    if code in (301, 302, 303, 307, 308):
        return ("HTTP %s: Access sent the login redirect — this lane has no "
                "service-token policy yet (the /s/ app is PENDING)" % code)
    if code in (401, 403):
        return ("HTTP %s: Access refused the fleet token — wrong/revoked token "
                "or the /s/ policy does not name it" % code)
    if code == 404:
        return "HTTP 404: the share link is unknown or expired"
    return "HTTP %s from the drop lane" % code


def fetch(url, dest=None, *, creds_path=None, uploads_dir=None, urlopen=None):
    """Download `url` to `dest` (default `~/uploads/<name>`); returns the Path."""
    name = validate_share_url(url)
    out = _target(name, dest, uploads_dir)
    if os.path.lexists(out):
        raise FetchError("%s exists — refusing to overwrite" % out)
    cid, sec = load_fetch_credentials(creds_path)
    req = urllib.request.Request(url, headers={
        "CF-Access-Client-Id": cid, "CF-Access-Client-Secret": sec,
        "Accept-Encoding": "identity", "User-Agent": "airuleset-fetch"})
    opener = urlopen if urlopen is not None else _default_urlopen()
    try:
        resp = opener(req, timeout=_TIMEOUT)
    except urllib.error.HTTPError as e:
        raise FetchError(_explain(e.code)) from None
    except (urllib.error.URLError, OSError) as e:
        raise FetchError("cannot reach the drop lane (%s)" % type(e).__name__) from None
    with resp:
        status = getattr(resp, "status", 200)
        if status != 200:
            raise FetchError(_explain(status))
        want = resp.headers.get("Content-Length")
        try:
            fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                         0o600)
        except FileExistsError:
            raise FetchError("%s exists — refusing to overwrite" % out) from None
        except OSError as e:
            raise FetchError("cannot write %s (%s)" % (out, type(e).__name__)) from None
        got = 0
        try:
            with os.fdopen(fd, "wb") as f:
                while True:
                    chunk = resp.read(_CHUNK)
                    if not chunk:
                        break
                    got += len(chunk)
                    if got > MAX_BYTES:
                        raise FetchError("over the %d-byte cap — aborted" % MAX_BYTES)
                    f.write(chunk)
            if want is not None and int(want) != got:
                raise FetchError("size mismatch: got %d bytes, Content-Length %s"
                                 % (got, want))
        except OSError as err:
            os.unlink(out)
            raise FetchError("download failed (%s)" % type(err).__name__) from None
        except BaseException:
            os.unlink(out)
            raise
    if want is None:
        print("fetch: no Content-Length from the lane — size unchecked (%d bytes)"
              % got, file=sys.stderr)
    return out


def cmd_fetch(args):
    try:
        out = fetch(args.url, getattr(args, "dest", None),
                    creds_path=FETCH_CREDS_PATH, uploads_dir=UPLOADS_DIR,
                    urlopen=_default_urlopen())
    except FetchError as e:
        print("fetch: FAILED — %s" % e, file=sys.stderr)
        return 1
    print("fetch: saved %s (%d bytes)" % (out, out.stat().st_size))
    return 0


def register_parser(sub):
    p = sub.add_parser(
        "fetch",
        help="#1299: download another box's `share` URL (drop-*/s/...) with the "
             "fleet Access token; saves to ~/uploads/<name> unless <dest> given")
    p.add_argument("url", help="https://drop-*.newlevel.media/s/<token>/<name>")
    p.add_argument("dest", nargs="?", default=None,
                   help="target file or existing directory (never overwritten)")


# --------------------------------------------------------------------------- #
# push-time delivery of the token to every account
# --------------------------------------------------------------------------- #
_REMOTE_WRITE = ("umask 077; mkdir -p ~/.secrets && chmod 700 ~/.secrets && "
                 "cat > ~/.secrets/cf-fleet-fetch.new && "
                 "chmod 600 ~/.secrets/cf-fleet-fetch.new && "
                 "mv -f ~/.secrets/cf-fleet-fetch.new ~/.secrets/cf-fleet-fetch")


def _owner_account(h):
    """The token opens every /s/ share link past Access, so only the owner's own
    accounts get it: full authority, not a forestshop account (Marek's realm) and
    not a non-developer work account (a declared `role`, #1432)."""
    import cli_fleet
    import cli_office_profile
    user = h.get("user")
    return (user in cli_fleet.FULL_AUTHORITY_USERS
            and not str(h.get("name", "")).endswith("@forestshop-dev")
            and not cli_office_profile.role_for(user))


def provision_fleet_fetch_credential(hosts=None, run=None, source=None,
                                     skip_names=None, control_opts=None):
    """Deliver the controller's `~/.secrets/cf-fleet-fetch` to every deployable
    account (`cli_remote._deployable_hosts`: pending/paused/self excluded; webterm
    observers run no Claude and are excluded too) over the push's ssh, value on
    stdin only. No source yet = ONE loud PENDING line and no failure (the owner
    has not created the token; the push must not fail for it). A malformed
    source = every target failed, nothing shipped. Returns [(name, reason)]."""
    import subprocess
    import cli_fleet
    import cli_remote
    if run is None and source is None and os.environ.get("PYTEST_CURRENT_TEST"):
        return []    # #1196 shape: a push test with patched ssh never reads the real token
    run = run or subprocess.run
    targets = [h for h in cli_remote._deployable_hosts(hosts)
               if not cli_fleet.is_webterm_observer(h.get("user")) and _owner_account(h)]
    if not targets:
        return []
    src = Path(source) if source is not None else FETCH_CREDS_PATH
    if not src.is_file():
        print("  fleet-fetch token PENDING: %s absent on this box — not delivered "
              "(#1299)" % src, file=sys.stderr)
        return []
    try:
        cid, sec = load_fetch_credentials(src)
    except FetchError as e:
        print("  ⚠ fleet-fetch token NOT delivered: %s" % e, file=sys.stderr)
        return [(h["name"], "fleet-fetch-source-invalid") for h in targets]
    failed, deliverable = [], []
    for h in targets:
        if h["name"] in set(skip_names or ()):
            print("  ⚠ fleet-fetch token delivery to %s SKIPPED — its deploy leg "
                  "already failed auth this run" % h["name"], file=sys.stderr)
            failed.append((h["name"], "skipped-known-auth-failure"))
        else:
            deliverable.append(h)
    value = json.dumps({"client_id": cid, "client_secret": sec})
    failed.extend(cli_remote._deliver_secret_to_hosts(
        deliverable, value, _REMOTE_WRITE, "fleet-fetch token", run,
        control_opts=control_opts))
    return failed
