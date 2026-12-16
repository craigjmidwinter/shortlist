"""Offline comparison. The reference filter is just a fixed demo answer key."""
try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core import match, profile, workmode


def reference_filter(job):
    return job['id'] in '1 2 3 4 5 6 7 8 9 10 11 12'.split()


def demo():
    p = profile.empty_profile()
    p['skills'] = [dict(id='s%d' % i, name=name, category='') for i, name in enumerate(['Python', 'SQL', 'Kubernetes'])]
    p['preferences'].update(seniority_floor='senior', comp_floor=120000,
                            skip_lists=dict(companies=[], titles=['sales', 'support'], keywords=['gambling']))
    jobs, labels = [], set()
    for i, line in enumerate((ROOT / 'tests/fixtures/fit-filter/jobs.tsv').read_text().splitlines(), 1):
        label, title, location, top, needs, reason = line.split('\t')
        assert reason and label in ('keep', 'drop')
        if label == 'keep':
            labels.add(str(i))
        jobs.append(dict(id=str(i), title=title, location=location, max_amount=int(top),
                         description='Requirements:\n- ' + needs.replace('|', '\n- ')))
    return p, jobs, labels


def measure():
    p, jobs, labels = demo()
    scored = match.rank(p, jobs, include_hidden=True)
    assert len(scored) == len(jobs)
    # Same Remote chip as the list, after the profile filter.
    kept = {r.posting_id for r in match.rank(p, jobs) if not r.below_floor and workmode.classify(r.posting, p)['mode'] == 'remote'}
    for expected in (labels, {j['id'] for j in jobs if reference_filter(j)}):
        tp = len(kept & expected)
        yield tp, len(kept - expected), len(expected - kept), tp / len(kept), tp / len(expected)


class FilterTest(unittest.TestCase):
    def test_floor_and_score_signals(self):
        p, jobs, _ = demo()
        self.assertFalse(profile.validate(p))
        band = dict(jobs[0], max_amount=None, description='Pay: $90,000 - $105,000')
        row = match.rank(p, [band])[0]
        self.assertTrue(row.below_floor)
        self.assertEqual(row.posting['max_amount'], 105000)
        self.assertIn('pay floor', ' '.join(row.reasons))
        partial = dict(jobs[0], description='Requirements\n- 5 years of Python')
        full, weak, missing = [match.rank(p, [job])[0] for job in (jobs[0], partial, jobs[-1])]
        self.assertGreater(full.score, weak.score)
        self.assertGreater(weak.score, missing.score)
        self.assertIn('count half', ' '.join(weak.reasons))
        self.assertIn('no evidence', ' '.join(missing.reasons))

    def test_demo(self):
        self.assertEqual(list(measure()), [(12, 2, 0, 12/14, 1)] * 2)


if __name__ == '__main__':
    print(list(measure()))
