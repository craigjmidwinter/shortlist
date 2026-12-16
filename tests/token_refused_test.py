try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import unittest
from pathlib import Path

JS = (Path(__file__).resolve().parent.parent / 'web' / 'app.js').read_text('utf-8')


class TokenRefusedTest(unittest.TestCase):
    def test_both_api_helpers_handle_a_401(self):
        self.assertEqual(JS.count('if (r.status === 401) return await tokenRefused();'), 2)

    def test_network_served_page_asks_again_and_local_page_says_restart(self):
        self.assertIn('The access token was no longer accepted. Enter it again.', JS)
        self.assertIn('The app was restarted since this page was opened. Reload the page to continue.', JS)
        self.assertIn("sessionStorage.removeItem('jobkit-token')", JS)


if __name__ == '__main__':
    unittest.main()
