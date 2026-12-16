try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import socket, tempfile, unittest, zipfile
from pathlib import Path
from unittest import mock
from core import render_resume, extract
import json

PROFILE = json.loads(Path('fixtures/robin-profile.json').read_text('utf-8'))

def no_connect(*a, **k):
    raise AssertionError('network connection attempted: %r' % (a,))

class NoNetwork(unittest.TestCase):
    def test_namespaces_never_fetched(self):
        with mock.patch.object(socket, 'create_connection', no_connect), mock.patch.object(socket.socket, 'connect', no_connect):
            for f in ('web/mark.svg', 'web/favicon.svg'):
                Path(f).read_text('utf-8')
            draft = extract.parse_docx(Path('tests/fixtures/onboarding/resume.docx').read_bytes())
            self.assertTrue(draft)
            render_resume.render_html(PROFILE)

class BrowserProfile(unittest.TestCase):
    def _run(self, fail):
        seen = []
        def fake_run(cmd, **k):
            arg = [c for c in cmd if c.startswith('--user-data-dir=')][0].split('=', 1)[1]
            seen.append(arg)
            self.assertTrue(Path(arg).parent.is_dir())
            if fail:
                raise OSError('boom')
            Path(cmd[[i for i, c in enumerate(cmd) if c.startswith('--print-to-pdf=')][0]].split('=', 1)[1]).write_bytes(b'%PDF')
        with mock.patch.object(render_resume, 'find_browser', return_value='browser'), mock.patch('subprocess.run', fake_run):
            out = Path(tempfile.mkdtemp()) / 'o.pdf'
            try:
                render_resume.export_pdf('<p>x</p>', out)
            except render_resume.RenderError:
                pass
        return seen

    def test_fresh_temp_profile_removed_after_ok_and_error(self):
        a = self._run(False); b = self._run(True)
        for p in a + b:
            self.assertFalse(Path(p).parent.exists(), 'temp dir not removed')
            self.assertIn(tempfile.gettempdir().lower().replace('\\', '/'), p.lower().replace('\\', '/'))
        self.assertNotEqual(a[0], b[0])

class ScreenshotTool(unittest.TestCase):
    """tools/screenshots.py: its browser data folder is a fresh temp folder that is removed, and no port is opened."""

    def test_temp_folder_is_removed_even_when_the_run_fails(self):
        import importlib.util, os
        spec = importlib.util.spec_from_file_location('screenshots_tool', Path('tools/screenshots.py').resolve())
        shots = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(shots)
        seen = {}

        class FakeApp:
            def terminate(self): seen['stopped'] = True
            def wait(self, timeout=None): return 0

        class FakeBrowser:
            def __init__(self, path, profile_dir, extra=()):
                seen['profile'] = Path(profile_dir)
                raise RuntimeError('stop here')

        def fake_start(data, port, cli_dir):
            seen['data'] = Path(data)
            return FakeApp()
        with mock.patch.object(shots, 'Browser', FakeBrowser), mock.patch.object(shots, 'start_app', fake_start), \
                mock.patch.dict(os.environ, {}), tempfile.TemporaryDirectory() as out:
            with self.assertRaises(RuntimeError):
                shots.run(Path(out), 'browser')
        self.assertTrue(seen['stopped'])
        self.assertEqual(seen['profile'].parent, seen['data'].parent)
        self.assertFalse(seen['profile'].parent.exists(), 'temp dir not removed')
        self.assertIn(tempfile.gettempdir().lower().replace('\\', '/'), str(seen['profile']).lower().replace('\\', '/'))

    def test_pipe_not_port_and_loopback_only(self):
        src = Path('tools/screenshots.py').read_text('utf-8')
        self.assertIn("'--remote-debugging-pipe'", src)
        self.assertNotIn('remote-debugging-port', src)
        self.assertIn("'--user-data-dir=' + str(profile_dir)", src)
        self.assertIn("SHORTLIST_HOST='127.0.0.1'", src)
        self.assertIn('shutil.rmtree(tmp', src)
        self.assertNotIn('JOBKIT_TOKEN=', src)
        self.assertNotIn('SHORTLIST_TOKEN=', src)

    def test_pictures_with_stand_in_output_say_so_on_screen(self):
        src = Path('tools/screenshots.py').read_text('utf-8')
        self.assertIn('came from the stand-in CLI in tests/fake_cli, not from a model', src)
        for name in ('09-pick.png', '10-provider.png'):
            at = src.index("br.shot(out, '%s'" % name)
            self.assertIn('br.note(STAND_IN %', src[at - 120:at], name)


if __name__ == '__main__':
    unittest.main()
