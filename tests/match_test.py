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
POSTINGS = [json.loads(p.read_text('utf-8')) for p in sorted((ROOT / 'tests' / 'fixtures' / 'postings').glob('*.json'))]
ORDER = ['example-corp-backend', 'sample-labs-engineer', 'acme-co-junior']


def profile_ids(profile):
    ids = set()
    for r in profile['roles']:
        ids.add(r['id'])
        ids.update(b['id'] for b in r['bullets'])
    for k in ('skills', 'stories'):
        ids.update(x['id'] for x in profile[k])
    return ids


class MatchTest(unittest.TestCase):

    def test_fixed_order_best_middle_low(self):
        got = match.rank(PROFILE, POSTINGS)
        self.assertEqual([r.posting_id for r in got], ORDER)
        self.assertEqual([r.rank for r in got], [1, 2, 3])
        self.assertTrue(got[0].score > got[1].score > got[2].score)

    def test_input_order_does_not_change_result(self):
        a = [r.as_dict() for r in match.rank(PROFILE, POSTINGS)]
        b = [r.as_dict() for r in match.rank(PROFILE, list(reversed(POSTINGS)))]
        self.assertEqual(a, b)

    def test_matched_ids_exist_in_profile_and_missing_listed(self):
        valid = profile_ids(PROFILE)
        got = {r.posting_id: r for r in match.rank(PROFILE, POSTINGS)}
        best = got['example-corp-backend']
        self.assertTrue(best.matched)
        for r in got.values():
            for m in r.matched:
                self.assertTrue(m['ids'])
                self.assertTrue(set(m['ids']) <= valid, m)
            self.assertTrue(r.reasons)
        py = [m for m in best.matched if 'Python' in m['requirement']][0]
        self.assertIn('skill-python', py['ids'])
        self.assertEqual(best.missing, [])
        self.assertIn('Strong Java and Kotlin experience', got['sample-labs-engineer'].missing)
        self.assertEqual(len(got['acme-co-junior'].missing), 3)
        self.assertEqual(got['acme-co-junior'].matched, [])

    def test_no_invented_match(self):
        got = {r.posting_id: r for r in match.rank(PROFILE, POSTINGS)}
        matched_text = ' '.join(m['requirement'] for m in got['sample-labs-engineer'].matched)
        self.assertNotIn('Kafka', matched_text)
        self.assertNotIn('Java', matched_text)

    def test_reasons_come_from_scoring(self):
        got = {r.posting_id: r for r in match.rank(PROFILE, POSTINGS)}
        self.assertTrue(any('stated requirements' in x for x in got['example-corp-backend'].reasons))
        self.assertTrue(any('Seniority gap' in x for x in got['acme-co-junior'].reasons))

    def test_profile_skip_list_hides_unless_asked(self):
        prof = json.loads(json.dumps(PROFILE))
        prof['preferences']['skip_lists']['companies'] = ['Acme Co']
        self.assertEqual([r.posting_id for r in match.rank(prof, POSTINGS)], ORDER[:2])
        self.assertEqual(len(match.rank(prof, POSTINGS, include_hidden=True)), 3)

    def test_neutral_defaults_with_no_preferences(self):
        prof = {k: v for k, v in PROFILE.items() if k != 'preferences'}
        got = match.rank(prof, POSTINGS)
        self.assertEqual(len(got), 3)
        self.assertEqual(got[0].posting_id, 'example-corp-backend')


if __name__ == '__main__':
    unittest.main()
