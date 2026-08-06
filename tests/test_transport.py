import http.server
import threading
import unittest

from fastform.compile import RequestBlob
from fastform.transport import Response, WarmConnection


class _Handler(http.server.BaseHTTPRequestHandler):
    # HTTP/1.1 so the server keeps the connection alive between requests. Under
    # the default HTTP/1.0 the server closes after every response, http.client
    # silently opens a fresh socket, and test_connection_is_reusable would pass
    # even if WarmConnection failed to drain and reuse — i.e. it could not fail.
    # HTTP/1.1 keep-alive requires a correct Content-Length on every response.
    protocol_version = "HTTP/1.1"

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length)
        payload = b"echo:" + body
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        payload = b"ok"
        self.send_response(200)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):
        pass


class TestWarmConnection(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def _conn(self, timeout=15.0):
        conn = WarmConnection("127.0.0.1", port=self.port, use_tls=False, timeout=timeout)
        conn.connect()
        self.addCleanup(conn.close)
        return conn

    def test_send_returns_body_and_status(self):
        conn = self._conn()
        blob = RequestBlob(
            host="127.0.0.1", path="/x", body="a=1",
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        resp = conn.send(blob)
        self.assertIsInstance(resp, Response)
        self.assertEqual(resp.status, 200)
        self.assertEqual(resp.body, b"echo:a=1")

    def test_records_elapsed_time(self):
        conn = self._conn()
        blob = RequestBlob(host="127.0.0.1", path="/x", body="a=1", headers={})
        self.assertGreater(conn.send(blob).elapsed_ms, 0.0)

    def test_connection_is_reusable(self):
        # A real reuse guard: the SAME underlying socket must serve both
        # requests. If WarmConnection stopped draining the body, http.client
        # could not reuse the keep-alive socket; the short timeout makes that
        # regression fail fast here instead of hanging the suite.
        conn = self._conn(timeout=5.0)
        blob = RequestBlob(host="127.0.0.1", path="/x", body="a=1", headers={})
        self.assertEqual(conn.send(blob).status, 200)
        first_sock = id(conn._conn.sock)
        self.assertEqual(conn.send(blob).status, 200)
        self.assertEqual(id(conn._conn.sock), first_sock,
                         "second request opened a new socket — connection not reused")

    def test_heartbeat_keeps_it_alive(self):
        conn = self._conn()
        self.assertTrue(conn.heartbeat("/ping", "SID=x"))

    def test_send_before_connect_raises(self):
        conn = WarmConnection("127.0.0.1", port=self.port, use_tls=False)
        blob = RequestBlob(host="127.0.0.1", path="/x", body="", headers={})
        with self.assertRaises(RuntimeError):
            conn.send(blob)

    def test_get_before_connect_raises(self):
        conn = WarmConnection("127.0.0.1", port=self.port, use_tls=False)
        with self.assertRaises(RuntimeError):
            conn.get("/x", "SID=x")

    def test_connect_twice_closes_the_first_socket(self):
        conn = WarmConnection("127.0.0.1", port=self.port, use_tls=False)
        conn.connect()
        self.addCleanup(conn.close)
        conn.send(RequestBlob(host="127.0.0.1", path="/x", body="a=1", headers={}))
        first = conn._conn.sock
        conn.connect()  # must close `first` rather than leak it
        self.assertEqual(first.fileno(), -1, "first socket was leaked on reconnect")
        # the fresh connection still works
        self.assertEqual(
            conn.send(RequestBlob(host="127.0.0.1", path="/x", body="b=2", headers={})).status,
            200,
        )


if __name__ == "__main__":
    unittest.main()
