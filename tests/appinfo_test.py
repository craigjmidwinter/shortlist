"""SHORTLIST_* settings with JOBKIT_* read as a fallback, and the fetch User-Agent."""
try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import os, sys, unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from core import appinfo, provider, render_resume, robots
from sources import base

ALL = ('PORT', 'HOST', 'TOKEN', 'DATA', 'ALLOWED_HOSTS', 'PROVIDER_BASE_URL', 'PROVIDER_MODEL',
       'EXTRA_PROGRAMS', 'BROWSER_NO_SANDBOX', 'PUBLISH_PORT')


def clean_env(**kw):
    env = {k: v for k, v in os.environ.items() if not k.startswith(('SHORTLIST_', 'JOBKIT_'))}
    env.update(kw)
    return patch.dict(os.environ, env, clear=True)


class EnvFallback(unittest.TestCase):
    def test_the_ten_settings_are_listed(self):
        self.assertEqual(appinfo.SETTINGS, ALL)

    def test_each_setting_reads_the_new_name_then_the_old_one(self):
        for name in ALL:
            with self.subTest(name=name):
                with clean_env():
                    self.assertIsNone(appinfo.env(name))
                    self.assertEqual(appinfo.env(name, 'd'), 'd')
                with clean_env(**{'JOBKIT_' + name: 'old'}):
                    self.assertEqual(appinfo.env(name), 'old')
                with clean_env(**{'SHORTLIST_' + name: 'new'}):
                    self.assertEqual(appinfo.env(name), 'new')
                with clean_env(**{'SHORTLIST_' + name: 'new', 'JOBKIT_' + name: 'old'}):
                    self.assertEqual(appinfo.env(name), 'new')
                with clean_env(**{'SHORTLIST_' + name: '', 'JOBKIT_' + name: 'old'}):
                    self.assertEqual(appinfo.env(name), 'old')   # a blank new value never hides the old one

    def test_a_mapping_can_be_passed(self):
        self.assertEqual(appinfo.env('PROVIDER_MODEL', environ={'JOBKIT_PROVIDER_MODEL': 'm'}), 'm')

    def test_the_settings_are_read_through_the_helper(self):
        for rel in ('server/app.py', 'core/paths.py', 'core/provider.py', 'core/render_resume.py', 'sources/base.py'):
            src = (ROOT / rel).read_text('utf-8')
            self.assertNotIn("environ.get('JOBKIT_", src, rel)
            self.assertNotIn("env.get('JOBKIT_", src, rel)

    def test_extra_programs_both_names(self):
        for key in ('SHORTLIST_EXTRA_PROGRAMS', 'JOBKIT_EXTRA_PROGRAMS'):
            with self.subTest(key=key), clean_env(**{key: 'my-wrapper'}):
                names, _ = provider._extra_programs()
                self.assertIn('my-wrapper', names)

    def test_browser_no_sandbox_both_names(self):
        for key in ('SHORTLIST_BROWSER_NO_SANDBOX', 'JOBKIT_BROWSER_NO_SANDBOX'):
            with self.subTest(key=key), clean_env(**{key: '1'}), patch.object(os, 'geteuid', lambda: 1000, create=True):
                self.assertEqual(render_resume._sandbox_flags(), ['--no-sandbox'])
        with clean_env(), patch.object(os, 'geteuid', lambda: 1000, create=True):
            self.assertEqual(render_resume._sandbox_flags(), [])

    def test_provider_api_settings_both_names(self):
        for prefix in ('SHORTLIST_', 'JOBKIT_'):
            env = {'ANTHROPIC_API_KEY': 'k', prefix + 'PROVIDER_BASE_URL': 'https://api.example.com',
                   prefix + 'PROVIDER_MODEL': 'm'}
            with self.subTest(prefix=prefix):
                self.assertEqual(appinfo.env('PROVIDER_BASE_URL', environ=env), 'https://api.example.com')
                self.assertEqual(appinfo.env('PROVIDER_MODEL', environ=env), 'm')

    def test_user_facing_text_names_the_new_variables(self):
        # the README and the four pages its depth moved to (docs/privacy, guide, modules, security)
        readme = '\n'.join((ROOT / p).read_text('utf-8') for p in (
            'README.md', 'docs/privacy.md', 'docs/guide.md', 'docs/modules.md', 'docs/security.md'))
        self.assertNotIn('JOBKIT_', (ROOT / 'README.md').read_text('utf-8'))
        lines = [l for l in readme.splitlines() if 'JOBKIT_' in l]
        self.assertEqual(len(lines), 1, lines)            # the one compatibility line
        self.assertIn('still work', lines[0])
        for name in ('SHORTLIST_DATA', 'SHORTLIST_TOKEN', 'SHORTLIST_HOST', 'SHORTLIST_ALLOWED_HOSTS',
                     'SHORTLIST_EXTRA_PROGRAMS', 'SHORTLIST_PROVIDER_BASE_URL', 'SHORTLIST_BROWSER_NO_SANDBOX'):
            self.assertIn(name, readme)
        self.assertNotIn('JOBKIT_', (ROOT / 'web' / 'app.js').read_text('utf-8'))


class UserAgent(unittest.TestCase):
    def test_the_product_token_is_shortlist_and_the_version(self):
        self.assertEqual(appinfo.NAME, 'Shortlist')
        ua = appinfo.user_agent()
        self.assertRegex(ua, r'^Shortlist/\d+\.\d+\.\d+( \(\+https://\S+\))?$')
        self.assertEqual(ua.split('/')[0], robots.AGENT)

    def test_no_repository_address_is_set_yet(self):
        # Pinned: until the public address is decided, the agent is the bare product token.
        self.assertEqual(appinfo.REPO_URL, '')
        self.assertEqual(appinfo.VERSION, '0.1.0')
        self.assertEqual(appinfo.user_agent(), 'Shortlist/0.1.0')
        self.assertEqual(base.USER_AGENT, 'Shortlist/0.1.0')

    def test_the_repository_address_is_added_when_set(self):
        with patch.object(appinfo, 'REPO_URL', 'https://example.org/shortlist'):
            self.assertEqual(appinfo.user_agent(), 'Shortlist/%s (+https://example.org/shortlist)' % appinfo.VERSION)
        with patch.object(appinfo, 'REPO_URL', ''):
            self.assertEqual(appinfo.user_agent(), 'Shortlist/%s' % appinfo.VERSION)

    def test_fetches_send_it(self):
        self.assertEqual(base.USER_AGENT, appinfo.user_agent())
        seen = []

        class Reply:
            status = 200
            headers = {}
            def read(self, n=-1):
                return b'{}'
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False

        def opener(req, timeout=None):
            seen.append(req.get_header('User-agent'))
            return Reply()

        base._public_get('https://jobs.example.com/x', opener)
        self.assertTrue(seen)
        self.assertEqual(seen[0], appinfo.user_agent())

    def test_robots_rules_for_shortlist_apply_to_our_agent(self):
        text = 'User-agent: *\nAllow: /\n\nUser-agent: Shortlist\nDisallow: /jobs\n'
        self.assertFalse(robots.allowed(text, '/jobs'))
        self.assertTrue(robots.allowed('User-agent: *\nAllow: /\n\nUser-agent: job-search-kit\nDisallow: /jobs\n', '/jobs'))

    def test_the_package_version_matches(self):
        import json
        self.assertEqual(json.loads((ROOT / 'package.json').read_text('utf-8'))['version'], appinfo.VERSION)


if __name__ == '__main__':
    unittest.main()
