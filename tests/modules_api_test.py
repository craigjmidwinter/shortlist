try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import json, os, tempfile, unittest
from unittest.mock import patch

from core import modules
from tests.track_api_test import serve, call


class ModulesApiTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, {'JOBKIT_DATA': tmp.name})
        env.start()
        self.addCleanup(env.stop)
        srv, self.base = serve()
        self.addCleanup(lambda: (srv.shutdown(), srv.server_close()))

    def listing(self):
        return {m['id']: m for m in call(self.base, '/api/modules')[1]['modules']}

    def test_token_required(self):
        for path, method in (('/api/modules', 'GET'), ('/api/modules/mail-triage/confirm-text', 'POST'),
                             ('/api/modules/mail-triage/enable', 'POST'), ('/api/modules/mail-triage/disable', 'POST')):
            self.assertEqual(call(self.base, path, method, {} if method == 'POST' else None, token=False)[0], 401, path)
        self.assertFalse(modules.path().exists())

    def test_default_list_all_off(self):
        lst = self.listing()
        self.assertEqual(set(lst), {'mail-triage', 'scraper-indeed', 'interview-prep'})
        for m in lst.values():
            self.assertFalse(m['enabled'])
            self.assertTrue(m['description'] and m['risk'] and m['title'])

    def test_enable_refused_without_nonce(self):
        base = '/api/modules/mail-triage/'
        for body in ({}, {'understood': True}, {'nonce': 'bogus', 'understood': True}):
            st, b = call(self.base, base + 'enable', 'POST', body)
            self.assertEqual(st, 422, body)
            self.assertIn('error', b)
        self.assertFalse(self.listing()['mail-triage']['enabled'])

    def test_enable_needs_tick_and_nonce_is_single_use(self):
        base = '/api/modules/mail-triage/'
        st, c = call(self.base, base + 'confirm-text', 'POST', {})
        self.assertEqual(st, 200)
        self.assertTrue(c['text'] and c['nonce'])
        self.assertEqual(call(self.base, base + 'enable', 'POST', {'nonce': c['nonce']})[0], 422)  # no tick
        st, c = call(self.base, base + 'confirm-text', 'POST', {})
        self.assertEqual(call(self.base, base + 'enable', 'POST', {'nonce': c['nonce'], 'understood': True})[0], 200)
        self.assertTrue(self.listing()['mail-triage']['enabled'])
        call(self.base, base + 'disable', 'POST', {})
        self.assertEqual(call(self.base, base + 'enable', 'POST', {'nonce': c['nonce'], 'understood': True})[0], 422)  # replay
        self.assertFalse(self.listing()['mail-triage']['enabled'])

    def test_nonce_for_another_module_refused(self):
        st, c = call(self.base, '/api/modules/mail-triage/confirm-text', 'POST', {})
        st, b = call(self.base, '/api/modules/scraper-indeed/enable', 'POST', {'nonce': c['nonce'], 'understood': True})
        self.assertEqual(st, 422)
        self.assertFalse(self.listing()['scraper-indeed']['enabled'])

    def test_enable_then_disable_and_persistence(self):
        base = '/api/modules/scraper-indeed/'
        c = call(self.base, base + 'confirm-text', 'POST', {})[1]
        self.assertIn('forbid automated access', c['text'])
        st, b = call(self.base, base + 'enable', 'POST', {'nonce': c['nonce'], 'understood': True})
        self.assertEqual((st, b['module']['enabled']), (200, True))
        self.assertTrue(b['module']['confirmed_at'])
        srv, base2 = serve()
        self.addCleanup(lambda: (srv.shutdown(), srv.server_close()))
        self.assertTrue({m['id']: m for m in call(base2, '/api/modules')[1]['modules']}['scraper-indeed']['enabled'])
        st, b = call(self.base, base + 'disable', 'POST', {})
        self.assertEqual((st, b['module']['enabled'], b['module']['confirmed_at']), (200, False, None))
        self.assertNotIn('confirmation', json.loads(modules.path().read_text('utf-8'))['modules']['scraper-indeed'])
        self.assertFalse(self.listing()['scraper-indeed']['enabled'])

    def test_unknown_id_and_bad_body(self):
        for action in ('confirm-text', 'enable', 'disable'):
            self.assertEqual(call(self.base, '/api/modules/nope/' + action, 'POST', {'nonce': 'x', 'understood': True})[0], 404, action)
        self.assertEqual(call(self.base, '/api/modules/mail-triage/enable', 'POST', ['x'])[0], 400)
        self.assertFalse(modules.path().exists())


if __name__ == '__main__':
    unittest.main()
