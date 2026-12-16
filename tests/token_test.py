try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import http.client, json, os, sys, threading, unittest, re
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from server import app


class TokenTest(unittest.TestCase):
    def setUp(self):
        self.srv = ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.port = self.srv.server_address[1]

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()

    def req(self, method, path, headers=None, body=None):
        c = http.client.HTTPConnection('127.0.0.1', self.port, timeout=10)
        h = {'Host': '127.0.0.1:%d' % self.port}
        h.update(headers or {})
        c.request(method, path, body, h)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, data

    def test_token_is_random_and_long(self):
        self.assertGreaterEqual(len(app.TOKEN), 32)

    def test_api_needs_token(self):
        for method, path in (('GET', '/api/profile'), ('GET', '/api/picks'), ('GET', '/api/out/x.pdf'), ('GET', '/api/provider')):
            st, body = self.req(method, path)
            self.assertEqual(st, 401, path)
            self.assertIn('error', json.loads(body))
        st, _ = self.req('POST', '/api/postings/paste', {'Content-Type': 'application/json'}, b'{}')
        self.assertEqual(st, 401)

    def test_wrong_token_and_query_token_refused(self):
        self.assertEqual(self.req('GET', '/api/provider', {'X-Jobkit-Token': 'nope'})[0], 401)
        self.assertEqual(self.req('GET', '/api/provider', {'X-Jobkit-Token': ''})[0], 401)
        self.assertEqual(self.req('GET', '/api/provider?token=' + app.TOKEN)[0], 401)
        self.assertEqual(self.req('GET', '/api/provider', {'X-Jobkit-Token': app.TOKEN + 'x'})[0], 401)
        self.assertEqual(self.req('GET', '/api/provider', {'X-Jobkit-Token': 'caf\xe9'})[0], 401)

    def test_right_token_passes_and_health_is_open(self):
        self.assertEqual(self.req('GET', '/api/provider', {'X-Jobkit-Token': app.TOKEN})[0], 200)
        self.assertEqual(self.req('GET', '/api/health')[0], 200)

    def test_index_carries_token_static_stay_open(self):
        for p in ('/', '/index.html'):
            st, body = self.req('GET', p)
            self.assertEqual(st, 200)
            self.assertIn(('<meta name="jobkit-token" content="%s">' % app.TOKEN).encode(), body)
        for p in ('/app.js', '/app.css', '/favicon.svg'):
            st, body = self.req('GET', p)
            self.assertEqual(st, 200)
            self.assertNotIn(app.TOKEN.encode(), body)
        # a foreign Origin or Host never gets the page with the token
        self.assertEqual(self.req('GET', '/', {'Origin': 'http://example.com'})[0], 403)
        self.assertEqual(self.req('GET', '/', {'Host': 'example.com'})[0], 403)

    def test_page_sends_token_header_and_has_no_inline_script(self):
        js = (Path(app.ROOT) / 'web' / 'app.js').read_text('utf-8')
        self.assertIn('X-Jobkit-Token', js)
        html = (Path(app.ROOT) / 'web' / 'index.html').read_text('utf-8')
        self.assertNotRegex(html, r'<script(?![^>]*\bsrc=)')
        self.assertNotIn("'unsafe-inline'", app.csp(app.new_nonce(), page=True))

    def test_env_token_is_used(self):
        code = "import sys; sys.path.insert(0, %r); from server import app; print(app.TOKEN)" % str(Path(app.ROOT))
        import subprocess
        out = subprocess.run([sys.executable, '-c', code], env=dict(os.environ, JOBKIT_TOKEN='fixed-test-token'), capture_output=True, text=True).stdout.strip()
        self.assertEqual(out, 'fixed-test-token')


