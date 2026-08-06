import unittest

from fastform import resolve


class FakeResp:
    def __init__(self, status, location=None, body=b""):
        self.status = status
        self._location = location
        self._body = body

    def read(self):
        return self._body

    def getheader(self, name):
        return self._location if name == "Location" else None


class FakeConn:
    """One scripted response; records the request made."""

    def __init__(self, resp, log):
        self.resp = resp
        self.log = log

    def request(self, method, path, headers=None):
        self.log.append((method, path))

    def getresponse(self):
        return self.resp

    def close(self):
        pass


def factory_from(responses):
    """A connection_factory that hands out one FakeConn per hop, in order."""
    log = []
    it = iter(responses)

    def factory(host):
        return FakeConn(next(it), log)

    factory.log = log
    return factory


DOCS = "https://docs.google.com/forms/d/e/ID/viewform"


class TestResolveShortLink(unittest.TestCase):
    def test_non_short_link_unchanged_and_no_network(self):
        def boom(host):
            raise AssertionError("must not open a connection for a full URL")

        self.assertEqual(
            resolve.resolve_short_link(DOCS, connection_factory=boom), DOCS
        )

    def test_single_hop_resolves(self):
        f = factory_from([FakeResp(302, location=DOCS)])
        out = resolve.resolve_short_link(
            "https://forms.gle/abcd", connection_factory=f
        )
        self.assertEqual(out, DOCS)
        self.assertEqual(f.log, [("GET", "/abcd")])

    def test_relative_location_is_joined(self):
        # A redirect Location relative to forms.gle stays on forms.gle, then a
        # second hop reaches docs. Exercises urljoin.
        f = factory_from([
            FakeResp(302, location="/xy"),
            FakeResp(302, location=DOCS),
        ])
        self.assertEqual(
            resolve.resolve_short_link(
                "https://forms.gle/abcd", connection_factory=f
            ),
            DOCS,
        )

    def test_non_forms_destination_raises(self):
        f = factory_from([FakeResp(302, location="https://evil.example.com/x")])
        with self.assertRaises(resolve.ResolveError):
            resolve.resolve_short_link(
                "https://forms.gle/abcd", connection_factory=f
            )

    def test_non_redirect_raises(self):
        f = factory_from([FakeResp(404)])
        with self.assertRaises(resolve.ResolveError):
            resolve.resolve_short_link(
                "https://forms.gle/dead", connection_factory=f
            )

    def test_hop_budget_exhausted_raises(self):
        f = factory_from([FakeResp(302, location="/loop")] * 10)
        with self.assertRaises(resolve.ResolveError):
            resolve.resolve_short_link(
                "https://forms.gle/loop", connection_factory=f
            )


class TestResolveAndReport(unittest.TestCase):
    def test_prints_when_changed(self):
        f = factory_from([FakeResp(302, location=DOCS)])
        printed = []
        out = resolve.resolve_and_report(
            "https://forms.gle/abcd",
            print_fn=printed.append,
            connection_factory=f,
        )
        self.assertEqual(out, DOCS)
        self.assertEqual(len(printed), 1)
        self.assertIn("resolved", printed[0])
        self.assertIn(DOCS, printed[0])

    def test_silent_when_unchanged(self):
        printed = []
        out = resolve.resolve_and_report(
            DOCS, print_fn=printed.append, connection_factory=lambda h: None
        )
        self.assertEqual(out, DOCS)
        self.assertEqual(printed, [])


if __name__ == "__main__":
    unittest.main()
