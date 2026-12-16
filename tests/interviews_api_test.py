try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import os, tempfile, unittest
from unittest.mock import patch

from core import postings
from sources.base import Posting
from tests.track_api_test import serve, call


class InterviewsApiTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, {'JOBKIT_DATA': tmp.name})
        env.start()
        self.addCleanup(env.stop)
        self.pid = postings.add(Posting('paste', 'a', 'Example Corp', 'Engineer', '', '', 'Build things', ''), 'paste')[0].id
        srv, self.base = serve()
        self.addCleanup(lambda: (srv.shutdown(), srv.server_close()))

    def test_token_required(self):
        for path, method, body in (('/api/interviews', 'GET', None),
                                   ('/api/postings/%s/interviews' % self.pid, 'POST', {'kind': 'other', 'scheduled_on': '2026-12-15'}),
                                   ('/api/interviews/iv-x', 'POST', {}), ('/api/interviews/iv-x/delete', 'POST', {})):
            self.assertEqual(call(self.base, path, method, body, token=False)[0], 401, path)
        self.assertEqual(call(self.base, '/api/interviews')[1], {'interviews': []})

    def test_flow(self):
        add = '/api/postings/%s/interviews' % self.pid
        st, b = call(self.base, add, 'POST', {'kind': 'technical', 'scheduled_on': '2099-01-02', 'with': 'Robin Example', 'prep': 'Review'})
        self.assertEqual(st, 200)
        rid = b['round']['id']
        self.assertTrue(b['round']['upcoming'])
        self.assertIsNone(b['suggested_status'])
        call(self.base, '/api/applications/%s/status' % self.pid, 'POST', {'status': 'applied'})
        st, b2 = call(self.base, add, 'POST', {'kind': 'onsite', 'scheduled_on': '2020-01-01'})
        self.assertEqual(b2['suggested_status'], 'interviewing')
        self.assertTrue(b2['round']['overdue_debrief'])
        st, e = call(self.base, '/api/interviews/' + rid, 'POST', {'outcome': 'passed', 'debrief': 'Fine', 'questions': ['Why?']})
        self.assertEqual((st, e['round']['outcome']), (200, 'passed'))
        st, lst = call(self.base, '/api/interviews')
        self.assertEqual([x['scheduled_on'] for x in lst['interviews']], ['2020-01-01', '2099-01-02'])
        self.assertEqual(lst['interviews'][0]['company'], 'Example Corp')
        self.assertEqual(call(self.base, '/api/applications')[1]['applications'][0]['stored_status'], 'applied')
        self.assertEqual(call(self.base, '/api/interviews/%s/delete' % rid, 'POST', {})[0], 200)
        self.assertEqual(len(call(self.base, '/api/interviews')[1]['interviews']), 1)

    def test_errors(self):
        add = '/api/postings/%s/interviews' % self.pid
        self.assertEqual(call(self.base, '/api/postings/nope/interviews', 'POST', {'kind': 'other', 'scheduled_on': '2026-12-15'})[0], 404)
        st, b = call(self.base, add, 'POST', {'kind': 'chat', 'scheduled_on': '2026-12-15'})
        self.assertEqual(st, 422)
        self.assertIn('kind', b['error'])
        self.assertEqual(call(self.base, '/api/interviews/iv-nope', 'POST', {'outcome': 'passed'})[0], 404)
        self.assertEqual(call(self.base, '/api/interviews/iv-nope/delete', 'POST', {})[0], 404)
        self.assertEqual(call(self.base, add, 'POST', ['x'])[0], 400)

    def test_persistence_across_servers(self):
        call(self.base, '/api/postings/%s/interviews' % self.pid, 'POST', {'kind': 'other', 'scheduled_on': '2026-12-15'})
        srv, base2 = serve()
        self.addCleanup(lambda: (srv.shutdown(), srv.server_close()))
        self.assertEqual(len(call(base2, '/api/interviews')[1]['interviews']), 1)


if __name__ == '__main__':
    unittest.main()
