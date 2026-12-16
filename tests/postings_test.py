try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import http.client, json, os, shutil, socket, tempfile, threading, unittest
from unittest import mock
from http.server import ThreadingHTTPServer
from core import appinfo, postings
from server import app
from sources import base

FIX = os.path.join(os.path.dirname(__file__), 'fixtures', 'sources')
URLS = json.load(open(os.path.join(FIX, 'urls.json'), encoding='utf-8'))


class FakeOpener:
    def __init__(self, name):
        self.body = open(os.path.join(FIX, name + '.json'), 'rb').read()
        self.reqs = []

    def __call__(self, req, timeout=None):
        self.reqs.append(req)
        body = self.body

        class R:
            def read(s, n=-1): return body
            def __enter__(s): return s
            def __exit__(s, *a): return False
        return R()


def refuse(*a, **k):
    raise AssertionError('network used')


class PostingsTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self._old = os.environ.get('JOBKIT_DATA')
        os.environ['JOBKIT_DATA'] = self.dir
        base._last_call.clear()

    def tearDown(self):
        if self._old is None:
            os.environ.pop('JOBKIT_DATA', None)
        else:
            os.environ['JOBKIT_DATA'] = self._old
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_paste_text(self):
        p = postings.add_from_text('\n\n  Robin Example hiring: Data Analyst \nWork with SQL.')
        self.assertEqual(p.title, 'Robin Example hiring: Data Analyst')
        self.assertEqual((p.company, p.url, p.location), ('', '', ''))
        self.assertEqual((p.origin, p.status, p.source), ('paste', 'new', 'paste'))
        self.assertTrue(p.id and p.added_at)
        q = postings.add_from_text('Some text', title='Given', company='Example Co')
        self.assertEqual((q.title, q.company), ('Given', 'Example Co'))
        self.assertEqual(len(postings.load_all()), 2)
        with self.assertRaises(ValueError):
            postings.add_from_text('   ')

    def test_dedupe_by_content(self):
        a = postings.add_from_text('Same   text\nhere')
        b = postings.add_from_text('same text here')
        self.assertEqual(a.id, b.id)
        self.assertEqual(len(postings.load_all()), 1)

    def test_url_fixtures_become_postings(self):
        for name, fix, origin_src in (('greenhouse', 'greenhouse_job', 'greenhouse'), ('lever', 'lever_job', 'lever'),
                                      ('ashby', 'ashby', 'ashby')):
            op = FakeOpener(fix)
            with mock.patch('socket.create_connection', refuse):
                r = postings.add_from_url(URLS[name], opener=op)
            self.assertTrue(r.ok, name)
            self.assertEqual((r.posting.source, r.posting.origin, r.posting.status), (origin_src, 'url', 'new'))
            self.assertEqual(r.posting.company, 'examplecorp')
            self.assertTrue(r.posting.title and r.posting.description)
            self.assertEqual(len(op.reqs), 1)
            q = op.reqs[0]
            self.assertEqual(q.get_method(), 'GET')
            self.assertEqual(q.get_header('User-agent'), appinfo.user_agent())
        self.assertEqual(len(postings.load_all()), 3)
        again = postings.add_from_url(URLS['greenhouse'], opener=FakeOpener('greenhouse_job'))
        self.assertTrue(again.duplicate)
        self.assertEqual(len(postings.load_all()), 3)

    def test_ashby_unknown_id_and_terms(self):
        r = postings.add_from_url(URLS['ashby'][:-1] + '9', opener=FakeOpener('ashby'))
        self.assertFalse(r.ok)
        self.assertEqual(postings.Ashby({}).terms().date_checked, 'unverified')
        self.assertFalse(postings.Ashby({}).enabled)

    def test_linkedin_and_other_hosts_make_no_request(self):
        op = FakeOpener('ashby')
        with mock.patch('socket.create_connection', refuse), mock.patch('urllib.request.urlopen', refuse):
            for key in ('linkedin', 'other'):
                r = postings.add_from_url(URLS[key], opener=op)
                self.assertFalse(r.ok)
                self.assertIn('Paste the text instead', r.message)
            r = postings.add_from_url('not a url', opener=op)
            self.assertFalse(r.ok)
        self.assertEqual(op.reqs, [])
        self.assertEqual(postings.load_all(), [])

    def test_disabled_source_makes_zero_calls(self):
        os.makedirs(self.dir, exist_ok=True)
        json.dump({'greenhouse': {'enabled': False, 'boards': ['examplecorp']}},
                  open(os.path.join(self.dir, 'sources.json'), 'w'))
        op = FakeOpener('greenhouse')
        with mock.patch('socket.create_connection', refuse):
            report = postings.refresh(opener=op)
        self.assertEqual(op.reqs, [])
        self.assertTrue(all(not r['ran'] for r in report))

    def test_refresh_enabled_adds_and_dedupes(self):
        postings.put_source_settings([{'source': 'greenhouse', 'boards': ['examplecorp'], 'enabled': True}])
        op = FakeOpener('greenhouse')
        report = postings.refresh(opener=op, sleep=lambda x: None)
        self.assertEqual([r['added'] for r in report if r['source'] == 'greenhouse'], [2])
        self.assertEqual(len(op.reqs), 1)
        base._last_call.clear()
        report = postings.refresh(opener=op, sleep=lambda x: None)
        self.assertEqual([r['added'] for r in report if r['source'] == 'greenhouse'], [0])
        self.assertTrue(all(p.origin == 'source:greenhouse' for p in postings.load_all()))

    def test_settings_validation(self):
        ok, _ = postings.put_source_settings([{'source': 'lever', 'boards': [' examplecorp ', 'examplecorp'], 'enabled': True}])
        self.assertTrue(ok)
        s = {x['source']: x for x in postings.get_source_settings()}
        self.assertEqual(s['lever'], {'source': 'lever', 'boards': ['examplecorp'], 'enabled': True})
        self.assertFalse(s['ashby']['enabled'])
        self.assertFalse(postings.put_source_settings([{'source': 'nope', 'boards': []}])[0])
        self.assertFalse(postings.put_source_settings([{'source': 'lever', 'boards': ['a/b'], 'enabled': True}])[0])
        self.assertFalse(postings.put_source_settings([{'source': 'lever', 'boards': [], 'enabled': 'yes'}])[0])

    def test_routes(self):
        srv = ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        port = srv.server_address[1]

        def call(method, path, obj=None):
            c = http.client.HTTPConnection('127.0.0.1', port)
            c.request(method, path, json.dumps(obj) if obj is not None else None, {'Content-Type': 'application/json', 'X-Jobkit-Token': app.TOKEN})
            r = c.getresponse()
            return r.status, json.loads(r.read())
        try:
            st, b = call('POST', '/api/postings/paste', {'text': 'Analyst role\nSQL.'})
            self.assertEqual((st, b['ok'], b['posting']['title']), (200, True, 'Analyst role'))
            st, b = call('POST', '/api/postings/paste', {'text': ''})
            self.assertEqual(st, 422)
            st, b = call('POST', '/api/postings/url', {'url': URLS['linkedin']})
            self.assertEqual((st, b['ok']), (200, False))
            self.assertIn('Paste the text instead', b['message'])
            st, b = call('GET', '/api/postings')
            self.assertEqual((st, len(b)), (200, 1))
            st, b = call('PUT', '/api/settings/sources', [{'source': 'lever', 'boards': ['examplecorp'], 'enabled': False}])
            self.assertEqual(st, 200)
            st, b = call('GET', '/api/settings/sources')
            self.assertEqual({x['source'] for x in b}, {'greenhouse', 'lever', 'ashby'})
            st, b = call('PUT', '/api/settings/sources', {'bad': 1})
            self.assertEqual(st, 422)
            st, b = call('POST', '/api/sources/refresh')
            self.assertEqual(st, 200)
            self.assertTrue(all(not r['ran'] for r in b['sources']))
        finally:
            srv.shutdown()


if __name__ == '__main__':
    unittest.main()
