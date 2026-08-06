import contextlib
import io
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

from fastform import fire, race, resolve  # noqa: E402
import dryrun  # noqa: E402
import calibrate  # noqa: E402


class TestResolveErrorExitCodes(unittest.TestCase):
    """A ResolveError must map to each entrypoint's bad-URL exit code, and
    nothing downstream (profile, cookies, network) may run."""

    def _run(self, main, argv):
        buf = io.StringIO()
        with mock.patch.object(
            resolve, "resolve_and_report", side_effect=resolve.ResolveError("nope")
        ), contextlib.redirect_stdout(buf):
            code = main(argv)
        return code, buf.getvalue()

    def test_fire(self):
        code, _ = self._run(fire.main, ["-u", "https://forms.gle/x", "--no-browser"])
        self.assertEqual(code, int(fire.ExitCode.NOT_PARSEABLE))

    def test_dryrun(self):
        code, _ = self._run(dryrun.main, ["-u", "https://forms.gle/x"])
        self.assertEqual(code, int(fire.ExitCode.NOT_PARSEABLE))

    def test_race(self):
        code, _ = self._run(race.main, ["-u", "https://forms.gle/x", "-t", "23:59:59"])
        self.assertEqual(code, int(fire.ExitCode.CONFIG))

    def test_calibrate(self):
        code, _ = self._run(
            calibrate.main, ["-u", "https://forms.gle/x", "-n", "1", "--yes"]
        )
        self.assertEqual(code, int(fire.ExitCode.CONFIG))


if __name__ == "__main__":
    unittest.main()
