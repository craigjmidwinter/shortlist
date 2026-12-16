"""The no-coupling gate keeps its word list as salted digests. No word it refuses is written in this test, in the
tool or anywhere in the tree: the matching is proved with words made up while the test runs."""
try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import re, secrets, subprocess, sys, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'tools'))
import fleet_scan as fs


def made_up():
    return 'q' + secrets.token_hex(5)


class Digests(unittest.TestCase):
    def test_the_tool_holds_digests_and_no_word_list(self):
        src = (ROOT / 'tools' / 'fleet_scan.py').read_text('utf-8')
        self.assertEqual(len(fs.FORMS), 8)
        self.assertTrue(all(re.fullmatch(r'[0-9a-f]{64}', d) for d in fs.FORMS))
        self.assertRegex(fs.SALT, r'^[0-9a-f]{32}$')
        self.assertNotIn('_w(', src)                                  # the old builder that joined split words is gone
        self.assertNotRegex(src, r"re\.compile\(r'\(\?i\)\(\?:\\b'")   # and so is the pattern made from them
        self.assertEqual(fs.word_hits(src), [])                       # the tool passes its own word rule
        self.assertEqual(fs.word_hits(Path(__file__).read_text('utf-8')), [])

    def test_each_kind_of_form_is_matched_by_hashing_candidates(self):
        salt = secrets.token_hex(8)
        one, lead, a, b = made_up(), made_up(), made_up(), made_up()
        run = ''.join(secrets.choice('bcdfghjkmnpqrstvwxz') for _ in range(fs.WINDOW))
        forms = frozenset(fs.digest(x, salt) for x in (one, lead + '-', lead + ' ', a + '-' + b, run))
        hit = lambda text: fs.word_hits(text, forms, salt)
        self.assertEqual(hit('see %s here' % one), [one])
        self.assertEqual(hit('SEE %s.' % one.upper()), [one])                 # case does not matter
        self.assertEqual(hit('x%s and %sx' % (one, one)), [])                 # a whole word only
        self.assertEqual(hit('%s-send hello' % lead), [lead + '-'])           # a word and the character after it
        self.assertEqual(hit('16 %s of' % lead), [lead + ' '])
        self.assertEqual(hit('%s. %s' % (lead, lead)), [])
        self.assertEqual(hit('to %s-%s now' % (a, b)), [a + '-' + b])        # two words with what joins them
        self.assertEqual(hit('%s %s and %s-%s' % (a, b, b, a)), [])
        self.assertEqual(hit('pre%spost' % run), [run])                       # a run of letters inside a longer word
        self.assertEqual(hit(run), [run])
        self.assertEqual(hit(run[1:] + ' ' + run[:-1]), [])
        self.assertEqual(hit(''), [])

    def test_the_salt_matters(self):
        w = made_up()
        self.assertNotEqual(fs.digest(w, 'a' * 16), fs.digest(w, 'b' * 16))
        self.assertEqual(fs.word_hits(w, frozenset([fs.digest(w, 'a' * 16)]), 'b' * 16), [])

    def test_control_plants_generated_words_and_they_fire(self):
        r = subprocess.run([sys.executable, str(ROOT / 'tools' / 'fleet_scan.py'), 'control'], capture_output=True, text=True, cwd=str(ROOT))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('control G4 fired, control G8 fired', r.stdout)
        self.assertIn('CONTROL PASS', r.stdout)
        src = (ROOT / 'tools' / 'fleet_scan.py').read_text('utf-8')
        control = src[src.index('def control():'):]
        self.assertIn('secrets.token_hex', control)
        self.assertIn("write_text(line + ", control)                 # every planted line is built from the made-up words
        self.assertEqual(fs.word_hits(control), [])

    def test_the_tree_is_clean_and_the_scope_rules_are_unchanged(self):
        self.assertEqual(fs.scan(str(ROOT), {'fleet': fs.FLEET}), [])
        self.assertEqual(sorted(fs.SCOPE), ['browser profile', 'cookie', 'form post', 'linkedin fetch', 'login'])
        self.assertEqual(fs.scan(str(ROOT), fs.SCOPE), [])
        self.assertIn('tools/fleet_scan.py', fs.files(str(ROOT)))   # the tool itself is read by the word rule


if __name__ == '__main__':
    unittest.main()
