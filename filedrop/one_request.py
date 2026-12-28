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
        if self.headers.get_all("Transfer-Encoding") or any(
                n.strip() != "0" for n in self.headers.get_all("Content-Length", [])):
            self.close_connection = True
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
