try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import copy
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import fit, profile as profile_mod

ROOT = Path(__file__).resolve().parent.parent
PROFILE = json.loads((ROOT / 'fixtures' / 'robin-profile.json').read_text('utf-8'))

PLAUSIBLE = ['Experience with payments reporting', 'Experience with Rust services', 'Experience with queue services',
             'Experience with report services', 'Experience with intake services', 'Experience with support services',
             'Experience with metrics services']
ABSENT_HARD = 'Experience with Ansible'


def posting(lines, pid='p1', nice=()):
    d = 'Requirements\n' + ''.join('- %s\n' % x for x in lines)
    if nice:
        d += 'Nice to have\n' + ''.join('- %s\n' % x for x in nice)
    return {'posting_id': pid, 'title': 'Engineer', 'company': 'Q Co', 'description': d}


class FitTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, {'JOBKIT_DATA': tmp.name})
        env.start()
        self.addCleanup(env.stop)
        self.data = Path(tmp.name)
        self.prof = copy.deepcopy(PROFILE)

    def test_statuses_and_evidence_come_from_the_matcher(self):
        rows = fit.rows_for(self.prof, posting(['Strong Python skills', PLAUSIBLE[0], ABSENT_HARD]))
        got = {r['requirement']: r for r in rows}
        self.assertEqual(got['Strong Python skills']['status'], 'evidenced')
        self.assertEqual(got['Strong Python skills']['evidence'], ['skill-python'])
        self.assertEqual(got[PLAUSIBLE[0]]['status'], 'plausible')
        self.assertEqual(got[ABSENT_HARD]['status'], 'absent')
        known = profile_mod.all_ids(self.prof)
        for r in rows:
            self.assertTrue(set(r['evidence']) <= set(known))

    def test_coverage_is_derived_not_stored(self):
        p = posting(['Strong Python skills', ABSENT_HARD])
        self.assertEqual(fit.view(self.prof, p)['coverage']['percent'], 50)
        self.assertFalse((self.data / 'fit.json').exists())
        fit.view(self.prof, p)
        self.assertFalse((self.data / 'fit.json').exists())
        # the profile changes, the same call gives a different number with no stored value to disagree
        self.prof['skills'].append({'id': 'skill-ansible', 'name': 'Ansible', 'category': ''})
        self.assertEqual(fit.view(self.prof, p)['coverage']['percent'], 100)
        # after answers are saved, the file still holds no coverage
        q = posting([PLAUSIBLE[0], PLAUSIBLE[1]])
        v = fit.view(PROFILE, q)
        fit.answer(PROFILE, q, v['questions'][0]['row_id'], 'no')
        self.assertNotIn('coverage', (self.data / 'fit.json').read_text('utf-8'))

    def test_bad_citation_rejected(self):
        with self.assertRaises(fit.FitError):
            fit.make_row(self.prof, 'Something', 'evidenced', ['no-such-id'])
        with self.assertRaises(fit.FitError):
            fit.check_rows(self.prof, [{'requirement': 'x', 'status': 'partial', 'evidence': ['skill-python', 'ghost']}])
        with self.assertRaises(fit.FitError):
            fit.make_row(self.prof, 'x', 'evidenced', [])
        fit.make_row(self.prof, 'x', 'evidenced', ['skill-python'])

    def test_only_plausible_rows_ask(self):
        p = posting(['Strong Python skills', ABSENT_HARD, PLAUSIBLE[0]])
        v = fit.view(self.prof, p)
        self.assertEqual([q['requirement'] for q in v['questions']], [PLAUSIBLE[0]])
        for q in v['questions']:
            self.assertEqual(next(r for r in v['rows'] if r['id'] == q['row_id'])['status'], 'plausible')
        evid = next(r for r in v['rows'] if r['status'] == 'evidenced')['id']
        with self.assertRaises(fit.FitError):
            fit.answer(self.prof, p, evid, 'no')
        absent = next(r for r in v['rows'] if r['status'] == 'absent')['id']
        with self.assertRaises(fit.FitError):
            fit.answer(self.prof, p, absent, 'no')

    def test_five_questions_in_total_per_posting(self):
        many = ['Experience with %s services' % w for w in 'alpha beta gamma delta epsilon zeta eta theta iota kappa lambda'.split()]
        p = posting(many)
        v = fit.view(self.prof, p)
        self.assertEqual(len(v['questions']), 5)
        n = 0
        while v['questions']:
            v = fit.answer(self.prof, p, v['questions'][0]['row_id'], 'no')
            n += 1
        self.assertEqual(n, 5)
        self.assertTrue(v['done'])
        left = [r for r in v['rows'] if r['status'] == 'plausible' and not r['answer']]
        self.assertTrue(left)               # more plausible rows exist, but none is ever asked
        self.assertEqual(v['questions'], [])

    def test_a_thin_answer_gets_one_follow_up_and_never_a_third_round(self):
        p = posting(PLAUSIBLE)
        v = fit.view(self.prof, p)
        rid = v['questions'][0]['row_id']
        self.assertFalse(v['questions'][0]['follow_up'])
        self.assertEqual(v['questions'][0]['state'], 'open')
        v = fit.answer(self.prof, p, rid, 'yes', 'Ran a small service.')   # no place, no year, no number
        again = next(q for q in v['questions'] if q['row_id'] == rid)
        self.assertTrue(again['follow_up'])
        self.assertEqual(again['state'], 'following up')
        self.assertEqual(again['missing'], ['where', 'when', 'number'])
        self.assertEqual(again['so_far'], 'Ran a small service.')
        self.assertEqual(len(v['questions']), min(5, len(PLAUSIBLE)))   # still within the 5 total
        v = fit.answer(self.prof, p, rid, 'yes', 'It was for two teams.')   # still no place or year: the cap
        self.assertNotIn(rid, [q['row_id'] for q in v['questions']])
        row = next(r for r in v['rows'] if r['id'] == rid)
        self.assertEqual(row['answer']['state'], 'partial')
        self.assertEqual(row['answer']['evidence'], 'Ran a small service. It was for two teams.')
        with self.assertRaises(fit.FitError):                          # a third round never happens
            fit.answer(self.prof, p, rid, 'yes', 'At Example Corp in 2020.')
        with self.assertRaises(fit.FitError):                          # "not sure" is gone
            fit.answer(self.prof, p, PLAUSIBLE and v['questions'][0]['row_id'], 'unclear')

    def test_absent_hard_gives_dismissal_and_nice_does_not(self):
        v = fit.view(self.prof, posting(['Strong Python skills', ABSENT_HARD]))
        self.assertTrue(v['dismissal']['signal'])
        self.assertIn(ABSENT_HARD, v['dismissal']['message'])
        self.assertIn('not be a good fit', v['dismissal']['message'])
        v = fit.view(self.prof, posting(['Strong Python skills'], nice=[ABSENT_HARD]))
        self.assertFalse(v['dismissal']['signal'])
        v = fit.view(self.prof, posting([PLAUSIBLE[0]]))
        self.assertFalse(v['dismissal']['signal'])

    def test_yes_never_changes_profile_until_confirm(self):
        p = posting([PLAUSIBLE[1]])
        before = profile_mod.dumps(self.prof)
        profile_mod.save(self.prof)
        disk = (self.data / 'profile.json').read_text('utf-8')
        q = fit.view(self.prof, p)['questions'][0]
        v = fit.answer(self.prof, p, q['row_id'], 'yes', 'Ran a Rust service for the reporting team at Example Corp in 2022, used by 3 teams.')
        self.assertEqual((self.data / 'profile.json').read_text('utf-8'), disk)
        self.assertEqual(len(v['proposals']), 1)
        self.assertEqual(v['proposals'][0]['kind'], 'bullet')
        self.assertEqual(v['proposals'][0]['skill_hint'], 'rust')   # a placeholder; only a typed skill is added
        with self.assertRaises(fit.FitError):
            fit.answer(self.prof, p, q['row_id'], 'no')   # already answered
        added, new = fit.confirm(self.prof, p, q['row_id'], skill='Rust')
        saved = profile_mod.load()
        self.assertEqual(saved, new)
        self.assertEqual(len(added), 2)
        self.assertTrue(set(added) <= set(profile_mod.all_ids(saved)))
        self.assertFalse(set(added) & set(profile_mod.all_ids(self.prof)))
        texts = [b['text'] for r in saved['roles'] for b in r['bullets']]
        self.assertIn('Ran a Rust service for the reporting team at Example Corp in 2022, used by 3 teams.', texts)
        self.assertEqual(profile_mod.validate(saved), [])
        with self.assertRaises(fit.FitError):
            fit.confirm(saved, p, q['row_id'])   # once only
        self.assertEqual(before, profile_mod.dumps(self.prof))

    def test_no_answer_proposes_nothing_and_cannot_confirm(self):
        p = posting([PLAUSIBLE[0]])
        q = fit.view(self.prof, p)['questions'][0]
        v = fit.answer(self.prof, p, q['row_id'], 'no')
        self.assertEqual(v['proposals'], [])
        with self.assertRaises(fit.FitError):
            fit.confirm(self.prof, p, q['row_id'])

    def test_yes_needs_a_short_sentence(self):
        p = posting([PLAUSIBLE[0]])
        q = fit.view(self.prof, p)['questions'][0]
        for bad in ('', '   ', 'x' * 301):
            with self.assertRaises(fit.FitError):
                fit.answer(self.prof, p, q['row_id'], 'yes', bad)
        with self.assertRaises(fit.FitError):
            fit.answer(self.prof, p, q['row_id'], 'maybe')
        self.assertFalse((self.data / 'fit.json').exists())

    def test_persistence_and_atomic_file(self):
        p = posting([PLAUSIBLE[0], PLAUSIBLE[1]])
        q = fit.view(self.prof, p)['questions'][0]
        fit.answer(self.prof, p, q['row_id'], 'no')
        v = fit.view(self.prof, p)     # a fresh read from disk
        self.assertEqual(v['rows'][0]['answer']['answer'], 'no')
        self.assertEqual(len(v['questions']), 1)
        self.assertEqual([f.name for f in self.data.iterdir() if f.name.startswith('.fit-')], [])
        # another posting has its own counter
        self.assertEqual(fit.view(self.prof, posting([PLAUSIBLE[0]], pid='p2'))['max_asks'], 2)
        self.assertEqual(sorted(json.loads((self.data / 'fit.json').read_text('utf-8'))['postings']), ['p1'])


if __name__ == '__main__':
    unittest.main()
