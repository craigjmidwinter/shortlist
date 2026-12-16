try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import json, os, tempfile, threading, unittest, urllib.request, urllib.error
TEST_DATA_DIR = tempfile.mkdtemp()   # tests/isolation.py points the data folder here for each test
from http.server import ThreadingHTTPServer
from server import app

class ServerTest(unittest.TestCase):
    def test_no_profile_is_404_and_index_is_onboarding_host(self):
        srv = ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = 'http://127.0.0.1:%d' % srv.server_address[1]
        with self.assertRaises(urllib.error.HTTPError) as c:
            urllib.request.urlopen(urllib.request.Request(base + '/api/profile', headers={'X-Jobkit-Token': app.TOKEN}))
        self.assertEqual(c.exception.code, 404)
        self.assertIn(b'app.js', urllib.request.urlopen(base + '/').read())
        self.assertTrue(json.load(urllib.request.urlopen(base + '/api/health'))['ok'])
        srv.shutdown()

if __name__ == '__main__':
    unittest.main()
