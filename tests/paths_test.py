"""The data folder: JOBKIT_DATA wins; a <repo>/data from an older setup keeps working; else a per-user folder
outside the checkout. Nothing is created here: every folder is a temporary one."""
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
        clean = {k: v for k, v in os.environ.items() if k not in ('JOBKIT_DATA', 'XDG_DATA_HOME')}
        clean.update(kw)
        return patch.dict(os.environ, clean, clear=True)

    def test_the_environment_wins(self):
        (self.checkout / 'data').mkdir()
        with self.env(JOBKIT_DATA=str(self.tmp / 'mine')):
            self.assertEqual(paths.data_dir(), self.tmp / 'mine')

    def test_a_data_folder_from_an_older_setup_keeps_working(self):
        (self.checkout / 'data').mkdir()
        with self.env():
            self.assertEqual(paths.data_dir(), self.checkout / 'data')

    def test_otherwise_the_default_is_a_per_user_folder_outside_the_checkout(self):
        with self.env(XDG_DATA_HOME=str(self.tmp / 'xdg')):
            got = paths.data_dir()
        if os.name == 'nt' or sys.platform == 'darwin':
            self.assertEqual(got.name, 'job-search-kit')
        else:
            self.assertEqual(got, self.tmp / 'xdg' / 'job-search-kit')
        self.assertNotIn(self.checkout, got.parents)
        self.assertFalse(got.exists())   # resolving it creates nothing

    @unittest.skipIf(os.name == 'nt' or sys.platform == 'darwin', 'the XDG rule is for Linux and the like')
    def test_a_relative_xdg_value_is_ignored_and_home_is_used(self):
        with self.env(XDG_DATA_HOME='relative/path'), patch.object(Path, 'home', return_value=self.tmp / 'home'):
            self.assertEqual(paths.data_dir(), self.tmp / 'home' / '.local' / 'share' / 'job-search-kit')


if __name__ == '__main__':
    unittest.main()
