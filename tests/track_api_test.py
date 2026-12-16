try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import json, os, tempfile, threading, unittest, urllib.request, urllib.error
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from core import postings
from server import app
from sources.base import Posting


def serve():
    srv = ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, 'http://127.0.0.1:%d' % srv.server_address[1]


def call(base, path, method='GET', body=None, token=True):
    h = {'Content-Type': 'application/json'}
    if token:
        h['X-Jobkit-Token'] = app.TOKEN
    data = json.dumps(body).encode() if body is not None else (b'' if method == 'POST' else None)
    req = urllib.request.Request(base + path, method=method, data=data, headers=h)
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        return e.code, json.load(e)


class TrackApiTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, {'JOBKIT_DATA': tmp.name})
        env.start()
        self.addCleanup(env.stop)
        self.pid = postings.add(Posting('paste', 'a', 'Example Corp', 'Engineer', '', '', 'Build things', ''), 'paste')[0].id
        self.servers = []

    def start(self):
        srv, base = serve()
        self.servers.append(srv)
        return base

    def tearDown(self):
        for s in self.servers:
            s.shutdown()
            s.server_close()

    def test_token_required(self):
        base = self.start()
        self.assertEqual(call(base, '/api/applications', token=False)[0], 401)
        self.assertEqual(call(base, '/api/applications/%s/status' % self.pid, 'POST', {'status': 'applied'}, token=False)[0], 401)
        self.assertEqual(call(base, '/api/applications')[1]['applications'], [])

    def test_flow_and_restart(self):
        base = self.start()
        p = '/api/applications/%s/' % self.pid
        st, b = call(base, p + 'status', 'POST', {'status': 'applied', 'applied_on': '2026-12-09', 'note': 'by hand',
                                                  'resume': 'Robin Example Resume.pdf', 'cover': 'Robin Example Cover.pdf'})
        self.assertEqual((st, b['status']), (200, 'applied'))
        self.assertEqual(call(base, p + 'note', 'POST', {'notes': 'recruiter is Sam'})[0], 200)
        self.assertEqual(call(base, p + 'follow-up', 'POST', {'follow_up_on': '2020-01-01'})[0], 200)
        base2 = self.start()  # a second instance on the same data dir
        row = call(base2, '/api/applications')[1]['applications'][0]
        self.assertEqual((row['title'], row['company'], row['status']), ('Engineer', 'Example Corp', 'applied'))
        self.assertEqual((row['applied_on'], row['notes'], row['resume']), ('2026-12-09', 'recruiter is Sam', 'Robin Example Resume.pdf'))
        self.assertTrue(row['follow_up_due'])
        self.assertFalse(row['archived'])
        self.assertEqual(len(row['history']), 2)
        self.assertIn('days_since_change', row)

    def test_errors(self):
        base = self.start()
        self.assertEqual(call(base, '/api/applications/nope/status', 'POST', {'status': 'applied'})[0], 404)
        st, b = call(base, '/api/applications/%s/status' % self.pid, 'POST', {'status': 'hired'})
        self.assertEqual(st, 422)
        self.assertIn('status must be one of', b['error'])
        self.assertEqual(call(base, '/api/applications/%s/note' % self.pid, 'POST', {'notes': 'x'})[0], 404)
        self.assertEqual(call(base, '/api/applications/%s/bogus' % self.pid, 'POST', {})[0], 404)


if __name__ == '__main__':
    unittest.main()
