"""Hold a connection open so sending costs a socket write, not a handshake.

A cold DNS + TCP + TLS setup to docs.google.com on residential internet is
150-350ms and highly variable — bigger and jitterier than anything else in the
path. Connecting early and heartbeating turns that into zero.
"""

import http.client
import time
from dataclasses import dataclass

from fastform.compile import RequestBlob
from fastform.cookies import USER_AGENT


@dataclass
class Response:
    status: int
    location: str | None
    body: bytes
    elapsed_ms: float


class WarmConnection:
    """One pre-established HTTP connection, reused across requests."""

    def __init__(
        self,
        host: str,
        port: int | None = None,
        timeout: float = 15.0,
        use_tls: bool = True,
    ):
        self.host = host
        self.port = port
        self.timeout = timeout
        self.use_tls = use_tls
        self._conn: http.client.HTTPConnection | None = None

    def connect(self) -> None:
        if self._conn is not None:
            self._conn.close()
        cls = (
            http.client.HTTPSConnection if self.use_tls else http.client.HTTPConnection
        )
        self._conn = cls(self.host, port=self.port, timeout=self.timeout)
        self._conn.connect()

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def _request(self, method, path, body, headers) -> Response:
        if self._conn is None:
            raise RuntimeError("connect() must be called before sending")
        started = time.perf_counter_ns()
        self._conn.request(method, path, body=body, headers=headers)
        resp = self._conn.getresponse()
        payload = resp.read()  # must drain fully or the connection cannot be reused
        elapsed_ms = (time.perf_counter_ns() - started) / 1_000_000
        return Response(
            status=resp.status,
            location=resp.getheader("Location"),
            body=payload,
            elapsed_ms=elapsed_ms,
        )

    def get(self, path: str, cookie: str) -> Response:
        return self._request(
            "GET", path, None, {"Cookie": cookie, "User-Agent": USER_AGENT}
        )

    def send(self, blob: RequestBlob) -> Response:
        return self._request("POST", blob.path, blob.body, blob.headers)

    def heartbeat(self, path: str, cookie: str) -> bool:
        """Keep the socket and any NAT mapping alive. Reconnects on failure."""
        try:
            self.get(path, cookie)
            return True
        except (OSError, http.client.HTTPException):
            self.close()
            try:
                self.connect()
                return True
            except OSError:
                return False
