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

from core import profile, ranking

FIX = Path(__file__).resolve().parent.parent / 'fixtures' / 'robin-profile.json'


def cand(title='Director of Engineering', desc='', **kw):
    return dict({'title': title, 'company': 'Acme', 'description': desc, 'ml_fit_score': 0, 'hands_on_score': 0}, **kw)


class Base(unittest.TestCase):
    floor = 'director'

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = patch.dict(os.environ, {'JOBKIT_DATA': self.tmp.name})
        env.start()
        self.addCleanup(env.stop)
        data = json.loads(FIX.read_text('utf-8'))
        data['preferences']['seniority_floor'] = self.floor
        profile.save(data)


class ScoreTest(Base):

    def setUp(self):
        super().setUp()
        p = patch.object(ranking, 'remote_signal', return_value=0.0)
        p.start()
        self.addCleanup(p.stop)

    def test_total_is_the_sum_of_named_terms_and_fit_score_is_that_total(self):
        c = cand(ml_fit_score=2, hands_on_score=3)
        bd = ranking.score_breakdown(c)
        self.assertEqual(bd['total'], sum((p for _l, p in bd['terms'])))
        self.assertEqual(ranking.fit_score(c), bd['total'])
        self.assertEqual(bd['total'], 3.5)
        self.assertEqual(bd['version'], ranking.SCORE_VERSION)
        self.assertIn('ML infra fit +2', bd['reasons'])

    def test_axis_weights_come_from_the_profile(self):
        data = json.loads(FIX.read_text('utf-8'))
        data['preferences']['scoring_axes'] = [{'id': 'hands-on', 'label': 'Hands-on', 'weight': 1}]
        profile.save(data)
        self.assertEqual(ranking.fit_score(cand(hands_on_score=3)), 3.0)

    def test_below_the_level_in_the_body_under_a_leadership_title(self):
        c = cand(desc='You bring 2-3 years of experience in software engineering.')
        gap = ranking.seniority_gap(c)
        self.assertEqual(gap[0], 'below')
        self.assertEqual(ranking.fit_score(c), -ranking.SENIORITY_GAP_PENALTY)
        self.assertTrue(ranking.score_breakdown(c)['red_flags'])

    def test_below_by_title_word(self):
        self.assertEqual(ranking.seniority_gap(cand(title='Associate Engineering Manager'))[0], 'below')

    def test_above_the_level_by_title_and_years(self):
        self.assertEqual(ranking.seniority_gap(cand(title='Chief Technology Officer'))[0], 'above')
        self.assertEqual(ranking.seniority_gap(cand(title='SVP, Engineering'))[0], 'above')
        self.assertEqual(ranking.seniority_gap(cand(desc='Requires 20+ years of engineering experience.'))[0], 'above')

    def test_a_normal_director_posting_has_no_gap(self):
        c = cand(desc='10+ years in software engineering, including 5+ years in engineering leadership. Lead a team of 40 engineers. Founded 20 years ago, we run a 3 year roadmap.')
        self.assertIsNone(ranking.seniority_gap(c))
        self.assertEqual(ranking.fit_score(c), 0)

    def test_vp_and_head_of_are_not_above(self):
        for t in ('VP of Engineering', 'Head of Platform', 'Vice President, Software Engineering'):
            self.assertIsNone(ranking.seniority_gap(cand(title=t)), t)

    def test_years_far_from_a_requirement_are_ignored(self):
        self.assertIsNone(ranking.required_years('We were founded 25 years ago.'))
        self.assertEqual(ranking.required_years('Requires 8-12 years of software experience'), 12)

    def test_the_penalty_ranks_down_inside_a_band_and_never_gates(self):
        good, gapped = (cand(title='Director A'), cand(title='Director B', desc='needs 2 years of experience'))
        self.assertLess(ranking.rank_key(good), ranking.rank_key(gapped))
        self.assertEqual(ranking.seniority_band(good), ranking.seniority_band(gapped))
        self.assertEqual(len(ranking.worth_attention([good, gapped], n=None)), 2)

    def test_unstamped_rows_read_as_the_previous_version(self):
        self.assertEqual(ranking.UNSTAMPED_VERSION, 'fit-score@1')
        self.assertNotEqual(ranking.SCORE_VERSION, ranking.UNSTAMPED_VERSION)


class FloorTest(Base):
    floor = 'senior'

    def test_the_floor_hides_titles_below_it(self):
        junior, senior, director = cand(title='Junior Developer'), cand(title='Senior Developer'), cand(title='Director of Engineering')
        self.assertEqual(ranking.seniority_band(junior), ranking.BAND_HIDDEN)
        self.assertEqual(ranking.seniority_band(senior), 0)
        got = ranking.worth_attention([junior, senior, director], n=None)
        self.assertEqual({c['title'] for c in got}, {'Senior Developer', 'Director of Engineering'})

    def test_no_floor_hides_nothing_and_flags_no_gap(self):
        data = json.loads(FIX.read_text('utf-8'))
        data['preferences']['seniority_floor'] = ''
        profile.save(data)
        c = cand(title='Junior Developer')
        self.assertEqual(ranking.seniority_band(c), 0)
        self.assertIsNone(ranking.seniority_gap(c))

    def test_profile_skip_lists_hide_postings(self):
        hidden = [cand(title='Senior Developer', company='Sample Skip Co'), cand(title='Senior Developer intern'),
                  cand(title='Senior Developer', desc='This role is unpaid.')]
        ok = cand(title='Senior Developer')
        self.assertEqual(ranking.worth_attention(hidden + [ok], n=None), [ok])

    def test_comp_floor_and_branch_ranks_read_the_profile(self):
        from core import scoring
        self.assertEqual(scoring.comp_floor(), 100000)
        self.assertTrue(scoring.below_comp_floor({'description': 'Pay: $80,000 - $95,000 CAD'}))
        self.assertFalse(scoring.below_comp_floor({'description': 'Pay: $90,000 - $130,000'}))
        self.assertEqual(ranking.branch_rank('backend'), 1)
        self.assertEqual(ranking.branch_rank('unknown'), ranking.RANK_OTHER)
        self.assertEqual(ranking.branch_weight('platform'), 0.8)


if __name__ == '__main__':
    unittest.main()
