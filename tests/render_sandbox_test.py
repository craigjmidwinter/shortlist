try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import os, sys, unittest
from pathlib import Path
from unittest import mock
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core import render_resume as rr


class SandboxFlagTest(unittest.TestCase):
    def argv(self, euid, env):
        seen = []

        def fake_run(cmd, **kw):
            seen.append(list(cmd))
            out = [a for a in cmd if a.startswith('--print-to-pdf=')][0].split('=', 1)[1]
            Path(out).write_bytes(b'%PDF-1.4 x')

        envp = {k: v for k, v in os.environ.items() if k not in ('JOBKIT_BROWSER_NO_SANDBOX', 'SHORTLIST_BROWSER_NO_SANDBOX')}
        envp.update(env)
        geteuid = mock.patch.object(os, 'geteuid', lambda: euid, create=True)
        with geteuid, mock.patch.dict(os.environ, envp, clear=True), \
                mock.patch.object(rr, 'find_browser', lambda: 'browser-x'), \
                mock.patch.object(rr.subprocess, 'run', fake_run):
            import tempfile
            with tempfile.TemporaryDirectory() as d:
                rr.export_pdf('<html></html>', str(Path(d) / 'o.pdf'))
        return seen[0]

    def test_non_root_has_no_no_sandbox(self):
        self.assertNotIn('--no-sandbox', self.argv(1000, {}))
        self.assertNotIn('--no-sandbox', self.argv(1000, {'JOBKIT_BROWSER_NO_SANDBOX': '0'}))

    def test_unset_means_sandboxed_even_as_root(self):
        # the switch is set only inside the Docker image; running as root no longer turns the sandbox off by itself
        self.assertNotIn('--no-sandbox', self.argv(0, {}))
        self.assertNotIn('--no-sandbox', self.argv(1000, {}))
        self.assertIn('--no-sandbox', self.argv(0, {'SHORTLIST_BROWSER_NO_SANDBOX': '1'}))

    def test_env_var_adds_it(self):
        self.assertIn('--no-sandbox', self.argv(1000, {'JOBKIT_BROWSER_NO_SANDBOX': '1'}))

    def test_env_var_adds_it_under_either_name(self):
        for key in ('SHORTLIST_BROWSER_NO_SANDBOX', 'JOBKIT_BROWSER_NO_SANDBOX'):
            with self.subTest(key=key):
                self.assertIn('--no-sandbox', self.argv(1000, {key: '1'}))

    def test_no_geteuid_platform_without_env(self):
        # The switch is read through core.appinfo.env, which reads the real os.environ, not the mocked rr.os, so
        # both names are cleared there too: the result does not depend on what the shell exported.
        names = ('SHORTLIST_BROWSER_NO_SANDBOX', 'JOBKIT_BROWSER_NO_SANDBOX')
        clean = {k: v for k, v in os.environ.items() if k not in names}
        with mock.patch.dict(os.environ, clean, clear=True), mock.patch.object(rr, 'os') as m:
            m.environ = {}
            m.geteuid = None
            del m.geteuid  # a Mock attribute deleted raises AttributeError: like Windows
            self.assertEqual(rr._sandbox_flags(), [])


if __name__ == '__main__':
    unittest.main()
