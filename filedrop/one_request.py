"""The base of our small web servers: what a request carries is never read as the next request.

The tunnel puts the requests of all visitors on shared connections, and some paths have no login
in front of them. A body the server does not read would be taken for the next request, so its
sender could ask for a file behind the login, or spoil the request of somebody else (#1617).
So after a request with a body the connection ends. The servers that read a body are no exception.
"""
from http.server import BaseHTTPRequestHandler


class OneRequest(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    _connection_said = False

    def parse_request(self):
        self._connection_said = False
        if not super().parse_request():
            return False
        h = self.headers
        # The parser stops at a line that is no header and keeps the rest as a "body" of its own:
        # a length may stand there unseen. So whatever it did not fully read ends the connection.
        if (h.get_all("Transfer-Encoding") or any(n != "0" for n in h.get_all("Content-Length", []))
                or h.defects or h.get_payload() or any("\r" in v or "\n" in v for v in h.values())):
            self.close_connection = True
        return True

    def handle_expect_100(self):
        self.send_response_only(100)
        super().end_headers()           # not ours: the end of the connection belongs to the answer
        return True

    def send_header(self, keyword, value):
        if keyword.lower() == "connection":
            if self._connection_said:
                return
            self._connection_said = True
        super().send_header(keyword, value)

    def end_headers(self):
        if self.close_connection:
            self.send_header("Connection", "close")
        super().end_headers()
