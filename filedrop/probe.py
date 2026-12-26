"""Who has a port: what the install asks before and after it starts the file-drop on it."""
import errno
import http.client
import socket
import urllib.request

from filedrop.server import FILEDROP_ID_HEADER, SHARE_ROUTE_PROBE_PATH, instance_id


def port_bindable(bind_ip, port):
    """True iff (bind_ip, port) can be bound right now.

    SO_REUSEADDR as the server's own HTTPServer.allow_reuse_address: a port merely in
    TIME_WAIT after OUR restart reads as free, a live LISTEN of another instance still
    as taken (#115). An address this box does not have says nothing about the port; any
    other bind failure = not usable here."""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        s.bind((bind_ip, port))
        return True
    except OSError as e:
        return e.errno == errno.EADDRNOTAVAIL
    finally:
        s.close()


def answering_id(ip, port):
    """The id (#1238) that the file-drop on (ip, port) says; None = no answer, or one without an id."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(f"http://{ip}:{port}{SHARE_ROUTE_PROBE_PATH}", timeout=3) as r:
            return (r.headers.get(FILEDROP_ID_HEADER) or "").strip() or None
    except (OSError, http.client.HTTPException):
        return None


def anothers_filedrop(bind_ip, port):
    """True iff the file-drop of ANOTHER account answers on (bind_ip, port) (#1573). Asked of the
    primary address, it says who leaves a port two accounts share: that address has one holder."""
    return answering_id(bind_ip, port) not in (None, instance_id(port))
