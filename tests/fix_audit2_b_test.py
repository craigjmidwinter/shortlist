"""FIX-AUDIT2 bundle B: the right file and the right data. Invented fixture data only (Robin Example, Example Corp).

#11 one exported file per posting, and the applied record stores that file's path
#12 a knowledge-base upload writes the bullet bank only when the import is confirmed
#13 a bullet-bank.json that cannot be read is shown as empty, with a note, never a 500
#14 the bank keeps each line once
#18 the unplaced lines and the over-cap answers are kept in the data folder (0600), not only in the browser
"""
try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import base64, json, os, stat, sys, tempfile, unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))
from core import bullet_bank, paths, postings, profile as profile_mod, render_resume, review_lists, track
from server import app
from sources.base import Posting
from server_tailor_test import PROFILE, serve, call

KB = ROOT / 'tests' / 'fixtures' / 'kb-demo'


def kb_body():
    files = [f for f in sorted(KB.iterdir()) if f.is_file() and f.name != 'truth.json']
    return {'files': [{'filename': f.name, 'base64': base64.b64encode(f.read_bytes()).decode()} for f in files]}


class Base(unittest.TestCase):
    profile = True

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        env = mock.patch.dict(os.environ, {'JOBKIT_DATA': tmp.name})
        env.start()
        self.addCleanup(env.stop)
        if self.profile:
            (self.data / 'profile.json').write_text(PROFILE, 'utf-8')
        self.srv = serve()
        self.addCleanup(self.srv.shutdown)


def fake_export(doc, pdf):
    # stands in for the browser: a small PDF-shaped file that says which posting it was made for
    Path(pdf).write_bytes(b'%PDF-1.4 ' + fake_export.marker.encode())


