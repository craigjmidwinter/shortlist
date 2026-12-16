try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import http.client, os, tempfile, threading, unittest
TEST_DATA_DIR = tempfile.mkdtemp()   # tests/isolation.py points the data folder here for each test
from http.server import ThreadingHTTPServer
from server import app


class GateDrain(unittest.TestCase):
    def test_refused_large_body_gets_a_clean_answer(self):
        srv = ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        port = srv.server_address[1]
        try:
            for ctype, host, want in (('text/plain', '127.0.0.1:%d' % port, 415), ('application/json', 'other.example.com', 403)):
                for _ in range(8):
                    c = http.client.HTTPConnection('127.0.0.1', port, timeout=10)
                    c.request('POST', '/api/profile', body=b'x' * 600000, headers={'Host': host, 'Content-Type': ctype, 'X-Jobkit-Token': app.TOKEN})
                    r = c.getresponse()
                    r.read()
                    self.assertEqual(r.status, want)
                    c.close()
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == '__main__':
    unittest.main()
