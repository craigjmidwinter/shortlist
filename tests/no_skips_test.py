"""tools/no_skips.py: the CI step after unittest fails when the run reports any skip."""
try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'tools'))
import no_skips  # noqa: E402

LOG = 'test_a ... ok\n\n----------------------------------------------------------------------\nRan %d tests in 1.234s\n\n%s\n'


class NoSkips(unittest.TestCase):
    def run_tool(self, text):
        with tempfile.NamedTemporaryFile('w', suffix='.log', delete=False) as fh:
            fh.write(text)
        self.addCleanup(Path(fh.name).unlink)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = no_skips.main([fh.name])
        return rc, out.getvalue()

    def test_a_clean_run_passes(self):
        self.assertEqual(self.run_tool(LOG % (971, 'OK')), (0, 'NO-SKIPS PASS: 971 tests ran, none skipped\n'))

    def test_any_skip_fails(self):
        rc, out = self.run_tool(LOG % (971, 'OK (skipped=1)'))
        self.assertEqual(rc, 1)
        self.assertIn('1 of 971 tests were skipped', out)
        rc, out = self.run_tool(LOG % (10, 'FAILED (failures=1, skipped=2)'))
        self.assertEqual(rc, 1)
        self.assertIn('2 of 10 tests were skipped', out)

    def test_a_failed_run_or_a_missing_summary_fails(self):
        self.assertEqual(self.run_tool(LOG % (10, 'FAILED (errors=1)'))[0], 1)
        rc, out = self.run_tool('Traceback (most recent call last):\n  ...\n')
        self.assertEqual(rc, 1)
        self.assertIn('no unittest summary line', out)

    def test_the_last_summary_counts(self):
        text = LOG % (5, 'OK (skipped=1)') + LOG % (7, 'OK')
        self.assertEqual(no_skips.summary(text), (7, 'OK', {}))
        self.assertEqual(no_skips.summary(LOG % (3, 'OK (skipped=2, expected failures=1)')),
                         (3, 'OK', {'skipped': 2, 'expected failures': 1}))


if __name__ == '__main__':
    unittest.main()
