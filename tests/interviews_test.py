try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import json, os, tempfile, unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from core import interviews, postings, track
from sources.base import Posting

TODAY = date(2026, 12, 10)


class InterviewsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, {'JOBKIT_DATA': tmp.name})
        env.start()
        self.addCleanup(env.stop)
        self.pid = postings.add(Posting('paste', 'a', 'Example Corp', 'Engineer', '', '', 'Build things', ''), 'paste')[0].id

    def add(self, **kw):
        body = {'kind': 'phone screen', 'scheduled_on': '2026-12-15', 'with': 'Robin Example'}
        body.update(kw)
        return interviews.add_round(self.pid, body, today=TODAY)

    def test_add_edit_delete_and_persistence(self):
        r = self.add(prep='Read the posting')['round']
        self.assertTrue(r['id'].startswith('iv-'))
        self.assertEqual((r['outcome'], r['questions'], r['debrief']), ('pending', [], ''))
        e = interviews.edit_round(r['id'], {'outcome': 'passed', 'debrief': 'Went well', 'questions': ['Why us?', ' ', 'Tell me about a bug']}, today=TODAY)
        self.assertEqual((e['outcome'], e['prep'], e['questions']), ('passed', 'Read the posting', ['Why us?', 'Tell me about a bug']))
        self.assertEqual(e['with'], 'Robin Example')  # untouched fields are kept
        again = interviews.listing(today=TODAY)
        self.assertEqual([x['id'] for x in again], [r['id']])
        self.assertEqual(again[0]['title'], 'Engineer')
        self.assertEqual(again[0]['company'], 'Example Corp')
        self.assertTrue(json.loads(interviews.path().read_text('utf-8'))['postings'][self.pid])
        self.assertTrue(interviews.delete_round(r['id']))
        self.assertEqual(interviews.listing(today=TODAY), [])
        with self.assertRaises(interviews.InterviewError) as c:
            interviews.delete_round(r['id'])
        self.assertEqual(c.exception.code, 404)

    def test_rounds_are_appended_not_dropped(self):
        a = self.add()['round']['id']
        b = self.add(kind='onsite', scheduled_on='2026-12-12')['round']['id']
        interviews.edit_round(a, {'with': 'Someone Else'}, today=TODAY)
        got = interviews.listing(today=TODAY)
        self.assertEqual([x['id'] for x in got], [b, a])  # sorted by date
        self.assertEqual(len(got), 2)

    def test_validation_errors(self):
        bad = [({'kind': 'chat'}, 'kind'), ({'scheduled_on': '12/15'}, 'date'), ({'scheduled_on': '2026-02-30'}, 'date'),
               ({'scheduled_time': '25:00'}, 'time'), ({'outcome': 'won'}, 'outcome'),
               ({'questions': 'Why?'}, 'questions'), ({'with': 'x' * 201}, 'too long'), ({'prep': 'x' * 4001}, 'too long'),
               ({'debrief': 'x' * 4001}, 'too long'), ({'questions': ['q'] * 21}, 'Too many'), ({'questions': ['q' * 201]}, 'at most')]
        for body, word in bad:
            with self.assertRaises(interviews.InterviewError, msg=str(body)) as c:
                self.add(**body)
            self.assertEqual(c.exception.code, 422)
            self.assertIn(word, str(c.exception))
        with self.assertRaises(interviews.InterviewError):
            interviews.add_round(self.pid, {'scheduled_on': '2026-12-15'}, today=TODAY)  # no kind
        with self.assertRaises(interviews.InterviewError):
            interviews.add_round(self.pid, ['x'], today=TODAY)
        self.assertEqual(interviews.listing(today=TODAY), [])
        self.add(questions=['q' * 200] * 20, scheduled_time='09:30')  # at the caps is fine

    def test_edit_validates_and_keeps_round(self):
        r = self.add()['round']['id']
        with self.assertRaises(interviews.InterviewError):
            interviews.edit_round(r, {'outcome': 'won'}, today=TODAY)
        with self.assertRaises(interviews.InterviewError) as c:
            interviews.edit_round('iv-nope', {'outcome': 'passed'}, today=TODAY)
        self.assertEqual(c.exception.code, 404)
        self.assertEqual(interviews.listing(today=TODAY)[0]['outcome'], 'pending')

    def test_unknown_posting(self):
        with self.assertRaises(interviews.InterviewError) as c:
            interviews.add_round('nope', {'kind': 'other', 'scheduled_on': '2026-12-15'}, today=TODAY)
        self.assertEqual(c.exception.code, 404)

    def test_upcoming_and_overdue_computed_on_read(self):
        soon = self.add(scheduled_on='2026-12-13')['round']
        today_r = self.add(scheduled_on='2026-12-10')['round']
        past = self.add(scheduled_on='2026-12-01')['round']
        by = {x['id']: x for x in interviews.listing(today=TODAY)}
        self.assertEqual((by[soon['id']]['upcoming'], by[soon['id']]['days_until'], by[soon['id']]['overdue_debrief']), (True, 3, False))
        self.assertEqual((by[today_r['id']]['upcoming'], by[today_r['id']]['days_until']), (True, 0))
        self.assertEqual((by[past['id']]['upcoming'], by[past['id']]['days_until'], by[past['id']]['overdue_debrief']), (False, None, True))
        interviews.edit_round(past['id'], {'debrief': 'Done'}, today=TODAY)
        self.assertFalse({x['id']: x for x in interviews.listing(today=TODAY)}[past['id']]['overdue_debrief'])
        later = {x['id']: x for x in interviews.listing(today=date(2026, 12, 20))}
        self.assertFalse(later[soon['id']]['upcoming'])
        self.assertTrue(later[soon['id']]['overdue_debrief'])
        self.assertNotIn('upcoming', json.loads(interviews.path().read_text('utf-8'))['postings'][self.pid][0])

    def test_suggested_status_only_when_applied(self):
        self.assertIsNone(self.add()['suggested_status'])
        track.set_status(self.pid, 'applied', today=TODAY)
        res = self.add()
        self.assertEqual(res['suggested_status'], 'interviewing')
        self.assertEqual(track.listing(today=TODAY)[0]['stored_status'], 'applied')  # never changed automatically
        track.set_status(self.pid, 'interviewing', today=TODAY)
        self.assertIsNone(self.add()['suggested_status'])

    def test_atomic_write_leaves_no_temp_files(self):
        self.add()
        names = [p.name for p in interviews.path().parent.iterdir()]
        self.assertFalse([n for n in names if n.startswith('.interviews-')])


if __name__ == '__main__':
    unittest.main()
