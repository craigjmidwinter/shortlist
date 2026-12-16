"""Runs the page's pure logic tests (tests/js/lib.test.js) with node. Skipped where node is not installed:
the page needs no node, only these tests do."""
try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import shutil, subprocess, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NODE = shutil.which('node')


@unittest.skipUnless(NODE, 'node is not installed')
class UiLogicTest(unittest.TestCase):
    def test_lib(self):
        r = subprocess.run([NODE, str(ROOT / 'tests' / 'js' / 'lib.test.js')], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertRegex(r.stdout, r'(\d+) of \1 passed')

    def test_speech_stays_on_this_computer(self):
        r = subprocess.run([NODE, str(ROOT / 'tests' / 'js' / 'speech.test.js')], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertRegex(r.stdout, r'(\d+) of \1 passed')

    def test_every_page_script_parses(self):
        for f in sorted((ROOT / 'web').glob('*.js')):
            r = subprocess.run([NODE, '--check', str(f)], capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 0, f.name + ': ' + r.stderr)


if __name__ == '__main__':
    unittest.main()
