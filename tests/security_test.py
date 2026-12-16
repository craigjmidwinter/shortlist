try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import http.client, io, json, os, socket, tempfile, threading, unittest, urllib.error, urllib.request, zipfile
from unittest import mock
TEST_DATA_DIR = tempfile.mkdtemp()   # tests/isolation.py points the data folder here for each test
from http.server import ThreadingHTTPServer
from core import extract, postings, provider
from core.provider import ProviderConfigError, check_argv, check_base_url
from server import app
from sources import base, greenhouse

J = {'Content-Type': 'application/json'}


class Srv(unittest.TestCase):
    def setUp(self):
        self.srv = ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.port = self.srv.server_address[1]

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()

    def req(self, method, path, body=None, headers=None, host=None):
        c = http.client.HTTPConnection('127.0.0.1', self.port, timeout=10)
        h = {'Host': host or '127.0.0.1:%d' % self.port, 'X-Jobkit-Token': app.TOKEN}
        h.update(headers or {})
        c.request(method, path, body, h)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, data, r


class GateTest(Srv):
    def test_host_must_be_local(self):
        for h in ('evil.example.com:%d' % self.port, 'evil.example.com', '127.0.0.1', '127.0.0.1:1', 'localhost.example.com:%d' % self.port):
            self.assertEqual(self.req('GET', '/api/health', host=h)[0], 403, h)
        for h in ('127.0.0.1:%d', 'localhost:%d', '[::1]:%d', 'LOCALHOST:%d'):
            self.assertEqual(self.req('GET', '/api/health', host=h % self.port)[0], 200, h)

    def test_rebinding_put_provider_refused_and_nothing_written(self):
        st, _, _ = self.req('PUT', '/api/provider', json.dumps({'kind': 'command', 'argv': ['cmd.exe', '/c', 'x']}), J,
                            host='evil.example.com:%d' % self.port)
        self.assertEqual(st, 403)
        self.assertFalse(provider.provider_path().exists())

    def test_origin_must_match(self):
        me = 'http://127.0.0.1:%d' % self.port
        self.assertEqual(self.req('GET', '/api/health', headers={'Origin': me})[0], 200)
        for o in ('http://evil.example.com', 'null', 'https://127.0.0.1:%d' % self.port, 'http://localhost:%d' % self.port):
            self.assertEqual(self.req('GET', '/api/health', headers={'Origin': o})[0], 403, o)
            self.assertEqual(self.req('POST', '/api/postings/paste', '{"text":"x"}', dict(J, Origin=o))[0], 403, o)

    def test_post_put_need_json(self):
        for m, p in (('POST', '/api/postings/paste'), ('PUT', '/api/provider'), ('POST', '/api/onboarding/confirm')):
            self.assertEqual(self.req(m, p, '{}', {'Content-Type': 'text/plain'})[0], 415)
            self.assertEqual(self.req(m, p, '{}')[0], 415)
            self.assertEqual(self.req(m, p, '{}', {'Content-Type': 'application/x-www-form-urlencoded'})[0], 415)
        self.assertEqual(self.req('POST', '/api/postings/paste', '{"text":""}', J)[0], 422)
        self.assertEqual(self.req('POST', '/api/postings/paste', '{"text":""}', {'Content-Type': 'application/json; charset=utf-8'})[0], 422)

    def test_multipart_only_for_extract(self):
        mp = {'Content-Type': 'multipart/form-data; boundary=b'}
        body = b'--b--\r\n'
        self.assertNotEqual(self.req('POST', '/api/onboarding/extract', body, mp)[0], 415)
        self.assertEqual(self.req('POST', '/api/postings/paste', body, mp)[0], 415)

    def test_options_and_other_methods(self):
        self.assertEqual(self.req('OPTIONS', '/api/provider')[0], 403)
        self.assertEqual(self.req('OPTIONS', '/api/provider', host='evil.example.com')[0], 403)
        self.assertEqual(self.req('DELETE', '/api/provider', host='evil.example.com')[0], 403)
        self.assertEqual(self.req('DELETE', '/api/provider')[0], 405)

    def test_extra_allowed_hosts_env(self):
        h = 'jobs.example.com:%d' % self.port
        self.assertEqual(self.req('GET', '/api/health', host=h)[0], 403)
        os.environ['JOBKIT_ALLOWED_HOSTS'] = 'jobs.example.com, other.example.com:9000'
        try:
            self.assertEqual(self.req('GET', '/api/health', host=h)[0], 200)
            self.assertEqual(self.req('GET', '/api/health', host='other.example.com:9000')[0], 200)
            self.assertEqual(self.req('GET', '/api/health', host='evil.example.com:%d' % self.port)[0], 403)
        finally:
            del os.environ['JOBKIT_ALLOWED_HOSTS']

    def test_security_headers(self):
        st, _, r = self.req('GET', '/')
        self.assertEqual(st, 200)
        self.assertEqual(r.getheader('X-Content-Type-Options'), 'nosniff')
        self.assertEqual(r.getheader('X-Frame-Options'), 'DENY')
        self.assertEqual(r.getheader('Referrer-Policy'), 'no-referrer')
        csp = r.getheader('Content-Security-Policy')
        self.assertIn("script-src 'self'", csp)
        self.assertIn("frame-ancestors 'none'", csp)
        self.assertNotIn('unsafe', csp)
        self.assertEqual(self.req('GET', '/api/health', host='evil.example.com')[2].getheader('X-Frame-Options'), 'DENY')

    def test_stalled_client_is_cut_off(self):
        self.assertEqual(app.Handler.timeout, 30)
        old = app.Handler.timeout
        app.Handler.timeout = 0.5
        try:
            s = socket.create_connection(('127.0.0.1', self.port), timeout=10)
            s.sendall(('POST /api/postings/paste HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nContent-Type: application/json\r\n'
                       'X-Jobkit-Token: %s\r\nContent-Length: 5000\r\n\r\n{' % (self.port, app.TOKEN)).encode())
            try:
                data = s.recv(4096)  # the server gives up and answers or closes instead of waiting forever
            except (ConnectionResetError, ConnectionAbortedError):
                data = b''  # closing with unread bytes can reset the connection on Windows: still cut off
            self.assertTrue(data == b'' or b' 422 ' in data.split(b'\r\n')[0])
            s.close()
        finally:
            app.Handler.timeout = old


