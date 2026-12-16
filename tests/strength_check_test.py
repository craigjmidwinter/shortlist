try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import tempfile
import unittest
from pathlib import Path

from core import strength_check as s

RESUME = '---\ntarget: Acme\n---\n\n# Robin Example\ncontact: robin@example.com\n\n## Experience\n\n### Example Corp | 2019 - Present\n- Grew the team to about 15 developers and spun the platform out as a product <!-- flagship -->\n- Coached engineers to take greater ownership of outcomes\n- Cut build time from 40 minutes to 6 minutes\n\n### Side Project | example.com/x\n- Built a thing\n\n## Gaps\n- Grew internal 99% notes never counted\n'


class Base(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        (self.dir / 'resume.md').write_text(RESUME)

    def run_report(self, corpus=({}, 0)):
        out = []
        r = s.report(self.dir, say=out.append, corpus=corpus)
        return r, out


class MeasureTest(Base):

    def test_outcome_share_counts_results_not_duties(self):
        r, out = self.run_report()
        self.assertEqual(r['bullets'], 4)
        self.assertEqual(r['with_metric'], 2)
        self.assertTrue(any(('below the 40% target' in x or '50%' in x for x in out)))

    def test_gaps_section_is_not_measured(self):
        r, _ = self.run_report()
        self.assertEqual(r['bullets'], 4)

    def test_undated_entry_found(self):
        _, out = self.run_report()
        self.assertTrue(any(('undated entries: 1' in x and 'Side Project' in x for x in out)))

    def test_flagship_below_page_one(self):
        (self.dir / 'upload').mkdir()
        (self.dir / 'upload' / 'pagination.json').write_text('{"page_char_counts": [10, 500]}')
        _, out = self.run_report()
        self.assertFalse(any(('FLAGSHIP BELOW' in x for x in out)), 'first bullet starts at char 0')
        (self.dir / 'resume.md').write_text(RESUME.replace('### Example Corp | 2019 - Present\n', '### Example Corp | 2019 - Present\n- A very long opening bullet that fills the first page entirely\n', 1))
        _, out = self.run_report()
        self.assertTrue(any(('FLAGSHIP BELOW PAGE ONE' in x for x in out)))

    def test_verbatim_reuse_needs_a_corpus(self):
        _, out = self.run_report(({}, 3))
        self.assertTrue(any(('skipped' in x for x in out)))
        key = s.norm('Coached engineers to take greater ownership of outcomes')
        _, out = self.run_report(({key: 8}, 10))
        self.assertTrue(any(('1 bullet(s) shared' in x for x in out)))


class FlagshipTest(unittest.TestCase):

    def test_trim_that_rewords_a_flagship_counts_as_lost(self):
        before = RESUME
        cut = RESUME.replace('- Coached engineers to take greater ownership of outcomes\n', '')
        self.assertEqual(s.flagships_lost(before, cut), [])
        reworded = RESUME.replace('spun the platform out as a product', 'spun out')
        self.assertEqual(len(s.flagships_lost(before, reworded)), 1)
        gone = RESUME.replace('- Grew the team to about 15 developers and spun the platform out as a product <!-- flagship -->\n', '')
        self.assertEqual(len(s.flagships_lost(before, gone)), 1)


if __name__ == '__main__':
    unittest.main()
