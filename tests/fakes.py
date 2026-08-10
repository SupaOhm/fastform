"""Offline test doubles for the network layer.

FakeConnection stands in for transport.WarmConnection: it records the exact
order of calls in .calls and returns canned responses (or raises), so
fire.main() and race._attempt() can be driven through every branch with no
socket, no Chrome store, and no browser subprocess.
"""

from fastform.transport import Response


def resp(status=200, location=None, body=b""):
    """A transport.Response with a fixed elapsed time (never asserted on)."""
    return Response(status=status, location=location, body=body, elapsed_ms=1.0)


class FakeConnection:
    """Records call order in .calls. Each of connect/get/send is either a value
    to return or a BaseException to raise — pass an OSError instance to simulate
    a socket failure at that stage."""

    def __init__(self, *, get=None, send=None, connect=None):
        self.calls = []
        self._get = get
        self._send = send
        self._connect = connect

    def connect(self):
        self.calls.append("connect")
        if isinstance(self._connect, BaseException):
            raise self._connect

    def get(self, path, cookie):
        self.calls.append("get")
        if isinstance(self._get, BaseException):
            raise self._get
        return self._get

    def send(self, blob):
        self.calls.append("send")
        if isinstance(self._send, BaseException):
            raise self._send
        return self._send

    def close(self):
        self.calls.append("close")


#: Matches f3's first question so the pipeline compiles at least one pair.
#: Happy-path fire tests pass --force so f3's other required questions do not
#: block the send.
LITERAL_BANK = [
    {"match": ["What is your full name?"], "value": "Alice Example"},
]