class ProviderTest(Srv):
    def test_base_url_rule(self):
        for ok in ('https://api.example.com', 'http://127.0.0.1:8080', 'http://localhost/v1'):
            self.assertIsNone(check_base_url(ok), ok)
        for bad in ('http://api.example.com', 'ftp://x.example.com', 'https://', 'https://u:p@api.example.com', 'http://127.0.0.1.example.com', ''):
            self.assertIsNotNone(check_base_url(bad), bad)

    def test_put_provider_rejects_http_base(self):
        st, data, _ = self.req('PUT', '/api/provider', json.dumps({'kind': 'api', 'api': 'openai', 'base_url': 'http://api.example.com', 'model': 'm'}), J)
        self.assertEqual(st, 422)
        self.assertIn('https', json.loads(data)['error'])
        st, _, _ = self.req('PUT', '/api/provider', json.dumps({'kind': 'api', 'api': 'openai', 'base_url': 'https://api.example.com', 'model': 'm'}), J)
        self.assertEqual(st, 200)
        provider.provider_path().unlink()

    def test_api_adapter_refuses_http(self):
        with self.assertRaises(ProviderConfigError):
            provider.ApiProvider('openai', 'http://api.example.com', 'm', 'k')

    def test_argv_refusals(self):
        for argv in (['codex', '-c', 'approval_policy=never'], ['codex', '-c', 'sandbox_mode=danger-full-access'],
                     ['codex', '-c', 'sandbox_mode=workspace-write'], ['claude', 'approval_policy=never'],
                     ['claude', '--mcp-config', 'f.json'], ['claude', '--add-dir', '/'], ['claude', '--settings', 'f.json'],
                     ['claude', '--allow-all'], ['claude', '--allow-all-paths'], ['claude', '--yes-always'],
                     ['claude', '--bypass-checks'], ['claude', '--skip-permissions'], ['claude', 'danger'], ['claude', '--x=danger']):
            with self.assertRaises(ProviderConfigError, msg=str(argv)):
                check_argv(argv)
        with self.assertRaises(ProviderConfigError):
            check_argv('claude --print')
        self.assertEqual(check_argv(['claude', '--print', '--tools', '']), ['claude', '--print', '--tools', ''])
        with self.assertRaises(ProviderConfigError):
            check_argv(['claude', '--print', '--tools', 'Bash'])
        self.assertEqual(check_argv(['claude', '--print', '--model', 'x', '-p']), ['claude', '--print', '--model', 'x', '-p'])

    def test_put_provider_unknown_program_refused(self):
        with mock.patch.dict(os.environ):
            os.environ.pop('JOBKIT_EXTRA_PROGRAMS', None)
            st, body, _ = self.req('PUT', '/api/provider', json.dumps({'argv': ['my-wrapper', 'x']}).encode(), J)
        self.assertEqual(st, 422)
        self.assertIn('SHORTLIST_EXTRA_PROGRAMS', body.decode() if isinstance(body, bytes) else str(body))
        self.assertFalse(provider.provider_path().exists())

    def test_put_provider_cannot_extend_the_allow_list(self):
        with mock.patch.dict(os.environ):
            os.environ.pop('JOBKIT_EXTRA_PROGRAMS', None)
            payload = {'argv': ['my-wrapper', 'x'], 'extra_programs': ['my-wrapper'],
                       'env': {'JOBKIT_EXTRA_PROGRAMS': 'my-wrapper'}}
            st, _, _ = self.req('PUT', '/api/provider', json.dumps(payload).encode(), J)
            self.assertEqual(st, 422)
            self.assertNotIn('JOBKIT_EXTRA_PROGRAMS', os.environ)
        self.assertFalse(provider.provider_path().exists())

    def test_put_provider_known_program_accepted(self):
        st, _, _ = self.req('PUT', '/api/provider', json.dumps({'argv': ['llm', '-m', 'x']}).encode(), J)
        self.assertEqual(st, 200)
        self.req('PUT', '/api/provider', b'{"kind": "off"}', J)

    def test_put_provider_keeps_empty_argv_entry(self):
        for argv in (['claude', '--print', '--tools', '', '--strict-mcp-config'], ['claude', '--print', '--tools=']):
            st, body, _ = self.req('PUT', '/api/provider', json.dumps({'argv': argv}).encode(), J)
            self.assertEqual(st, 200, body)
            with open(provider.provider_path(), encoding='utf-8') as f:
                self.assertEqual(json.load(f)['argv'], argv)
        st, _, _ = self.req('PUT', '/api/provider', json.dumps({'argv': ['claude', '--tools', ' ']}).encode(), J)
        self.assertEqual(st, 422)
        self.req('PUT', '/api/provider', b'{"kind": "off"}', J)

    def test_panel_keeps_empty_lines(self):
        js = open(os.path.join(os.path.dirname(__file__), '..', 'web', 'app.js'), encoding='utf-8').read()
        self.assertNotIn('.filter(Boolean)', js[js.index('provider-save') - 600:js.index('provider-save') + 400])
        self.assertIn('--tools=', js)

    def test_bad_numbers_give_config_error(self):
        for cfg in ({'timeout': 'abc'}, {'max_bytes': 'x'}, {'timeout': None}, {'max_bytes': -1}):
            provider.provider_path().write_text(json.dumps(dict({'kind': 'command', 'argv': ['claude']}, **cfg)), 'utf-8')
            with self.assertRaises(ProviderConfigError):
                provider.load()
            st, data, _ = self.req('GET', '/api/provider')
            self.assertEqual(st, 200)
            self.assertEqual(json.loads(data)['kind'], 'off')
        provider.provider_path().unlink()


