"""Local authenticated HTTP/CONNECT proxy with validated, pinned destination IPs.

Default yt-dlp/gallery/FFmpeg HTTP traffic uses this proxy. Configured external
HTTP(S) upstream proxies receive numeric, validated CONNECT destinations as well.
"""

import base64
import ipaddress
import os
import secrets
import select
import socket
import ssl
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit, unquote


def connect_public(host, port, upstream=None):
    if port not in (80, 443):
        raise ValueError("Destination port not allowed")
    addresses = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    if not addresses or any(not ipaddress.ip_address(a[4][0]).is_global for a in addresses):
        raise ValueError("Non-public destination")
    for family, kind, proto, _, address in addresses:
        if upstream:
            return upstream_tunnel(upstream, address[0], port)
        sock = socket.socket(family, kind, proto)
        sock.settimeout(30)
        try:
            sock.connect(address)  # Numeric IP from the validation above: no second DNS lookup.
            return sock
        except OSError:
            sock.close()
    raise OSError("Destination unavailable")


def upstream_tunnel(url, address, port):
    parsed = urlsplit(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("Upstream proxy must support HTTP CONNECT")
    peer = socket.create_connection(
        (parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80)), timeout=30
    )
    try:
        if parsed.scheme == "https":
            peer = ssl.create_default_context().wrap_socket(peer, server_hostname=parsed.hostname)
        destination = f"[{address}]:{port}" if ":" in address else f"{address}:{port}"
        headers = [f"CONNECT {destination} HTTP/1.1", f"Host: {destination}"]
        if parsed.username is not None:
            credential = unquote(parsed.username) + ":" + unquote(parsed.password or "")
            headers.append(
                "Proxy-Authorization: Basic " + base64.b64encode(credential.encode()).decode()
            )
        peer.sendall(("\r\n".join(headers) + "\r\n\r\n").encode())
        response = b""
        while not response.endswith(b"\r\n\r\n") and len(response) < 16384:
            byte = peer.recv(1)
            if not byte:
                break
            response += byte
        if len(response.split()) < 2 or response.split()[1] != b"200":
            raise OSError("Upstream tunnel rejected")
        return peer
    except BaseException:
        peer.close()
        raise


class Proxy(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, secret, upstream=None):
        self.upstream = upstream
        self.authorization = "Basic " + base64.b64encode(("studio:" + secret).encode()).decode()
        self.slots = threading.BoundedSemaphore(32)
        super().__init__(("127.0.0.1", 0), Handler)

    def process_request(self, request, address):
        if not self.slots.acquire(False):
            request.close()
            return
        try:
            super().process_request(request, address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.slots.release()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # URLs/authentication headers must not be logged.

    def setup(self):
        super().setup()
        self.connection.settimeout(30)

    def authorized(self):
        if not secrets.compare_digest(
            self.headers.get("Proxy-Authorization", ""), self.server.authorization
        ):
            self.send_error(407)
            return False
        return True

    def tunnel(self, peer):
        while True:
            ready, _, _ = select.select([self.connection, peer], [], [], 30)
            if not ready:
                return
            for source in ready:
                data = source.recv(65536)
                if not data:
                    return
                (peer if source is self.connection else self.connection).sendall(data)

    def do_CONNECT(self):
        if not self.authorized():
            return
        try:
            parsed = urlsplit("//" + self.path)
            with connect_public(parsed.hostname, parsed.port or 443, self.server.upstream) as peer:
                self.send_response(200)
                self.end_headers()
                self.tunnel(peer)
        except (OSError, ValueError):
            self.close_connection = True

    def do_GET(self):
        if not self.authorized():
            return
        try:
            url = urlsplit(self.path)
            if url.scheme != "http" or url.username or url.password:
                raise ValueError("Invalid proxy request")
            with connect_public(url.hostname, url.port or 80, self.server.upstream) as peer:
                target = (url.path or "/") + ("?" + url.query if url.query else "")
                lines = [
                    f"{self.command} {target} HTTP/1.1",
                    f"Host: {url.netloc}",
                    "Connection: close",
                ]
                for key, value in self.headers.items():
                    if key.lower() not in (
                        "host",
                        "connection",
                        "proxy-connection",
                        "proxy-authorization",
                        "content-length",
                        "transfer-encoding",
                    ):
                        lines.append(f"{key}: {value}")
                peer.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("latin1"))
                while data := peer.recv(65536):
                    self.connection.sendall(data)
        except (OSError, ValueError):
            self.close_connection = True

    do_HEAD = do_GET


_lock = threading.Lock()
_servers = {}


def proxy_url(upstream=None):
    with _lock:
        pid = (os.getpid(), upstream)
        if pid not in _servers:
            secret = secrets.token_hex(24)
            server = Proxy(secret, upstream)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            _servers[pid] = (server, f"http://studio:{secret}@127.0.0.1:{server.server_port}")
        return _servers[pid][1]