class OneFilePerPosting(Base):
    """#11: two postings' exports never share a file, and an applied record points at its own posting's file."""

    def setUp(self):
        super().setUp()
        add = lambda ext, company: postings.add(Posting('fixture', ext, company, 'Backend Engineer', '', 'Springfield',
                                                        'Requirements\n- Python services', '2026-12-01'), 'paste')[0].id
        self.a, self.b = add('a1', 'Example Corp'), add('b1', 'Sample Labs')
        for target, value in (('export_pdf', fake_export), ('page_count', lambda pdf: 1)):
            p = mock.patch.object(render_resume, target, value)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(app, '_ats', lambda *a, **k: {'ran': False, 'note': 'not run in this test'})
        p.start()
        self.addCleanup(p.stop)

    def export(self, pid):
        fake_export.marker = pid
        st, body, _ = call(self.srv, '/api/postings/%s/export-untailored' % pid, 'POST')
        self.assertEqual(st, 200, body)
        return body

    def test_each_posting_keeps_its_own_file(self):
        a, b = self.export(self.a), self.export(self.b)
        self.assertEqual(a['file'], paths.out_folder(self.a) + '/Robin Example Resume.pdf')
        self.assertEqual(b['file'], paths.out_folder(self.b) + '/Robin Example Resume.pdf')
        self.assertEqual(a['name'], b['name'])          # the saved file keeps the plain name a recruiter sees
        self.assertNotEqual(a['url'], b['url'])
        # the second export did not replace the first: each link still gives its own posting's PDF
        self.assertEqual(call(self.srv, a['url'])[1], b'%PDF-1.4 ' + self.a.encode())
        self.assertEqual(call(self.srv, b['url'])[1], b'%PDF-1.4 ' + self.b.encode())
        folder = self.data / 'out' / paths.out_folder(self.a)
        self.assertEqual(stat.S_IMODE(folder.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE((folder / a['name']).stat().st_mode), 0o600)
        self.assertEqual(list((self.data / 'out').glob('.export-*')), [])   # no unmeasured file left behind

    def test_applied_record_stores_that_path(self):
        a, b = self.export(self.a), self.export(self.b)
        st, out, _ = call(self.srv, '/api/applications/%s/status' % self.a, 'POST', {'status': 'applied', 'resume': a['file']})
        self.assertEqual(st, 200, out)
        rec = next(x for x in track.listing() if x['posting_id'] == self.a)
        self.assertEqual(rec['resume'], a['file'])
        self.assertTrue((self.data / 'out' / rec['resume']).is_file())
        # a record can never point at another posting's file
        st, out, _ = call(self.srv, '/api/applications/%s/status' % self.a, 'POST', {'status': 'applied', 'resume': b['file']})
        self.assertEqual(st, 422, out)
        self.assertEqual(next(x for x in track.listing() if x['posting_id'] == self.a)['resume'], a['file'])
        # a bare file name (a record from before per-posting folders) is still accepted
        self.assertEqual(call(self.srv, '/api/applications/%s/status' % self.b, 'POST', {'status': 'applied', 'resume': 'Robin Example Resume.pdf'})[0], 200)

    def test_out_route_serves_only_posting_folders(self):
        out = self.data / 'out'
        (out / '.export-x').mkdir(parents=True)
        (out / '.export-x' / 'Robin Example Resume.pdf').write_bytes(b'%PDF-1.4 unmeasured')
        (out / 'p1' / 'deep').mkdir(parents=True)
        (out / 'p1' / 'deep' / 'a.pdf').write_bytes(b'%PDF-1.4 deep')
        (out / 'p1' / 'ok.pdf').write_bytes(b'%PDF-1.4 ok')
        (self.data / 'secret.pdf').write_bytes(b'%PDF-1.4 secret')
        os.symlink(self.data / 'secret.pdf', out / 'p1' / 'link.pdf')
        for bad in ('.export-x/Robin%20Example%20Resume.pdf', 'p1/deep/a.pdf', 'p1/..%2f..%2fsecret.pdf', 'p1/link.pdf',
                    'p1%5cok.pdf', 'p1/', '/p1/ok.pdf'):
            self.assertEqual(call(self.srv, '/api/out/' + bad)[0], 404, bad)
        self.assertEqual(call(self.srv, '/api/out/p1/ok.pdf')[1], b'%PDF-1.4 ok')

    def test_out_folder_is_one_plain_name(self):
        self.assertEqual(paths.out_folder('0123abcd4567ef89'), '0123abcd4567ef89')
        for odd in ('../x', 'a/b', '.hidden', 'x' * 80, 'a\\b', ''):
            f = paths.out_folder(odd)
            self.assertRegex(f, r'^p-[0-9a-f]{16}$', odd)


class BankOnConfirm(Base):
    """#12: reading a KB stages its bank; only the confirm (or the profile save that applies it) writes it."""
    profile = False

    def test_onboarding_confirm_writes_the_bank(self):
        st, draft, _ = call(self.srv, '/api/onboarding/extract', 'POST', kb_body())
        self.assertEqual(st, 200, draft)
        self.assertFalse(paths.bullet_bank_path().exists())
        staged = draft['bank_import']
        self.assertGreater(staged['count'], 0)
        self.assertEqual(set(staged), {'token', 'count'})        # the lines stay on the server
        # an upload that is never confirmed leaves the bank alone, even when a second upload follows
        st, again, _ = call(self.srv, '/api/onboarding/extract', 'POST', kb_body())
        self.assertFalse(paths.bullet_bank_path().exists())
        prof = {k: v for k, v in again.items() if k != 'unplaced'}
        st, out, _ = call(self.srv, '/api/onboarding/confirm', 'POST', prof)
        self.assertEqual(st, 200, out)
        self.assertNotIn('bank_import', profile_mod.load())
        self.assertEqual(len(bullet_bank.read()), again['bank_import']['count'])
        self.assertEqual(stat.S_IMODE(paths.bullet_bank_path().stat().st_mode), 0o600)
        self.assertFalse((self.data / 'bullet-bank.pending.json').exists())

    def test_a_stale_token_writes_nothing(self):
        st, first, _ = call(self.srv, '/api/onboarding/extract', 'POST', kb_body())
        call(self.srv, '/api/onboarding/extract', 'POST', kb_body())
        prof = {k: v for k, v in first.items() if k != 'unplaced'}
        self.assertEqual(call(self.srv, '/api/onboarding/confirm', 'POST', prof)[0], 200)
        self.assertFalse(paths.bullet_bank_path().exists())

    def test_profile_save_adds_a_reimported_bank(self):
        (self.data / 'profile.json').write_text(PROFILE, 'utf-8')
        bullet_bank.save(['Kept from before.'])
        st, draft, _ = call(self.srv, '/api/onboarding/extract', 'POST', kb_body())
        self.assertEqual(bullet_bank.read(), ['Kept from before.'])
        saved = profile_mod.load()
        saved['bank_import'] = draft['bank_import']
        st, out, _ = call(self.srv, '/api/profile', 'PUT', saved)
        self.assertEqual(st, 200, out)
        bank = bullet_bank.read()
        self.assertEqual(bank[0], 'Kept from before.')
        self.assertEqual(len(bank), 1 + draft['bank_import']['count'])
        self.assertNotIn('bank_import', profile_mod.load())


class CorruptAndDedupe(Base):
    """#13 and #14."""

    def test_corrupt_bank_reads_as_empty_with_a_note(self):
        for junk in ('{not json', '{"a": 1}', '\xff'):
            paths.bullet_bank_path().write_text(junk, 'latin-1')
            st, page, _ = call(self.srv, '/api/common-gaps', 'POST', {'ids': [], 'action': 'bank', 'offset': 0})
            self.assertEqual(st, 200, page)
            self.assertEqual((page['lines'], page['total']), ([], 0))
            self.assertEqual(page['error'], bullet_bank.UNREADABLE)
            st, gaps, _ = call(self.srv, '/api/common-gaps', 'POST', {'ids': []})
            self.assertEqual(st, 200, gaps)
            self.assertEqual(gaps['bank']['error'], bullet_bank.UNREADABLE)
        # writing a new bank keeps the unreadable file aside instead of losing it
        bullet_bank.save(['Built reports.'])
        self.assertEqual(bullet_bank.read(), ['Built reports.'])
        self.assertTrue((self.data / 'bullet-bank.corrupt.json').exists())
        self.assertNotIn('error', bullet_bank.page())

    def test_bank_is_deduped_on_save(self):
        bullet_bank.save(['Built reports.', 'built  reports.', 'Wrote tests.', 'Built reports.', '', 3])
        self.assertEqual(json.loads(paths.bullet_bank_path().read_text('utf-8')), ['Built reports.', 'Wrote tests.'])
        token = bullet_bank.stage(['Wrote tests.', 'Ran the build.', 'Ran the build.'])['token']
        bullet_bank.commit(token)
        self.assertEqual(bullet_bank.read(), ['Built reports.', 'Wrote tests.', 'Ran the build.'])
        self.assertIsNone(bullet_bank.commit(token))          # a token is used once

    def test_an_old_bank_with_copies_reads_once(self):
        paths.bullet_bank_path().write_text(json.dumps(['A.', 'A.', 'B.']), 'utf-8')
        self.assertEqual(bullet_bank.page()['total'], 2)


class ReviewListsKept(Base):
    """#18: the lists are kept in the data folder, so a reload or a second browser has them."""

    def test_put_and_get_round_trip(self):
        self.assertEqual(call(self.srv, '/api/review-lists')[1], {'unplaced': [], 'over_cap': []})
        lines = [{'section': 'Experience', 'text': 'Ran the Springfield office move.'},
                 {'section': 'Notes — over cap', 'text': 'x' * 400, 'over_cap': True},
                 {'section': 'Experience', 'text': 'Ran the Springfield office move.'}]
        st, out, _ = call(self.srv, '/api/review-lists', 'PUT', {'unplaced': lines})
        self.assertEqual(st, 200, out)
        got = call(self.srv, '/api/review-lists')[1]
        self.assertEqual(got['unplaced'], lines[:2])
        self.assertEqual(got['over_cap'], [])
        self.assertEqual(stat.S_IMODE(review_lists.path().stat().st_mode), 0o600)
        self.assertEqual(review_lists.path().parent, paths.data_dir())
        self.assertEqual(call(self.srv, '/api/review-lists', 'PUT', {'unplaced': 'nope'})[0], 422)
        self.assertEqual(call(self.srv, '/api/review-lists', 'PUT', {'other': []})[0], 422)

    def test_import_history_apply_keeps_over_cap_answers(self):
        item = dict(file='fit-answers.json', key='k1', question='Why Example Corp?', text='y' * 350, reason='over cap', detail=0)
        with mock.patch('core.import_history.apply', return_value=dict(counts={}, details=['x'], over_cap=[item], token='t')):
            st, out, _ = call(self.srv, '/api/import-history/apply', 'POST', {'files': {}, 'token': 't'})
        self.assertEqual(st, 200, out)
        kept = call(self.srv, '/api/review-lists')[1]['over_cap']
        self.assertEqual(kept, [{k: v for k, v in item.items() if k != 'detail'}])
        # removing one (it was edited) keeps the other list as it was
        call(self.srv, '/api/review-lists', 'PUT', {'unplaced': [{'section': 'S', 'text': 'T'}]})
        call(self.srv, '/api/review-lists', 'PUT', {'over_cap': []})
        got = call(self.srv, '/api/review-lists')[1]
        self.assertEqual((got['over_cap'], got['unplaced']), ([], [{'section': 'S', 'text': 'T'}]))

    def test_unreadable_lists_read_as_empty(self):
        review_lists.path().write_text('{oops', 'utf-8')
        got = call(self.srv, '/api/review-lists')[1]
        self.assertEqual((got['unplaced'], got['over_cap']), ([], []))
        self.assertIn('could not be read', got['error'])

    def test_the_page_keeps_no_review_list_in_the_browser(self):
        for f in (ROOT / 'web').glob('*.js'):
            text = f.read_text('utf-8')
            self.assertNotRegex(text, r"store\.set\('jobkit-unplaced'", f.name)


if __name__ == '__main__':
    unittest.main()
