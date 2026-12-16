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

        envp = {k: v for k, v in os.environ.items() if k != 'JOBKIT_BROWSER_NO_SANDBOX'}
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

    def test_root_adds_it(self):
        self.assertIn('--no-sandbox', self.argv(0, {}))

    def test_env_var_adds_it(self):
        self.assertIn('--no-sandbox', self.argv(1000, {'JOBKIT_BROWSER_NO_SANDBOX': '1'}))

    def test_no_geteuid_platform_without_env(self):
        with mock.patch.object(rr, 'os') as m:
            m.environ = {}
            m.geteuid = None
            del m.geteuid  # a Mock attribute deleted raises AttributeError: like Windows
            self.assertEqual(rr._sandbox_flags(), [])


if __name__ == '__main__':
    unittest.main()
