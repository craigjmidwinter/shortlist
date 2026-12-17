try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import base64, copy, json, os, shutil, sys, tempfile, threading, unittest, urllib.request, urllib.error, zipfile, io
from unittest.mock import patch
from pathlib import Path

DATA = tempfile.mkdtemp()
TEST_DATA_DIR = DATA   # tests/isolation.py points the data folder here for each test
from http.server import ThreadingHTTPServer
from core import extract, profile as profile_mod
from server import app

FIX = Path(__file__).resolve().parent / 'fixtures' / 'onboarding'
HAVE_PDF = bool(extract.pdf_reader())   # the pdftotext program, or else pypdf

OK_FILES = ['resume.txt', 'resume.docx', 'linkedin-profile.txt', 'linkedin-export.zip']
if HAVE_PDF:
    OK_FILES += ['resume.pdf', 'linkedin-profile.pdf']


def b64(name, data=None):
    return {'filename': name, 'base64': base64.b64encode(data if data is not None else (FIX / name).read_bytes()).decode()}


class OnboardingTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = 'http://127.0.0.1:%d' % cls.srv.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def setUp(self):
        p = profile_mod.profile_path()
        if p.exists():
            p.unlink()

    def post(self, path, body, headers=None):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        req = urllib.request.Request(self.base + path, data=data, method='POST',
                                     headers=dict(headers or {'Content-Type': 'application/json'}, **{'X-Jobkit-Token': app.TOKEN}))
        try:
            r = urllib.request.urlopen(req)
            return r.status, json.load(r)
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def extract(self, *names):
        return self.post('/api/onboarding/extract', {'files': [b64(n) for n in names]})

    def check_draft(self, d, name):
        d = {k: v for k, v in d.items() if k != 'unplaced'}  # review-screen extra, not part of the profile
        self.assertEqual(profile_mod.validate(d), [], name)
        self.assertEqual(d['contact']['name'], 'Robin Example', name)
        self.assertEqual(d['contact']['email'], 'robin@example.com', name)
        self.assertEqual(len(d['roles']), 2, name)
        self.assertEqual({r['company'] for r in d['roles']}, {'Example Corp', 'Sample Labs'}, name)
        self.assertTrue({'Python', 'SQL'} <= {s['name'] for s in d['skills']}, name)
        self.assertEqual(len(d['education']), 1, name)
        self.assertIn('Springfield', d['education'][0]['school'], name)
        self.assertTrue(all(r['id'] and all(b['id'] for b in r['bullets']) for r in d['roles']), name)

    def test_each_fixture_extracts_to_valid_draft_via_api(self):
        for n in OK_FILES:
            code, d = self.extract(n)
            self.assertEqual(code, 200, n)
            self.check_draft(d, n)
        self.assertEqual(os.listdir(DATA), [])

    def test_loose_csvs(self):
        names = ['Profile.csv', 'Email Addresses.csv', 'Positions.csv', 'Education.csv', 'Skills.csv']
        d = extract.extract_files([(n, (FIX / n).read_bytes()) for n in names])
        self.check_draft(d, 'loose csvs')

    def test_multipart_upload(self):
        b = 'XBOUNDARYX'
        body = ('--%s\r\nContent-Disposition: form-data; name="file"; filename="resume.txt"\r\n'
                'Content-Type: text/plain\r\n\r\n' % b).encode() + (FIX / 'resume.txt').read_bytes() + \
               ('\r\n--%s--\r\n' % b).encode()
        code, d = self.post('/api/onboarding/extract', body, {'Content-Type': 'multipart/form-data; boundary=' + b})
        self.assertEqual(code, 200)
        self.check_draft(d, 'multipart')

    def test_merge_resume_and_export(self):
        files = [('resume.txt', (FIX / 'resume.txt').read_bytes()), ('x.zip', (FIX / 'linkedin-export.zip').read_bytes())]
        d = extract.extract_files(files)
        self.check_draft(d, 'merge')
        self.assertEqual(len(d['roles']), 2)  # no duplicates
        self.assertIn('Mentoring', [s['name'] for s in d['skills']])  # from the export
        self.assertEqual(d['contact']['phone'], '+1 555 0100')  # from the resume
        ids = list(profile_mod.all_ids(d))
        self.assertEqual(len(ids), len(set(ids)))
        code, d2 = self.post('/api/onboarding/extract', {'files': [b64('resume.txt'), b64('linkedin-export.zip')]})
        self.assertEqual((code, len(d2['roles'])), (200, 2))

    def test_bad_files_give_422_sentence(self):
        cases = [('corrupt.pdf', None), ('empty.txt', None), ('notes.bin', b'\x00\x01\x02binary')]
        for name, data in cases:
            code, body = self.post('/api/onboarding/extract', {'files': [b64(name, data)]})
            self.assertEqual(code, 422, name)
            self.assertEqual(list(body), ['error'])
            self.assertTrue(body['error'].endswith('.') and 'Traceback' not in body['error'], body)
        for payload in ({'files': []}, {'files': [{'filename': 'a.txt', 'base64': '!!!'}]}, [1, 2], {'files': [5]}):
            code, body = self.post('/api/onboarding/extract', payload)
            self.assertEqual(code, 422, payload)
            self.assertIn('error', body)
        code, body = self.post('/api/onboarding/extract', b'not json')
        self.assertEqual(code, 422)
        for n in ('Profile.csv',):  # a lone unrelated-but-valid csv still reads; garbage csv does not
            code, _ = self.post('/api/onboarding/extract', {'files': [b64('weird.csv', b'a,b\n1,2\n')]})
            self.assertEqual(code, 422)
        self.assertEqual(os.listdir(DATA), [])

    def test_docx_with_entity_is_refused(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w') as z:
            z.writestr('word/document.xml', '<!DOCTYPE x [<!ENTITY a "b">]><w:document xmlns:w="x"/>')
        with self.assertRaises(extract.ExtractError):
            extract.extract_files([('a.docx', buf.getvalue())])

    def test_pdf_without_a_reader_says_how_to_install(self):
        # neither pypdf nor pdftotext, whatever this machine has: the message says what to install
        with patch.dict(sys.modules, {'pypdf': None}), patch.object(extract.shutil, 'which', return_value=None):
            self.assertEqual(extract.pdf_reader(), '')
            with self.assertRaises(extract.ExtractError) as c:
                extract.extract_files([('resume.pdf', (FIX / 'resume.pdf').read_bytes())])
        self.assertIn('pip install pypdf', str(c.exception))
        self.assertIn('pdftotext', str(c.exception))

    @unittest.skipUnless(shutil.which('pdftotext'), 'pdftotext (poppler) is not installed')
    def test_pdf_reads_with_pdftotext_when_pypdf_is_missing(self):
        with patch.dict(sys.modules, {'pypdf': None}):
            self.assertEqual(extract.pdf_reader(), 'pdftotext')
            d = extract.extract_files([('resume.pdf', (FIX / 'resume.pdf').read_bytes())])
            self.assertEqual(d['contact']['email'], 'robin@example.com')
            self.assertTrue(d['roles'])
            with self.assertRaises(extract.ExtractError) as c:
                extract.extract_files([('corrupt.pdf', (FIX / 'corrupt.pdf').read_bytes())])
        self.assertTrue(str(c.exception).endswith('.'))

    def test_one_pdf_reader_order_for_import_and_the_ats_check(self):
        # pdftotext first, then pypdf, in both places, whatever this machine has
        from core import ats_check
        import types
        self.assertEqual(extract.PDF_READERS, ('pdftotext', 'pypdf'))
        cases = (('/usr/bin/pdftotext', types.ModuleType('pypdf'), 'pdftotext'),
                 ('/usr/bin/pdftotext', None, 'pdftotext'),
                 (None, types.ModuleType('pypdf'), 'pypdf'),
                 (None, None, ''))
        for which, mod, want in cases:
            with patch.dict(sys.modules, {'pypdf': mod}), patch.object(extract.shutil, 'which', return_value=which):
                self.assertEqual(extract.pdf_reader(), want, (which, mod))
                self.assertEqual(ats_check.extractor(), want, (which, mod))

    def test_extract_writes_nothing_then_confirm_saves_exact_draft(self):
        code, draft = self.extract('resume.txt')
        self.assertEqual(code, 200)
        self.assertEqual(os.listdir(DATA), [])
        self.assertFalse(profile_mod.exists())
        edited = copy.deepcopy(draft)
        edited['contact']['name'] = 'Robin Q. Example'
        edited['roles'][0]['bullets'][0]['text'] = 'Edited by hand.'
        code, body = self.post('/api/onboarding/confirm', edited)
        # the new profile's revision, so the Profile copy can save (PUT /api/profile)
        self.assertEqual((code, body), (200, {'ok': True, 'revision': profile_mod.revision()}))
        self.assertEqual(json.loads(profile_mod.profile_path().read_text('utf-8')), edited)
        code, _ = self.post('/api/onboarding/confirm', edited)  # no silent overwrite
        self.assertEqual(code, 409)

    def test_confirm_rejects_invalid_and_saves_nothing(self):
        bad = extract.extract_files([('resume.txt', (FIX / 'resume.txt').read_bytes())])
        bad['roles'][1]['id'] = bad['roles'][0]['id']
        code, body = self.post('/api/onboarding/confirm', bad)
        self.assertEqual(code, 422)
        self.assertTrue(body['errors'])
        self.assertFalse(profile_mod.exists())

    def test_skip_saves_empty_valid_profile(self):
        code, _ = self.post('/api/onboarding/confirm', profile_mod.empty_profile())
        self.assertEqual(code, 200)
        saved = json.loads(profile_mod.profile_path().read_text('utf-8'))
        self.assertEqual(saved, profile_mod.empty_profile())
        self.assertEqual(profile_mod.validate(saved), [])


if __name__ == '__main__':
    unittest.main()
