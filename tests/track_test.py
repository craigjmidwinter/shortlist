try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import json, os, tempfile, unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from core import postings, track
from sources.base import Posting


class TrackTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, {'JOBKIT_DATA': tmp.name})
        env.start()
        self.addCleanup(env.stop)
        self.data = Path(tmp.name)
        self.a = postings.add(Posting('paste', 'a', 'Example Corp', 'Engineer', '', '', 'Build things A', ''), 'paste')[0].id
        self.b = postings.add(Posting('paste', 'b', 'Sample Labs', 'Analyst', '', '', 'Build things B', ''), 'paste')[0].id

    def test_status_flow_and_history_is_append_only(self):
        d1, d2 = date(2026, 12, 1), date(2026, 12, 3)
        track.set_status(self.a, 'picked', today=d1)
        r = track.set_status(self.a, 'applied', note='sent by hand', resume='Robin Example Resume.pdf',
                             cover='Robin Example Cover.pdf', today=d2)
        self.assertEqual(r['applied_on'], '2026-12-03')  # default today
        r = track.set_status(self.a, 'applied', applied_on='2026-12-02', today=d2)
        self.assertEqual(r['applied_on'], '2026-12-02')
        track.set_status(self.a, 'interviewing', today=d2)
        row = track.listing(d2)[0]
        self.assertEqual([h['status'] for h in row['history']], ['picked', 'applied', 'applied', 'interviewing'])
        self.assertEqual(row['history'][1]['note'], 'sent by hand')
        self.assertEqual((row['resume'], row['cover']), ('Robin Example Resume.pdf', 'Robin Example Cover.pdf'))
        before = json.loads(track.path().read_text('utf-8'))['records'][self.a]['history'][:2]
        track.set_note(self.a, 'call on Friday', today=d2)
        track.set_follow_up(self.a, '2026-12-10', today=d2)
        after = json.loads(track.path().read_text('utf-8'))['records'][self.a]['history']
        self.assertEqual(after[:2], before)
        self.assertEqual(len(after), 5)

    def test_archive_computed_on_read(self):
        track.set_status(self.a, 'applied', today=date(2026, 12, 1))
        track.set_status(self.b, 'interviewing', today=date(2026, 12, 1))
        rows = {r['posting_id']: r for r in track.listing(date(2026, 12, 21))}
        self.assertEqual(rows[self.a]['status'], 'applied')  # 20 quiet days
        rows = {r['posting_id']: r for r in track.listing(date(2026, 12, 22))}
        self.assertEqual((rows[self.a]['status'], rows[self.a]['archived']), ('archived', True))
        self.assertEqual(rows[self.a]['stored_status'], 'applied')
        self.assertEqual(rows[self.b]['status'], 'interviewing')  # only picked/applied archive
        self.assertEqual(json.loads(track.path().read_text('utf-8'))['records'][self.a]['status'], 'applied')
        track.set_note(self.a, 'still waiting', today=date(2026, 12, 22))  # touching un-archives
        row = [r for r in track.listing(date(2026, 12, 22)) if r['posting_id'] == self.a][0]
        self.assertFalse(row['archived'])

    def test_quiet_days_setting(self):
        track.set_status(self.a, 'picked', today=date(2026, 12, 1))
        self.assertEqual(track.archive_after_days(), 21)
        (self.data / 'settings.json').write_text('{"archive_after_days": 5}', 'utf-8')
        self.assertEqual(track.listing(date(2026, 12, 5))[0]['status'], 'picked')
        self.assertEqual(track.listing(date(2026, 12, 6))[0]['status'], 'archived')
        (self.data / 'settings.json').write_text('{"archive_after_days": "x"}', 'utf-8')
        self.assertEqual(track.archive_after_days(), 21)

    def test_follow_up_due(self):
        track.set_status(self.a, 'applied', today=date(2026, 12, 1))
        track.set_follow_up(self.a, '2026-12-08', today=date(2026, 12, 1))
        self.assertFalse(track.listing(date(2026, 12, 7))[0]['follow_up_due'])
        self.assertTrue(track.listing(date(2026, 12, 8))[0]['follow_up_due'])
        track.set_status(self.a, 'rejected', today=date(2026, 12, 8))
        self.assertFalse(track.listing(date(2026, 12, 9))[0]['follow_up_due'])
        track.set_follow_up(self.a, '', today=date(2026, 12, 9))
        self.assertEqual(track.listing(date(2026, 12, 9))[0]['follow_up_on'], '')

    def test_errors_are_plain(self):
        for call, code, word in [
            (lambda: track.set_status(self.a, 'hired'), 422, 'status must be one of'),
            (lambda: track.set_status('nope', 'applied'), 404, 'No posting'),
            (lambda: track.set_status(self.a, 'applied', applied_on='yesterday'), 422, 'date'),
            (lambda: track.set_status(self.a, 'applied', resume='../x.pdf'), 422, 'file name'),
            (lambda: track.set_status(self.a, 'applied', note='x' * 301), 422, 'too long'),
            (lambda: track.set_note(self.a, 'hi'), 404, 'not tracked'),
            (lambda: track.set_follow_up('nope', '2026-12-01'), 404, 'No posting'),
        ]:
            with self.assertRaises(track.TrackError) as cm:
                call()
            self.assertEqual(cm.exception.code, code)
            self.assertIn(word, str(cm.exception))
        track.set_status(self.a, 'picked')
        with self.assertRaises(track.TrackError):
            track.set_note(self.a, 'x' * 4001)
        with self.assertRaises(track.TrackError):
            track.set_follow_up(self.a, '2026-13-40')

    def test_mark_picked_once(self):
        self.assertIsNotNone(track.mark_picked(self.a, today=date(2026, 12, 1)))
        track.set_status(self.a, 'applied', today=date(2026, 12, 2))
        self.assertIsNone(track.mark_picked(self.a, today=date(2026, 12, 3)))
        self.assertEqual(track.listing(date(2026, 12, 3))[0]['status'], 'applied')


if __name__ == '__main__':
    unittest.main()
