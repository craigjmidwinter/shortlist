"""Tailor, draft, export and provider routes, offline: a fake command provider (python -c) and Robin fixtures."""
try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import http.client, json, os, shutil, socket, sys, tempfile, threading, unittest, urllib.request, urllib.error
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from core import ats_check, postings, render_resume
from server import app
from sources.base import Posting

PROFILE = (ROOT / 'fixtures' / 'robin-profile.json').read_text('utf-8')
REPLY = {
    'summary': {'text': 'Software engineer with over a decade of experience building small, reliable web services and the tools around them.', 'cites': ['role-1']},
    'bullets': [
        {'text': 'Cut nightly build time from 40 minutes to 12 by caching dependencies.', 'cites': ['role-1-b1']},
        {'text': 'Wrote the on-call guide used by the engineering group.', 'cites': ['role-1-b3']},
        {'text': 'Reduced support tickets by a third by adding clear error messages to the intake form.', 'cites': ['role-2-b2']},
        {'text': 'Led a team of 50 engineers across nine offices.', 'cites': ['role-1-b1']}],
    'skills': ['skill-python', 'skill-sql', 'skill-testing'], 'education': ['edu-1'],
    'cover': [[{'text': 'I build reliable services in Python.', 'cites': ['skill-python', 'role-1']}]]}


def fake_argv(reply=REPLY):
    import tempfile
    path = os.path.join(tempfile.mkdtemp(), 'fake_cli.py')
    with open(path, 'w', encoding='utf-8') as f:
        f.write('import sys; sys.stdin.read(); print(%r)\n' % json.dumps(reply))
    return [sys.executable, path]


def serve():
    srv = ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def call(srv, path, method='GET', body=None):
    data = None if body is None else json.dumps(body).encode()
    headers = {'Content-Type': 'application/json', 'X-Jobkit-Token': app.TOKEN}
    if method == 'PUT' and path == '/api/profile':   # like the Profile screen: the revision of the profile it loaded
        st, _b, h = call(srv, '/api/profile')
        headers['X-Profile-Revision'] = (h.get('X-Profile-Revision') if st == 200 else '') or ''
    req = urllib.request.Request('http://127.0.0.1:%d%s' % (srv.server_address[1], path), method=method, data=data if data is not None else (b'' if method == 'POST' else None), headers=headers)
    try:
        with urllib.request.urlopen(req) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if r.headers.get_content_type() == 'application/json' else raw), r.headers
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read()), e.headers
        finally:
            e.close()


class ServerTailorTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, {'JOBKIT_DATA': tmp.name, 'JOBKIT_EXTRA_PROGRAMS': sys.executable + ',no-such-program-xyz'})
        env.start()
        self.addCleanup(env.stop)
        self.data = Path(tmp.name)
        (self.data / 'profile.json').write_text(PROFILE, 'utf-8')
        self.pid = postings.add(Posting('fixture', 'p1', 'Acme Widgets', 'Backend Engineer', '', 'Springfield',
                                        'Requirements\n- Python services\n- automated testing\n- build time and on-call guides',
                                        '2026-12-01'), 'paste')[0].id
        self.srv = serve()
        self.addCleanup(self.srv.shutdown)

    def set_provider(self, argv=None):
        return call(self.srv, '/api/provider', 'PUT', {'argv': argv or fake_argv()})

    def tailor(self):
        return call(self.srv, '/api/postings/%s/tailor' % self.pid, 'POST')

    def test_provider_status_and_refusal(self):
        self.assertEqual(call(self.srv, '/api/provider')[1]['kind'], 'off')
        st, body, _ = call(self.srv, '/api/provider', 'PUT', {'argv': ['claude', '--dangerously-skip-permissions']})
        self.assertEqual(st, 422)
        self.assertIn('remove it', body['error'])
        self.assertEqual(call(self.srv, '/api/provider')[1]['kind'], 'off')
        self.assertEqual(call(self.srv, '/api/provider', 'PUT', {'argv': 'one string'})[0], 422)
        self.assertEqual(call(self.srv, '/api/provider', 'PUT', {'kind': 'api', 'api_key': 'x'})[0], 422)
        self.assertEqual(self.set_provider()[0], 200)
        self.assertEqual(call(self.srv, '/api/provider')[1]['kind'], 'command')
        self.assertEqual(call(self.srv, '/api/provider', 'PUT', {'kind': 'off'})[1]['kind'], 'off')

    def test_api_status_never_returns_key(self):
        call(self.srv, '/api/provider', 'PUT', {'kind': 'api', 'api': 'openai', 'base_url': 'http://localhost:1', 'model': 'm'})
        with patch.dict(os.environ, {'OPENAI_API_KEY': 'sk-secret-value'}):
            st, body, _ = call(self.srv, '/api/provider')
        self.assertEqual(body['kind'], 'api')
        self.assertNotIn('sk-secret-value', json.dumps(body))
        self.assertNotIn('sk-secret-value', (self.data / 'provider.json').read_text('utf-8'))

    def test_no_provider_is_409_and_opens_no_socket(self):
        real, opened = socket.create_connection, []
        port = self.srv.server_address[1]

        def spy(address, *a, **k):
            if address != ('127.0.0.1', port):  # the test's own call to the app is the only socket allowed
                opened.append(address)
            return real(address, *a, **k)
        with patch('socket.create_connection', side_effect=spy):
            st, body, _ = self.tailor()
        self.assertEqual(opened, [])
        self.assertEqual(st, 409)
        self.assertEqual(body['error'], 'No provider is set')
        self.assertIn('hint', body)

    def test_refused_flag_command_in_file_is_409_not_run(self):
        (self.data / 'provider.json').write_text(json.dumps({'kind': 'command', 'argv': ['claude', '--yolo']}), 'utf-8')
        self.assertEqual(self.tailor()[0], 409)

    def test_tailor_traces_and_lists_rejected(self):
        self.set_provider()
        st, d, _ = self.tailor()
        self.assertEqual(st, 200, d)
        texts = [b['text'] for r in d['roles'] for b in r['bullets']]
        self.assertIn('Cut nightly build time from 40 minutes to 12 by caching dependencies.', texts)
        self.assertNotIn('Led a team of 50 engineers across nine offices.', texts)
        self.assertTrue(any('50' in r['text'] for r in d['rejected']))
        for r in d['roles']:
            for b in r['bullets']:
                self.assertTrue(b['cites'])
        self.assertIn('role-1', d['labels'])
        st, d2, _ = call(self.srv, '/api/drafts/%s' % self.pid)
        self.assertEqual(st, 200)
        self.assertEqual(d2['rejected'], d['rejected'])
        self.assertEqual(call(self.srv, '/api/drafts/nope')[0], 404)

    def test_command_that_does_not_exist_is_a_plain_error(self):
        self.set_provider(['no-such-program-xyz'])
        st, body, _ = self.tailor()
        self.assertEqual(st, 502)
        self.assertTrue(body['error'])

    def test_edit_keeps_cites_and_refuses_bad_ones(self):
        self.set_provider()
        d = self.tailor()[1]
        role = next(r for r in d['roles'] if any(b['text'].startswith('Cut nightly') for b in r['bullets']))
        good = json.loads(json.dumps(d))
        g = next(r for r in good['roles'] if r['role_id'] == role['role_id'])
        idx = next(i for i, b in enumerate(g['bullets']) if b['text'].startswith('Cut nightly'))
        g['bullets'][idx]['text'] = g['bullets'][idx]['text'].replace('Cut', 'Reduced')
        st, body, _ = call(self.srv, '/api/drafts/%s' % self.pid, 'PUT', good)
        self.assertEqual(st, 200, body)
        self.assertIn('Reduced', json.dumps(call(self.srv, '/api/drafts/%s' % self.pid)[1]))
        bad = json.loads(json.dumps(good))
        next(r for r in bad['roles'] if r['role_id'] == role['role_id'])['bullets'][idx]['cites'] = ['role-9-b9']
        st, body, _ = call(self.srv, '/api/drafts/%s' % self.pid, 'PUT', bad)
        self.assertEqual(st, 422)
        self.assertIn('role-9-b9', body['error'])
        self.assertIn('Reduced', body['error'])
        inv = json.loads(json.dumps(good))
        next(r for r in inv['roles'] if r['role_id'] == role['role_id'])['bullets'][idx]['text'] = 'Saved the company 900 dollars with Kubernetes.'
        st, body, _ = call(self.srv, '/api/drafts/%s' % self.pid, 'PUT', inv)
        self.assertEqual(st, 422)
        self.assertIn('Saved the company', body['error'])
        # a client cannot rewrite the rejected list
        good['rejected'] = []
        call(self.srv, '/api/drafts/%s' % self.pid, 'PUT', good)
        self.assertTrue(call(self.srv, '/api/drafts/%s' % self.pid)[1]['rejected'])

    def test_out_path_traversal_rejected(self):
        (self.data / 'out').mkdir()
        (self.data / 'out' / 'Robin Example Resume.pdf').write_bytes(b'%PDF-1.4 x')
        port = self.srv.server_address[1]
        for p in ('/api/out/..%2fprofile.json', '/api/out/%2e%2e/profile.json', '/api/out/../profile.json',
                  '/api/out/a%5c..%5cprofile.json', '/api/out/profile.json', '/api/out/'):
            c = http.client.HTTPConnection('127.0.0.1', port)
            c.request('GET', p, headers={'X-Jobkit-Token': app.TOKEN})
            r = c.getresponse()
            body = r.read()
            c.close()
            self.assertEqual(r.status, 404, p)
            self.assertNotIn(b'Robin', body.replace(b'Robin Example Resume', b''))
        st, body, h = call(self.srv, '/api/out/Robin%20Example%20Resume.pdf')
        self.assertEqual((st, h.get_content_type()), (200, 'application/pdf'))

    def _export_checks(self, path):
        st, body, _ = call(self.srv, path, 'POST')
        self.assertEqual(st, 200, body)
        # one file per posting: out/<posting folder>/<name>, so another posting's export never replaces it
        self.assertEqual(body['file'], self.pid + '/Robin Example Resume.pdf')
        self.assertEqual(body['name'], 'Robin Example Resume.pdf')
        self.assertTrue((self.data / 'out' / self.pid / 'Robin Example Resume.pdf').stat().st_size > 1000)
        st, pdf, h = call(self.srv, body['url'])
        self.assertTrue(pdf.startswith(b'%PDF'))
        # the ATS check reads the PDF back with pdftotext, the reader core/ats_check.py prefers, and finds nothing wrong
        self.assertEqual(ats_check.extractor(), 'pdftotext')
        self.assertTrue(body['ats']['ran'], body['ats'])
        self.assertEqual(body['ats']['warnings'], [], body['ats'])
        self.assertTrue(any('name extracts first' in l for l in body['ats']['lines']))

    @unittest.skipUnless(render_resume.find_browser(), 'No Chrome or Edge found (set CHROME_BIN); PDF export needs one.')
    @unittest.skipUnless(shutil.which('pdftotext'), 'pdftotext (poppler) is not installed, so the ATS check cannot read the PDF back.')
    def test_export_tailored_and_untailored(self):
        self.set_provider()
        self.tailor()
        self._export_checks('/api/drafts/%s/export' % self.pid)
        (self.data / 'out' / self.pid / 'Robin Example Resume.pdf').unlink()
        self._export_checks('/api/postings/%s/export-untailored' % self.pid)

    def test_export_without_draft_is_404(self):
        self.assertEqual(call(self.srv, '/api/drafts/%s/export' % self.pid, 'POST')[0], 404)


if __name__ == '__main__':
    unittest.main()