class NonLoopbackTest(TokenTest):
    """The same server flagged as bound to a non-loopback address, with an environment-set token."""
    SECRET = 'env-set-secret-token-for-test-0123456789'

    def setUp(self):
        self.patch = mock.patch.object(app, 'TOKEN', self.SECRET)
        self.patch.start()
        self.srv = ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
        self.srv.non_loopback = True
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.port = self.srv.server_address[1]

    def tearDown(self):
        super().tearDown()
        self.patch.stop()

    def test_index_carries_token_static_stay_open(self):
        for p in ('/', '/index.html', '/app.js', '/app.css'):
            st, body = self.req('GET', p)
            self.assertEqual(st, 200)
            self.assertNotIn(self.SECRET.encode(), body, p)
        self.assertIn(b'<meta name="jobkit-token" content="">', self.req('GET', '/')[1])

    def test_api_with_header_works_and_without_fails(self):
        self.assertEqual(self.req('GET', '/api/provider')[0], 401)
        self.assertEqual(self.req('GET', '/api/provider', {'X-Jobkit-Token': 'wrong'})[0], 401)
        self.assertEqual(self.req('GET', '/api/provider', {'X-Jobkit-Token': self.SECRET})[0], 200)

    def test_loopback_flag_default_still_embeds(self):
        self.srv.non_loopback = False
        self.assertIn(('content="%s"' % self.SECRET).encode(), self.req('GET', '/')[1])

    def test_is_non_loopback(self):
        for h in ('127.0.0.1', '::1', '[::1]', 'localhost', ' LOCALHOST '):
            self.assertFalse(app.is_non_loopback(h), h)
        for h in ('0.0.0.0', '192.0.2.5', 'example.com', '::'):
            self.assertTrue(app.is_non_loopback(h), h)

    def test_page_script_has_token_prompt(self):
        js = (Path(app.ROOT) / 'web' / 'app.js').read_text('utf-8')
        for needle in ('Enter the access token', "type: 'password'", 'sessionStorage', 'X-Jobkit-Token',
                       'That token was not accepted', 'status !== 401'):
            self.assertIn(needle, js)
        self.assertNotIn('localStorage.setItem(\'jobkit-token', js)


class BindTest(unittest.TestCase):
    def run_main(self, host, token):
        env = {'JOBKIT_TOKEN': token} if token else {}
        with mock.patch.object(app, 'HOST', host), mock.patch.dict(os.environ, env, clear=False):
            if not token:
                os.environ.pop('JOBKIT_TOKEN', None)
            with mock.patch.object(app, 'ThreadingHTTPServer') as srv, mock.patch('sys.stderr') as err:
                rc = app.main.__wrapped__() if hasattr(app.main, '__wrapped__') else app.main()
                return rc, srv.called, ''.join(c.args[0] for c in err.write.call_args_list)

    def test_non_loopback_without_token_refuses(self):
        for host in ('0.0.0.0', '192.0.2.10', '::'):
            rc, started, msg = self.run_main(host, None)
            self.assertEqual(rc, 1, host)
            self.assertFalse(started)
            self.assertIn('SHORTLIST_TOKEN', msg)

    def test_loopback_without_token_starts(self):
        for host in ('127.0.0.1', '::1', 'localhost'):
            with mock.patch.object(app, 'paths') as pm, mock.patch.object(app, 'ThreadingHTTPServer') as srv:
                srv.return_value.serve_forever.side_effect = KeyboardInterrupt
                with mock.patch.object(app, 'HOST', host), mock.patch.dict(os.environ, {}):
                    os.environ.pop('JOBKIT_TOKEN', None)
                    self.assertIsNone(app.main())
                self.assertTrue(srv.called)

    def test_non_loopback_with_token_starts_and_never_prints_it(self):
        with mock.patch.object(app, 'paths'), mock.patch.object(app, 'ThreadingHTTPServer') as srv, mock.patch('builtins.print') as pr:
            srv.return_value.serve_forever.side_effect = KeyboardInterrupt
            with mock.patch.object(app, 'HOST', '0.0.0.0'), mock.patch.dict(os.environ, {'JOBKIT_TOKEN': 'secret-xyz-token'}):
                self.assertIsNone(app.main())
            self.assertNotIn('secret-xyz-token', repr(pr.call_args_list))
            self.assertNotIn(app.TOKEN, repr(pr.call_args_list))

    def test_container_files(self):
        root = Path(app.ROOT)
        compose = (root / 'docker-compose.yml').read_text('utf-8')
        self.assertIn('SHORTLIST_HOST: "0.0.0.0"', compose)
        # SHORTLIST_TOKEN is required; the older JOBKIT_TOKEN still fills it when it is unset
        self.assertIn('${SHORTLIST_TOKEN:-${JOBKIT_TOKEN:?set SHORTLIST_TOKEN in your environment}}', compose)
        self.assertIn('"127.0.0.1:', compose)
        df = (root / 'Dockerfile').read_text('utf-8')
        self.assertNotIn('0.0.0.0', df)
        self.assertIn('JOBKIT_HOST=127.0.0.1', df)


if __name__ == '__main__':
    unittest.main()
