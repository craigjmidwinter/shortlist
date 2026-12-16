"""Personal-quality requirement lines ('strong communication', 'team player') are listed apart: not matched, not missing, not scored."""
try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import json
import unittest
from pathlib import Path

from core import match

ROOT = Path(__file__).resolve().parent.parent
PROFILE = json.loads((ROOT / 'fixtures' / 'robin-profile.json').read_text('utf-8'))


def post(desc):
    return {'posting_id': 'x', 'company': 'Example Corp', 'title': 'Engineer', 'description': desc}


def one(desc):
    return match.rank(PROFILE, [post(desc)])[0]


class SoftTest(unittest.TestCase):
    BASE = 'Requirements:\n- Python in production\n'
    SOFT = '- Strong communication skills\n- A team player\n'

    def test_soft_lines_are_listed_not_missing(self):
        r = one(self.BASE + self.SOFT)
        self.assertEqual(r.soft, ['Strong communication skills', 'A team player'])
        self.assertFalse(any('communication' in m or 'team player' in m for m in r.missing))
        self.assertFalse(any('communication' in m['requirement'] for m in r.matched))
        self.assertEqual(r.as_dict()['soft'], r.soft)

    def test_soft_lines_do_not_change_the_score_or_coverage(self):
        a, b = one(self.BASE), one(self.BASE + self.SOFT)
        self.assertEqual(a.score, b.score)
        self.assertEqual(a.reasons[0], b.reasons[0])
        self.assertEqual((a.matched, a.missing), (b.matched, b.missing))
        self.assertEqual(a.soft, [])

    def test_a_line_with_a_tool_or_years_is_not_soft(self):
        r = one('Requirements:\n- Good communication with Kubernetes teams\n- 3+ years of leadership\n- Python and teamwork\n')
        self.assertEqual(r.soft, [])
        self.assertEqual(len(r.matched) + len(r.missing), 3)

    def test_only_soft_lines_say_so(self):
        r = one('Requirements:\n- Strong communication\n- Team player\n')
        self.assertEqual(r.reasons[0], 'only personal-quality requirements found (listed, not scored)')
        self.assertEqual((r.matched, r.missing), ([], []))
        self.assertEqual(len(r.soft), 2)

    def test_prose_posting_soft_clause_is_apart(self):
        r = one('You will have strong communication skills and experience with Python.')
        self.assertTrue(r.matched)
        self.assertFalse(any('communication' in m for m in r.missing))


if __name__ == '__main__':
    unittest.main()
