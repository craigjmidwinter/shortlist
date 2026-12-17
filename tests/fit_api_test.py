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
DESC = ('Requirements\n- Strong Python skills\n- Experience with payments reporting\n- Experience with Rust services\n'
        '- Experience with Ansible\n')


def call(base, path, method='GET', body=None, token=True):
    headers = {'Content-Type': 'application/json'}
    if token:
        headers['X-Jobkit-Token'] = app.TOKEN
    data = json.dumps(body).encode() if body is not None else (b'{}' if method == 'POST' else None)
    req = urllib.request.Request(base + path, method=method, data=data, headers=headers)
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        return e.code, json.load(e)


class FitApiTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, {'JOBKIT_DATA': tmp.name})
        env.start()
        self.addCleanup(env.stop)
        self.data = Path(tmp.name)
        srv = ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (srv.shutdown(), srv.server_close()))
        self.base = 'http://127.0.0.1:%d' % srv.server_address[1]
        self.pid = None

    @property
    def url(self):
        return '/api/postings/%s/fit' % (self.pid or 'none')

    def load(self):
        (self.data / 'profile.json').write_text(PROFILE, 'utf-8')
        sp, _ = postings.add(Posting('paste', 'fit-1', 'Q Co', 'Engineer', 'https://example.com/q', 'Springfield', DESC, '2026-01-01'), 'paste')
        self.pid = sp.id

    def test_token_required_on_all_three(self):
        self.load()
        for method, path in (('GET', self.url), ('POST', self.url + '/answer'), ('POST', self.url + '/confirm')):
            self.assertEqual(call(self.base, path, method, {'row_id': 'x'}, token=False)[0], 401, path)
        self.assertFalse((self.data / 'fit.json').exists())

    def test_missing_profile_posting_and_bad_input(self):
        self.assertEqual(call(self.base, self.url)[0], 409)
        self.load()
        self.assertEqual(call(self.base, '/api/postings/nope/fit')[0], 404)
        self.assertEqual(call(self.base, self.url + '/answer', 'POST', {})[0], 422)
        self.assertEqual(call(self.base, self.url + '/answer', 'POST', {'row_id': 'zzz', 'answer': 'no'})[0], 409)
        self.assertEqual(call(self.base, self.url + '/confirm', 'POST', {'row_id': 'zzz'})[0], 409)

    def test_get_derives_rows_and_dismissal(self):
        self.load()
        st, v = call(self.base, self.url)
        self.assertEqual(st, 200)
        by = {r['requirement']: r['status'] for r in v['rows']}
        self.assertEqual(by['Strong Python skills'], 'evidenced')
        self.assertEqual(by['Experience with Ansible'], 'absent')
        self.assertTrue(v['dismissal']['signal'])
        self.assertEqual(len(v['questions']), 2)
        self.assertFalse((self.data / 'fit.json').exists())   # a read stores nothing

    def test_answer_then_confirm_flow(self):
        self.load()
        _, v = call(self.base, self.url)
        q = next(x for x in v['questions'] if 'Rust' in x['requirement'])
        st, v = call(self.base, self.url + '/answer', 'POST', {'row_id': q['row_id'], 'answer': 'yes', 'evidence': ''})
        self.assertEqual(st, 422)
        st, v = call(self.base, self.url + '/answer', 'POST', {'row_id': q['row_id'], 'answer': 'yes', 'evidence': 'Ran a Rust service for reports at Example Corp in 2022, used by 40 people.'})
        self.assertEqual(st, 200)
        self.assertEqual(len(v['proposals']), 1)
        disk = (self.data / 'profile.json').read_text('utf-8')
        st, v2 = call(self.base, self.url)       # still unchanged after a re-read
        self.assertEqual((self.data / 'profile.json').read_text('utf-8'), disk)
        self.assertEqual(len(v2['proposals']), 1)
        st, v = call(self.base, self.url + '/confirm', 'POST', {'row_id': q['row_id'], 'skill': 'Rust'})   # typed by the person
        self.assertEqual(st, 200)
        self.assertEqual(len(v['added']), 2)
        saved = json.loads((self.data / 'profile.json').read_text('utf-8'))
        self.assertIn('Rust', [s['name'] for s in saved['skills']])
        self.assertIn('Ran a Rust service for reports at Example Corp in 2022, used by 40 people.', [b['text'] for r in saved['roles'] for b in r['bullets']])
        self.assertEqual(v['proposals'], [])
        row = next(r for r in v['rows'] if 'Rust' in r['requirement'])
        self.assertEqual(row['status'], 'evidenced')     # derived again from the grown profile
        self.assertEqual(call(self.base, self.url + '/confirm', 'POST', {'row_id': q['row_id']})[0], 409)

    def test_persistence_across_requests_and_cap(self):
        self.load()
        _, v = call(self.base, self.url)
        call(self.base, self.url + '/answer', 'POST', {'row_id': v['questions'][0]['row_id'], 'answer': 'no'})
        saved = json.loads((self.data / 'fit.json').read_text('utf-8'))
        self.assertEqual(saved['postings'][self.pid]['asks'][v['questions'][0]['row_id']], 1)
        _, v = call(self.base, self.url)
        self.assertEqual(len(v['questions']), 1)
        self.assertLessEqual(len(v['questions']), v['max_questions'])
        self.assertEqual(v['max_asks'], 2)


if __name__ == '__main__':
    unittest.main()