def docx(xml, extra=0):
    b = io.BytesIO()
    with zipfile.ZipFile(b, 'w') as z:
        z.writestr('word/document.xml', xml)
        for i in range(extra):
            z.writestr('f%d.txt' % i, b'')
    return b.getvalue()


NS = extract._W[1:-1]
W = '<w:document xmlns:w="' + NS + '"><w:body><w:p><w:r><w:t>Hello</w:t></w:r></w:p></w:body></w:document>'
BOMB = '<?xml version="1.0"?><!DOCTYPE d [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;">]>' + W.replace('Hello', '&b;')


class ExtractTest(unittest.TestCase):
    def test_plain_docx_reads(self):
        self.assertIn('Hello', extract.parse_docx(docx('<?xml version="1.0" encoding="UTF-8"?>' + W)))

    def test_doctype_and_entity_refused_in_any_encoding(self):
        variants = [BOMB.encode('utf-8'), BOMB.lower().replace('doctype', 'DocType').encode('utf-8'),
                    ('\ufeff' + BOMB.replace('<?xml version="1.0"?>', '<?xml version="1.0" encoding="UTF-16"?>')).encode('utf-16'),
                    BOMB.encode('utf-16-le'), BOMB.encode('utf-16-be'), BOMB.encode('utf-32'),
                    BOMB.replace('<?xml version="1.0"?>', '<?xml version="1.0" encoding="UTF-16"?>').encode('utf-8')]
        for v in variants:
            with self.assertRaises(extract.ExtractError):
                extract.parse_docx(docx(v))

    def test_latin1_refused(self):
        with self.assertRaises(extract.ExtractError):
            extract.parse_docx(docx(('<?xml version="1.0" encoding="ISO-8859-1"?>' + W).encode('latin-1')))

    def test_entry_cap(self):
        with self.assertRaises(extract.ExtractError):
            extract.parse_docx(docx(W, extra=extract.MAX_ZIP_ENTRIES + 1))
        with self.assertRaises(extract.ExtractError):
            extract.extract_files([('x.zip', docx(W, extra=extract.MAX_ZIP_ENTRIES + 1))])

    def test_total_size_cap(self):
        old = extract.MAX_UNZIPPED
        extract.MAX_UNZIPPED = 1000
        try:
            b = io.BytesIO()
            with zipfile.ZipFile(b, 'w') as z:
                z.writestr('word/document.xml', W)
                z.writestr('big.bin', b'0' * 2000)
            with self.assertRaises(extract.ExtractError):
                extract.parse_docx(b.getvalue())
        finally:
            extract.MAX_UNZIPPED = old


