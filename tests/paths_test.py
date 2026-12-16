"""The data folder: SHORTLIST_DATA (or the older JOBKIT_DATA) wins; a <repo>/data from an older setup keeps working; else a per-user folder
outside the checkout. Nothing is created here: every folder is a temporary one."""
try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import os, sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from core import paths


class DataDir(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.checkout = self.tmp / 'checkout'
        self.checkout.mkdir()
        root = patch.object(paths, 'ROOT', self.checkout)
        root.start()
        self.addCleanup(root.stop)

    def env(self, **kw):
        clean = {k: v for k, v in os.environ.items() if k not in ('SHORTLIST_DATA', 'JOBKIT_DATA', 'XDG_DATA_HOME')}
        clean.update(kw)
        return patch.dict(os.environ, clean, clear=True)

    def test_the_environment_wins(self):
        (self.checkout / 'data').mkdir()
        with self.env(SHORTLIST_DATA=str(self.tmp / 'mine')):
            self.assertEqual(paths.data_dir(), self.tmp / 'mine')

    def test_the_older_variable_is_read_when_the_new_one_is_unset(self):
        with self.env(JOBKIT_DATA=str(self.tmp / 'old')):
            self.assertEqual(paths.data_dir(), self.tmp / 'old')
        with self.env(JOBKIT_DATA=str(self.tmp / 'old'), SHORTLIST_DATA=str(self.tmp / 'new')):
            self.assertEqual(paths.data_dir(), self.tmp / 'new')
        with self.env(JOBKIT_DATA=str(self.tmp / 'old'), SHORTLIST_DATA=''):
            self.assertEqual(paths.data_dir(), self.tmp / 'old')

    def test_a_data_folder_from_an_older_setup_keeps_working(self):
        (self.checkout / 'data').mkdir()
        with self.env():
            self.assertEqual(paths.data_dir(), self.checkout / 'data')

    def test_otherwise_the_default_is_a_per_user_folder_outside_the_checkout(self):
        with self.env(XDG_DATA_HOME=str(self.tmp / 'xdg')):
            got = paths.data_dir()
        if os.name == 'nt' or sys.platform == 'darwin':
            self.assertEqual(got.name, 'shortlist')
        else:
            self.assertEqual(got, self.tmp / 'xdg' / 'shortlist')
        self.assertNotIn(self.checkout, got.parents)
        self.assertFalse(got.exists())   # resolving it creates nothing

    @unittest.skipIf(os.name == 'nt' or sys.platform == 'darwin', 'the XDG rule is for Linux and the like')
    def test_a_relative_xdg_value_is_ignored_and_home_is_used(self):
        with self.env(XDG_DATA_HOME='relative/path'), patch.object(Path, 'home', return_value=self.tmp / 'home'):
            self.assertEqual(paths.data_dir(), self.tmp / 'home' / '.local' / 'share' / 'shortlist')



class FolderFromBeforeTheRename(unittest.TestCase):
    """A per-user job-search-kit folder alone is found and used where it is; a new install gets shortlist."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.base = self.tmp / 'base'
        self.base.mkdir()
        for target, value in ((paths, 'ROOT'), (paths, '_user_base')):
            p = patch.object(target, value, self.tmp / 'checkout' if value == 'ROOT' else (lambda: self.base))
            p.start()
            self.addCleanup(p.stop)
        clean = {k: v for k, v in os.environ.items() if k not in ('SHORTLIST_DATA', 'JOBKIT_DATA')}
        e = patch.dict(os.environ, clean, clear=True)
        e.start()
        self.addCleanup(e.stop)

    def test_an_old_folder_alone_is_found_and_used(self):
        old = self.base / 'job-search-kit'
        old.mkdir()
        (old / 'profile.json').write_text('{}', 'utf-8')
        self.assertEqual(paths.data_dir(), old)
        self.assertEqual(paths.profile_path(), old / 'profile.json')
        self.assertFalse((self.base / 'shortlist').exists())   # never created or moved
        self.assertTrue((old / 'profile.json').is_file())
        note = paths.data_dir_note()
        self.assertIn('before the app was called Shortlist', note)
        self.assertIn(str(old), note)
        self.assertIn('never moved', note)

    def test_a_new_install_creates_shortlist(self):
        from server import app
        with patch.object(app, 'ThreadingHTTPServer') as srv, patch('builtins.print') as pr:
            srv.return_value.serve_forever.side_effect = KeyboardInterrupt
            with patch.object(app, 'HOST', '127.0.0.1'):
                self.assertIsNone(app.main())
        self.assertTrue((self.base / 'shortlist').is_dir())
        self.assertFalse((self.base / 'job-search-kit').exists())
        self.assertEqual(paths.data_dir_note(), '')
        self.assertNotIn('before the app was called', repr(pr.call_args_list))

    def test_when_both_exist_the_new_one_wins(self):
        (self.base / 'job-search-kit').mkdir()
        (self.base / 'shortlist').mkdir()
        self.assertEqual(paths.data_dir(), self.base / 'shortlist')
        self.assertEqual(paths.data_dir_note(), '')

    def test_a_set_variable_is_never_called_the_old_folder(self):
        old = self.base / 'job-search-kit'
        old.mkdir()
        with patch.dict(os.environ, {'SHORTLIST_DATA': str(old)}):
            self.assertEqual(paths.data_dir(), old)
            self.assertEqual(paths.data_dir_note(), '')

    def test_the_start_line_and_health_say_so(self):
        from server import app
        (self.base / 'job-search-kit').mkdir()
        with patch.object(app, 'ThreadingHTTPServer') as srv, patch('builtins.print') as pr:
            srv.return_value.serve_forever.side_effect = KeyboardInterrupt
            with patch.object(app, 'HOST', '127.0.0.1'):
                app.main()
        printed = repr(pr.call_args_list)
        self.assertIn('Shortlist listening on', printed)
        self.assertIn('before the app was called Shortlist', printed)
        self.assertFalse((self.base / 'shortlist').exists())
        js = (ROOT / 'web' / 'working.js').read_text('utf-8')
        self.assertIn('h.old_data_folder', js)


if __name__ == '__main__':
    unittest.main()
