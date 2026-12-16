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

ROOT = Path(__file__).resolve().parent.parent
PROFILE = (ROOT / 'fixtures' / 'robin-profile.json').read_text('utf-8')
FIXTURES = [json.loads(p.read_text('utf-8')) for p in sorted((ROOT / 'tests' / 'fixtures' / 'postings').glob('*.json'))]
ORDER = ['Example Corp', 'Sample Labs', 'Acme Co']  # fixed rank order for Robin


def serve():
    srv = ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, 'http://127.0.0.1:%d' % srv.server_address[1]


def call(base, path, method='GET'):
    req = urllib.request.Request(base + path, method=method, data=b'' if method == 'POST' else None, headers={'Content-Type': 'application/json', 'X-Jobkit-Token': app.TOKEN})
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        return e.code, json.load(e)


class PicksApiTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, {'JOBKIT_DATA': tmp.name})
        env.start()
        self.addCleanup(env.stop)
        self.data = Path(tmp.name)
        self.servers = []

    def start(self):
        srv, base = serve()
        self.servers.append(srv)
        return base

    def tearDown(self):
        for s in self.servers:
            s.shutdown()
            s.server_close()

    def load(self):
        (self.data / 'profile.json').write_text(PROFILE, 'utf-8')
        for f in FIXTURES:
            postings.add(Posting(f['source'], f['id'], f['company'], f['title'], f['url'], f['location'],
                                 f['description'], f['posted_at']), 'paste')

    def test_no_profile_is_409_and_unknown_id_404(self):
        base = self.start()
        self.assertEqual(call(base, '/api/picks')[0], 409)
        self.load()
        self.assertEqual(call(base, '/api/picks/nope/pick', 'POST')[0], 404)
        self.assertEqual(call(base, '/api/picks/nope/bogus', 'POST')[0], 404)

    def test_rank_pick_skip_and_restart(self):
        self.load()
        base = self.start()
        st, body = call(base, '/api/picks')
        self.assertEqual(st, 200)
        rows = body['picks']
        self.assertEqual([r['company'] for r in rows], ORDER)
        for r in rows:
            for k in ('score', 'reasons', 'matched', 'missing', 'state', 'title', 'posting_id'):
                self.assertIn(k, r)
            self.assertEqual(r['state'], 'new')
        self.assertTrue(any(r['matched'] and r['matched'][0]['items'][0]['label'] for r in rows))
        a, b = rows[0]['posting_id'], rows[2]['posting_id']
        self.assertEqual(call(base, '/api/picks/%s/pick' % a, 'POST')[1]['state'], 'picked')
        self.assertEqual(call(base, '/api/picks/%s/skip' % b, 'POST')[1]['state'], 'skipped')

        base2 = self.start()  # a second server instance on the same data dir
        rows2 = call(base2, '/api/picks')[1]['picks']
        self.assertEqual([r['company'] for r in rows2], ORDER[:2])
        self.assertEqual(rows2[0]['state'], 'picked')
        allr = call(base2, '/api/picks?include_skipped=1')[1]['picks']
        self.assertEqual([r['state'] for r in allr], ['picked', 'new', 'skipped'])
        call(base2, '/api/picks/%s/unskip' % b, 'POST')
        self.assertEqual(len(call(self.start(), '/api/picks')[1]['picks']), 3)

    def test_rows_carry_the_facts_the_filters_read_and_keep_the_order(self):
        self.load()
        rows = call(self.start(), '/api/picks')[1]['picks']
        self.assertEqual([r['company'] for r in rows], ORDER)
        by = {r['company']: r for r in rows}
        ex = by['Example Corp']
        self.assertEqual(ex['work_mode'], {'mode': 'hybrid', 'local': True, 'label': 'hybrid · Springfield'})
        self.assertEqual((ex['source'], ex['posted_at'], ex['role_family']), ('fixture', '2026-12-01', 'software'))
        for r in rows:
            self.assertIn(r['work_mode']['mode'], ('remote', 'hybrid', 'onsite', 'unknown'))
            self.assertRegex(r['added_at'], r'^\d{4}-\d\d-\d\dT')
            self.assertNotIn('description', r)


if __name__ == '__main__':
    unittest.main()