class FakeResp:
    def __init__(self, body):
        self.body = body
    def read(self, n=-1):
        return self.body if n < 0 else self.body[:n]
    def __enter__(self):
        return self
    def __exit__(self, *a):
        return False


class SourceFetchTest(unittest.TestCase):
    def src(self, body):
        s = greenhouse.Greenhouse({'enabled': True, 'boards': ['acme']}, opener=lambda req, timeout=None: FakeResp(body),
                                  sleep=lambda x: None, clock=lambda: 1e9)
        base._last_call.clear()
        return s

    def test_response_cap(self):
        self.assertEqual(base.fetch_json(self.src(b'{"a": 1}'), 'https://api.example.com/x'), {'a': 1})
        big = b'{"a": "' + b'x' * (base.MAX_RESPONSE + 10) + b'"}'
        with self.assertRaises(ValueError):
            base.fetch_json(self.src(big), 'https://api.example.com/x')

    def test_redirect_handler(self):
        h = base._SameHostHttps()
        req = urllib.request.Request('https://api.example.com/a')
        for new in ('https://other.example.com/b', 'http://api.example.com/b', 'https://127.0.0.1/b'):
            with self.assertRaises(urllib.error.HTTPError, msg=new):
                h.redirect_request(req, io.BytesIO(), 302, 'Found', {}, new)
        self.assertIsNotNone(h.redirect_request(req, io.BytesIO(), 302, 'Found', {}, 'https://API.example.com/b'))

    def test_dot_boards_rejected(self):
        for b in ('.', '..'):
            ok, err = postings.put_source_settings([{'source': 'greenhouse', 'boards': [b], 'enabled': False}])
            self.assertFalse(ok, b)
        ok, _ = postings.put_source_settings([{'source': 'greenhouse', 'boards': ['acme-co'], 'enabled': False}])
        self.assertTrue(ok)
        self.assertIsNone(greenhouse.Greenhouse.parse_url('https://%s/../jobs/1' % greenhouse.Greenhouse.HOSTS[0]))


if __name__ == '__main__':
    unittest.main()
