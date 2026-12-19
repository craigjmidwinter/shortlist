"""Saving where os.fchmod does not exist (Windows before Python 3.13): the bullet bank, the review lists and a prep
session each save, through the one helper core.paths.restrict, which sets 0600 where the platform can. The same
saves with os.fchmod present are the control, and on POSIX the saved file is still 0600. No module calls os.fchmod
itself."""
try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import contextlib, json, os, re, stat, unittest
from pathlib import Path

from core import bullet_bank, coach, paths, review_lists

ROOT = Path(__file__).resolve().parent.parent
SESSION = 'ps-0123456789ab'


@contextlib.contextmanager
def no_fchmod():
    """os as it is on Windows before Python 3.13: no fchmod at all."""
    had = hasattr(os, 'fchmod')
    real = getattr(os, 'fchmod', None)
    if had:
        del os.fchmod
    try:
        yield
    finally:
        if had:
            os.fchmod = real


def save_bank():
    bullet_bank.save(['Led a team of five at Example Corp', 'Cut build time by half at Sample Labs'])
    return paths.bullet_bank_path(), lambda data: data == ['Led a team of five at Example Corp',
                                                          'Cut build time by half at Sample Labs']


def save_review():
    review_lists.put({'unplaced': [{'section': 'Projects', 'text': 'Built a reading list app in Springfield'}]})
    return review_lists.path(), lambda data: data['unplaced'][0]['text'] == 'Built a reading list app in Springfield'


def save_session():
    coach._write({'id': SESSION, 'posting_id': 'p-1', 'questions': []})
    return coach._file(SESSION), lambda data: data['id'] == SESSION


SAVES = (('bullet bank', save_bank), ('review lists', save_review), ('prep session', save_session))


class SaveWithoutFchmod(unittest.TestCase):
    def check(self, save):
        path, holds = save()
        self.assertTrue(holds(json.loads(path.read_text('utf-8'))))
        self.assertEqual([p.name for p in path.parent.iterdir() if p.name.startswith(('.bank-', '.review-', '.ps-'))], [],
                         'no temp file left')
        return path

    def test_each_save_works_with_no_os_fchmod(self):
        for name, save in SAVES:
            with self.subTest(save=name), no_fchmod():
                self.assertFalse(hasattr(os, 'fchmod'))
                self.check(save)

    def test_control_the_same_saves_with_os_fchmod_present_are_0600_on_posix(self):
        for name, save in SAVES:
            with self.subTest(save=name):
                path = self.check(save)
                if os.name == 'posix':
                    self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)

    def test_the_helper_sets_0600_by_descriptor_and_skips_where_it_cannot(self):
        f = paths.data_dir() / 'x.json'
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text('{}', 'utf-8')
        os.chmod(f, 0o644)
        fd = os.open(f, os.O_RDONLY)
        try:
            with no_fchmod():
                paths.restrict(fd)   # no error where the platform has no fchmod
            if os.name == 'posix':
                self.assertEqual(stat.S_IMODE(f.stat().st_mode), 0o644)   # skipped, nothing changed
            paths.restrict(fd)
            if os.name == 'posix':
                self.assertEqual(stat.S_IMODE(f.stat().st_mode), 0o600)
        finally:
            os.close(fd)


BARE = re.compile(r'\bos\s*\.\s*fchmod\s*\(|\bfrom\s+os\s+import\b[^\n]*\bfchmod\b')


class OnlyTheHelper(unittest.TestCase):
    def test_no_module_calls_os_fchmod_itself(self):
        hits = []
        for d in ('core', 'server', 'sources', 'tasks', 'tools'):
            for f in sorted((ROOT / d).rglob('*.py')):
                for n, line in enumerate(f.read_text('utf-8').splitlines(), 1):
                    if BARE.search(line):
                        hits.append('%s:%d' % (f.relative_to(ROOT).as_posix(), n))
        self.assertEqual(hits, [])
        self.assertIn("getattr(os, 'fchmod', None)", (ROOT / 'core' / 'paths.py').read_text('utf-8'))
        for f in ('core/bullet_bank.py', 'core/review_lists.py', 'core/coach.py'):
            self.assertIn('paths.restrict(', (ROOT / f).read_text('utf-8'), f)

    def test_the_grep_finds_a_bare_call(self):
        for line in ('os.fchmod(fd, 0o600)', '    os.fchmod (f.fileno(), 0o600)', 'from os import fchmod',
                     'from os import replace, fchmod'):
            self.assertTrue(BARE.search(line), line)
        self.assertFalse(BARE.search("fchmod = getattr(os, 'fchmod', None)"))


class SecurityDoc(unittest.TestCase):
    def test_it_says_0600_is_posix_and_windows_relies_on_the_profile(self):
        text = (ROOT / 'docs' / 'security.md').read_text('utf-8')
        line = next(l for l in text.splitlines() if '0600' in l)
        for part in ('Linux and macOS', 'Windows ignores those mode bits', "user profile's access control"):
            self.assertIn(part, line)


if __name__ == '__main__':
    unittest.main()
