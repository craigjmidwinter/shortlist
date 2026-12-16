try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import json, os, tempfile, unittest
from unittest.mock import patch

from core import modules, paths


class ModulesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, {'JOBKIT_DATA': tmp.name})
        env.start()
        self.addCleanup(env.stop)

    def turn_on(self, mid):
        c = modules.start_confirm(mid)
        return modules.enable(mid, c['nonce'], True)

    def test_default_all_off(self):
        self.assertEqual(set(modules.REGISTRY), {'mail-triage', 'scraper-indeed', 'interview-prep'})
        for m in modules.listing():
            self.assertFalse(m['enabled'], m['id'])
            self.assertTrue(m['description'] and m['risk'])
            self.assertFalse(modules.is_enabled(m['id']))
        self.assertFalse(modules.path().exists())  # reading never writes

    def test_enable_needs_confirmation(self):
        with self.assertRaises(modules.ModuleError):
            modules.enable('mail-triage', None, True)
        c = modules.start_confirm('mail-triage')
        with self.assertRaises(modules.ModuleError):
            modules.enable('mail-triage', c['nonce'], False)  # no tick
        with self.assertRaises(modules.ModuleError):
            modules.enable('mail-triage', 'wrong', True)
        self.assertFalse(modules.is_enabled('mail-triage'))

    def test_nonce_is_single_use_and_per_module(self):
        c = modules.start_confirm('mail-triage')
        with self.assertRaises(modules.ModuleError):
            modules.enable('scraper-indeed', c['nonce'], True)
        self.assertFalse(modules.is_enabled('scraper-indeed'))
        # the wrong-module attempt used the nonce up, so a fresh one is needed
        c = modules.start_confirm('mail-triage')
        modules.enable('mail-triage', c['nonce'], True)
        modules.disable('mail-triage')
        with self.assertRaises(modules.ModuleError):  # replay
            modules.enable('mail-triage', c['nonce'], True)
        self.assertFalse(modules.is_enabled('mail-triage'))

    def test_expired_nonce(self):
        c = modules.start_confirm('mail-triage')
        with patch('core.modules.time.monotonic', return_value=modules.time.monotonic() + modules.NONCE_TTL + 5):
            with self.assertRaises(modules.ModuleError):
                modules.enable('mail-triage', c['nonce'], True)

    def test_enable_records_confirmation_and_disable_clears_it(self):
        m = self.turn_on('mail-triage')
        self.assertTrue(m['enabled'] and m['confirmed_at'])
        rec = json.loads(modules.path().read_text('utf-8'))['modules']['mail-triage']
        self.assertEqual(rec['confirmation']['text_sha256'], modules.text_hash(modules.confirm_text('mail-triage')))
        self.assertTrue(modules.is_enabled('mail-triage'))
        self.assertFalse(modules.is_enabled('scraper-indeed'))
        modules.disable('mail-triage')
        self.assertFalse(modules.is_enabled('mail-triage'))
        rec = json.loads(modules.path().read_text('utf-8'))['modules']['mail-triage']
        self.assertEqual(rec, {'enabled': False})
        self.assertNotIn('confirmation', rec)

    def test_config_key_alone_is_not_enough(self):
        modules.path().write_text(json.dumps({'schema': 1, 'modules': {'mail-triage': {'enabled': True}}}), 'utf-8')
        self.assertFalse(modules.is_enabled('mail-triage'))
        modules.path().write_text(json.dumps({'schema': 1, 'modules': {'mail-triage': {
            'enabled': True, 'confirmation': {'confirmed_at': '2026-01-01T00:00:00Z', 'text_sha256': 'stale'}}}}), 'utf-8')
        self.assertFalse(modules.is_enabled('mail-triage'))

    def test_confirmation_alone_is_not_enough(self):
        self.turn_on('mail-triage')
        data = json.loads(modules.path().read_text('utf-8'))
        data['modules']['mail-triage']['enabled'] = False
        modules.path().write_text(json.dumps(data), 'utf-8')
        self.assertFalse(modules.is_enabled('mail-triage'))

    def test_require_enabled_raises_when_off(self):
        with self.assertRaises(modules.ModuleOff) as cm:
            modules.require_enabled('mail-triage')
        self.assertIn('off', str(cm.exception))
        self.turn_on('mail-triage')
        modules.require_enabled('mail-triage')
        modules.disable('mail-triage')
        with self.assertRaises(modules.ModuleOff):
            modules.require_enabled('mail-triage')

    def test_unknown_id_rejected(self):
        self.assertFalse(modules.is_enabled('nope'))
        with self.assertRaises(modules.ModuleOff):
            modules.require_enabled('nope')
        for fn in (modules.confirm_text, modules.start_confirm, modules.disable):
            with self.assertRaises(modules.ModuleError) as cm:
                fn('nope')
            self.assertEqual(cm.exception.code, 404)
        with self.assertRaises(modules.ModuleError):
            modules.enable('nope', 'x', True)
        self.assertFalse(modules.path().exists())

    def test_persistence_and_corrupt_file(self):
        self.turn_on('scraper-indeed')
        self.assertTrue(modules.is_enabled('scraper-indeed'))
        self.assertEqual([m['id'] for m in modules.listing() if m['enabled']], ['scraper-indeed'])
        modules.path().write_text('{not json', 'utf-8')
        self.assertFalse(modules.is_enabled('scraper-indeed'))
        self.assertFalse(any(m['enabled'] for m in modules.listing()))

    def test_text_change_makes_confirmation_stale(self):
        self.turn_on('mail-triage')
        with patch.dict(modules.REGISTRY['mail-triage'], {'risk': 'A different risk text.'}):
            self.assertFalse(modules.is_enabled('mail-triage'))

    def test_scraper_text_states_terms_risk(self):
        t = modules.confirm_text('scraper-indeed').lower()
        self.assertIn('terms', t)
        self.assertIn('forbid automated access', t)

    def test_effect_guarded_entry_point(self):
        """A fake module entry point does nothing unless the module is on: off, on, off again."""
        calls = []

        def fake_entry_point():
            modules.require_enabled('mail-triage')
            calls.append('ran')  # stands for opening a mailbox or making a request

        def attempt():
            try:
                fake_entry_point()
            except modules.ModuleOff:
                pass
        attempt()
        self.assertEqual(calls, [])          # default config
        self.turn_on('mail-triage')
        attempt()
        self.assertEqual(calls, ['ran'])     # only after enabling
        modules.disable('mail-triage')
        attempt()
        self.assertEqual(calls, ['ran'])     # nothing more after disabling
        self.assertFalse(modules.is_enabled('mail-triage'))


if __name__ == '__main__':
    unittest.main()
