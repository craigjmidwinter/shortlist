try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import subprocess, sys, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from tools import contrast as c

TOOL = str(ROOT / 'tools' / 'contrast.py')


class ContrastTest(unittest.TestCase):
    def test_known_ratios(self):
        self.assertAlmostEqual(c.ratio('#000000', '#ffffff'), 21.0, places=2)
        self.assertAlmostEqual(c.ratio('#ffffff', '#ffffff'), 1.0, places=2)
        self.assertAlmostEqual(c.ratio('#767676', '#ffffff'), 4.54, places=2)

    def test_tool_passes_on_tree(self):
        r = subprocess.run([sys.executable, TOOL], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn('contrast PASS', r.stdout)
        self.assertIn('app.css light', r.stdout)
        self.assertIn('app.css dark', r.stdout)
        self.assertIn('template two-rail', r.stdout)

    def test_control_fires(self):
        r = subprocess.run([sys.executable, TOOL, '--control'], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn('FAIL', r.stdout)
        self.assertIn('3.00:1', r.stdout)

    def test_low_contrast_css_fails(self):
        css = (ROOT / 'web' / 'app.css').read_text('utf-8').replace('--muted: #565b68', '--muted: #a0a0a0', 1)
        rows, problems = c.gather(css, ROOT / 'templates' / 'resume')
        self.assertTrue(any(not r[6] for r in rows))

    def test_dark_mismatch_is_reported(self):
        css = (ROOT / 'web' / 'app.css').read_text('utf-8').replace('--accent: #f0a072', '--accent: #f0a073', 1)
        rows, problems = c.gather(css, ROOT / 'templates' / 'resume')
        self.assertTrue(problems)

    def test_missing_token_fails(self):
        rows = c.check([('fg', 'nope')], {'fg': '#000000'}, 'x')
        self.assertFalse(rows[0][6])


if __name__ == '__main__':
    unittest.main()
