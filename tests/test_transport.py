import http.server
import threading
import unittest

from fastform.compile import RequestBlob
from fastform.transport import Response, WarmConnection


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length)
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.end_headers()
        self.wfile.write(b"echo:" + body)

    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ok")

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

    def _conn(self):
        conn = WarmConnection("127.0.0.1", port=self.port, use_tls=False)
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
        conn = self._conn()
        blob = RequestBlob(host="127.0.0.1", path="/x", body="a=1", headers={})
        self.assertEqual(conn.send(blob).status, 200)
        self.assertEqual(conn.send(blob).status, 200)

    def test_heartbeat_keeps_it_alive(self):
        conn = self._conn()
        self.assertTrue(conn.heartbeat("/ping", "SID=x"))

    def test_send_before_connect_raises(self):
        conn = WarmConnection("127.0.0.1", port=self.port, use_tls=False)
        blob = RequestBlob(host="127.0.0.1", path="/x", body="", headers={})
        with self.assertRaises(RuntimeError):
            conn.send(blob)


if __name__ == "__main__":
    unittest.main()
