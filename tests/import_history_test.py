"""Local synthetic migration tests, including the HTTP gate without a listening socket."""
try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core import fitq, import_history as imp, interviews, postings, profile, track
from server import app

FIX = ROOT / 'tests/fixtures/import-history'


class ImportHistory(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        env = mock.patch.dict(os.environ, JOBKIT_DATA=tmp.name)
        env.start()
        self.addCleanup(env.stop)
        self.files = {f.name: f.read_text().replace('OVERSIZE', 'x' * (fitq.MAX_TEXT + 1)) for f in FIX.iterdir()}

    def run_import(self):
        return imp.apply(self.files, imp.preview(self.files)['token'])

    def test_pipeline(self):
        result = self.run_import()
        self.assertEqual(result['counts']['other'], 2)
        self.assertEqual(result['counts']['needs review'], 1)
        self.assertIn('Line 20 — needs review: 6 cells', str(result))
        self.assertIn('Discovered left empty', str(result))
        self.assertEqual(sum(result['statuses'].values()), 13)
        rows = {r['imported_status']: r['status'] for r in track.listing()}
        self.assertEqual(rows, {'applied': 'applied', 'screening': 'interviewing', 'interviewing': 'interviewing',
                                'rejected': 'rejected', 'withdrawn': 'withdrawn', 'tailored': 'picked',
                                'queued': 'picked', 'skipped': 'dismissed', 'dismissed': 'dismissed',
                                'archived': 'closed', 'parked': 'other', '': 'other'})
        jobs = postings.load_all()
        self.assertEqual(len(jobs), 13)
        self.assertTrue(all(p.origin == 'import' and not p.url for p in jobs))
        self.assertFalse(any(r['applied_on'] for r in track.listing()))
        self.assertEqual(jobs[-1].discovered, '')
        self.assertEqual(jobs[0].discovered, '2026-03-02')

    def pick_ids(self):
        handler = object.__new__(app.Handler)
        handler.path = '/api/picks?include_skipped=1'
        handler._send = mock.Mock()
        handler._picks_list()
        code, body = handler._send.call_args.args
        self.assertEqual(code, 200)
        return {r['posting_id'] for r in body['picks']}

    def test_imported_tracking_only(self):
        self.run_import()
        self.assertTrue({'dismissed', 'applied', 'closed'} <= {r['status'] for r in track.listing()})
        self.assertEqual(self.pick_ids(), set())

    def test_tracking_filters_normal_postings(self):
        profile.save(profile.empty_profile())
        jobs = {s: postings.add_from_text('Example role ' + s) for s in track.STATUSES}
        for status, job in jobs.items():
            track.set_status(job.id, status)
        self.assertEqual(self.pick_ids(), {jobs['picked'].id, jobs['other'].id})

    def test_large_pipeline_reuses_rankings(self):
        profile.save(profile.empty_profile())
        normal = [postings.add_from_text(f'Example role {i}') for i in range(3)]
        track.mark_picked(normal[0].id)
        expected = {p.id for p in normal}
        self.assertEqual(self.pick_ids(), expected)
        before = app.rankcache.load()['fingerprint']
        mix = ['dismissed'] * 161 + ['archived'] * 60 + ['applied'] * 40 + ['queued'] * 17
        mix += ['rejected'] * 9 + ['interviewing'] * 3 + ['withdrawn']
        header = self.files[imp.PIPE].splitlines(keepends=True)[:6]
        self.files = {imp.PIPE: ''.join(header) + ''.join(
            f'| Example Corp {i} | Engineer | 2026-03-02 | {status} | `jobs/example-{i}` |\n'
            for i, status in enumerate(mix))}
        self.assertEqual(self.run_import()['counts']['new'], 291)
        with mock.patch.object(app, '_ranked_rows') as rank:
            self.assertEqual(self.pick_ids(), expected)
            rank.assert_not_called()
        self.assertEqual(app.rankcache.load()['fingerprint'], before)

    def test_interviews(self):
        counts = self.run_import()['counts']
        self.assertEqual((counts['attached'], counts['not attached']), (5, 2))
        jobs = postings.load_all()
        rounds = interviews._load()
        self.assertEqual([len(rounds[j.id]) for j in jobs[:4]], [1, 1, 2, 1])
        first = rounds[jobs[0].id][0]
        self.assertEqual(first['id'], 'northwind-backend-screen')
        self.assertEqual(first['scheduled_time'], '09:00')
        self.assertEqual(first['with'], 'Talent partner')
        self.assertEqual(first['kind'], 'phone screen')
        self.assertIn('America/Chicago', first['prep'])
        self.assertIn('unconfirmed', first['prep'])
        self.assertEqual(first['outcome'], 'pending')
        self.assertIn('interview (round 1)', rounds[jobs[2].id][0]['prep'])
        self.assertEqual(rounds[jobs[2].id][0]['kind'], 'other')

    def test_limits_and_deny(self):
        shutil.copyfile(FIX.parent / 'kb-demo/claims.json', self.data / 'claims.json')
        self.files[imp.FIT] = self.files[imp.FIT].replace('Led quarterly upgrades', 'Led 50 engineers during upgrades')
        self.files[imp.EVENTS] = self.files[imp.EVENTS].replace('Intro call', 'x' * interviews.MAX_TEXT)
        result = self.run_import()
        self.assertIn('rejected: Deny list', str(result))
        self.assertIn('too long', str(result))
        self.assertEqual(result['counts']['over cap'], 1)
        self.assertEqual(len(profile.load()['answers']), 5)
        self.assertNotIn('50 engineers', profile.export_text())
        self.assertNotIn('x' * fitq.MAX_TEXT, profile.export_text())
        self.assertEqual(sum(map(len, interviews._load().values())), 4)

    def test_over_cap_edit_data(self):
        long_text = 'y' * 350
        self.files[imp.STANDING] += '\n## Example question\n' + long_text
        preview = imp.preview(self.files)
        fit = json.loads(self.files[imp.FIT])['answers'][-1]
        for item in preview['over_cap']:
            self.assertIn(item['question'] + ' — over cap', preview['details'][item['detail']])
        self.assertEqual([{k: v for k, v in item.items() if k != 'detail'} for item in preview['over_cap']], [
            dict(file=imp.FIT, key=fit['key'], question=fit['rounds'][0]['asked'],
                 text='x' * 301, reason='over cap'),
            dict(file=imp.STANDING, key=imp.STANDING + '::example question', question='Example question',
                 text=long_text, reason='over cap')])
        result = self.run_import()
        self.assertEqual(result['over_cap'], preview['over_cap'])
        self.assertEqual(result['counts']['over cap'], 2)
        for item in result['over_cap']:
            self.assertNotIn(item['text'], str(profile.load()['answers']))

    def test_answers(self):
        result = self.run_import()
        self.assertEqual(result['counts']['skipped'], 3)
        self.assertIn('skipped: instruction, not an answer', str(result))
        bank = fitq.user_answers(profile.load())
        self.assertEqual(len(bank), 6)
        a = bank[0]
        self.assertEqual(a['question'], 'Which streaming system, and what scale?')
        self.assertTrue(a['text'].startswith('I ran a demo'))
        self.assertEqual(a['added'], '2026-03-04')
        self.assertEqual(a['posting_id'], postings.load_all()[0].id)
        self.assertEqual([a['question'] for a in bank[2:]], ['Most significant accomplishment',
                         'Truthfulness attestations and certification checkboxes', 'Street address (forms only)', 'On-call'])
        self.assertIn('\n\nShort version:', bank[2]['text'])
        self.assertIn('\nCity: Sampletown\nRegion:', bank[4]['text'])
        self.assertNotIn('**', bank[5]['text'])
        self.assertNotIn('Submit every pick', str(bank))
        self.assertIn('team-size — skipped', str(result))
        self.assertIn('pager — skipped', str(result))

    def test_repeat_and_change(self):
        self.assertEqual(self.run_import()['counts']['new'], 24)
        def snapshot():
            return {p.name: p.read_bytes() for p in self.data.iterdir() if p.is_file()}

        before = snapshot()
        backups = list(self.data.glob('before-import-*'))
        repeat = self.run_import()
        self.assertEqual((repeat['counts']['new'], repeat['counts']['updated']), (0, 0))
        self.assertIsNone(repeat['backup'])
        self.assertIn('Nothing to change', repeat['note'])
        self.assertEqual(list(self.data.glob('before-import-*')), backups)
        self.assertEqual(snapshot(), before)
        self.files[imp.PIPE] = self.files[imp.PIPE].replace('| screening |', '| rejected |')
        self.assertEqual(self.run_import()['counts']['updated'], 1)
        self.assertEqual(len(postings.load_all()), 13)
        row = next(r for r in track.listing() if r['company'] == 'Bluefjord Labs')
        self.assertEqual([h['status'] for h in row['history']], ['interviewing', 'rejected'])
        self.assertEqual(len(profile.load()['answers']), 6)
        self.assertEqual(sum(map(len, interviews._load().values())), 5)

    def test_renamed_slug_and_malformed_rows(self):
        self.run_import()
        table = self.files[imp.PIPE].replace('Northwind Widgets', 'NORTHWIND    widgets').replace(
            'northwind-widgets-senior-backend-engineer', 'northwind-widgets-senior-backend')
        self.files = {imp.PIPE: table}
        self.assertEqual(self.run_import()['counts']['new'], 0)
        self.assertEqual(self.run_import()['counts']['updated'], 0)
        self.assertEqual(len(postings.load_all()), 13)
        self.files[imp.PIPE] = table.replace('| screening |', '| 2026-03-04 |').replace(
            '`jobs/grainline-backend-developer`', 'jobs/grainline-backend-developer')
        self.assertEqual(imp.preview(self.files)['counts']['needs review'], 3)

    def test_answers_before_jobs(self):
        table = self.files[imp.PIPE]
        data = json.loads(self.files[imp.FIT])
        rounds = data['answers'][0]['rounds']
        rounds[0]['answer'] = rounds[1]['answer']
        rounds[1]['answer'] = data['answers'][1]['rounds'][0]['answer']
        rounds[1]['declined'] = 'Prefer not to say for this role.'
        self.files = {imp.FIT: json.dumps(data)}
        self.assertEqual(self.run_import()['counts']['new'], 2)
        first = profile.load()['answers'][0]
        self.assertFalse(first.get('posting_id'))
        self.assertEqual(first['question'], rounds[1]['asked'])
        self.assertEqual(first['text'], rounds[0]['answer'])
        self.assertEqual(first['added'], '2026-03-04')
        self.files[imp.PIPE] = table
        self.assertEqual(self.run_import()['groups'][imp.FIT]['updated'], 2)
        self.assertEqual(len(profile.load()['answers']), 2)

    def test_preview_and_backup(self):
        profile.save(profile.empty_profile())
        def manifest():
            return {p.name: p.read_bytes() for p in self.data.iterdir()}
        before = manifest()
        result = imp.preview(self.files)
        with self.assertRaises(ValueError):
            imp.apply({imp.PIPE: self.files[imp.PIPE]}, result['token'])
        self.assertEqual(manifest(), before)
        replace = os.replace
        def check(src, dst):
            self.assertEqual(Path(src).parent, Path(dst).parent)
            if Path(dst).parent == self.data:
                self.assertEqual(next(self.data.glob('before-import-*/profile.json')).read_bytes(), before['profile.json'])
            replace(src, dst)
        with mock.patch.object(os, 'replace', side_effect=check):
            backup = Path(imp.apply(self.files, result['token'])['backup'])
        self.assertEqual(stat.S_IMODE(backup.stat().st_mode), 0o700)
        self.assertEqual(len(list(self.data.rglob('*'))), 6)
        for f in self.data.rglob('*'):
            if f.is_file():
                self.assertEqual(stat.S_IMODE(f.stat().st_mode), 0o600)
        with self.assertRaises(ValueError):
            imp.apply(self.files, result['token'])

    def test_gate(self):
        handler = object.__new__(app.Handler)
        handler.server = mock.Mock(server_address=('127.0.0.1', 8787))
        handler.command = 'POST'
        handler.headers = {'Host': '127.0.0.1:8787', 'Content-Type': 'application/json'}
        handler._refuse = mock.Mock()
        for action in ('preview', 'apply'):
            handler.path = '/api/import-history/' + action
            handler.do_POST()
            self.assertEqual(handler._refuse.call_args.args[0], 401)
            handler._refuse.reset_mock()

    def test_confirm_route(self):
        handler = object.__new__(app.Handler)
        handler.server = mock.Mock(server_address=('127.0.0.1', 8787))
        handler.command = 'POST'
        handler.headers = {'Host': '127.0.0.1:8787', 'Content-Type': 'application/json', app.TOKEN_HEADER: app.TOKEN}
        handler._send = mock.Mock()
        body = {'files': self.files}
        handler._json_body = lambda: body
        handler.path = '/api/import-history/preview'
        handler.do_POST()
        code, result = handler._send.call_args.args
        self.assertEqual(code, 200)
        handler.path = '/api/import-history/apply'
        handler.do_POST()
        self.assertEqual(handler._send.call_args.args[0], 400)
        self.assertFalse(list(self.data.iterdir()))
        body['token'] = result['token']
        handler.do_POST()
        self.assertEqual(handler._send.call_args.args[0], 200)
        self.assertEqual(len(track.listing()), 13)

    def test_no_network(self):
        self.assertNotRegex(Path(imp.__file__).read_text(), r'(?m)^(?:from|import) .*\b(?:http|urllib|socket|requests)\b')

    @unittest.skipUnless(shutil.which('node'), 'needs node')
    def test_upload_ui(self):
        subprocess.run(['node', str(ROOT / 'tests/js/import_history.test.js')], check=True, timeout=15)
