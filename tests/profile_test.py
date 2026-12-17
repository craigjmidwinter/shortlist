try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import copy, json, os, shutil, tempfile, threading, unittest, urllib.request, urllib.error
from pathlib import Path

DATA = tempfile.mkdtemp()
TEST_DATA_DIR = DATA   # tests/isolation.py points the data folder here for each test
from http.server import ThreadingHTTPServer
from core import profile
from server import app

FIX = Path(__file__).resolve().parent.parent / 'fixtures' / 'robin-profile.json'


def fixture():
    return json.loads(FIX.read_text('utf-8'))


def paths_of(errors):
    return [e['path'] for e in errors]


class ValidatorTest(unittest.TestCase):
    def test_fixture_and_empty_are_valid(self):
        self.assertEqual(profile.validate(fixture()), [])
        self.assertEqual(profile.validate(profile.empty_profile()), [])

    def test_bad_version(self):
        d = fixture(); d['schema_version'] = 2
        e = profile.validate(d)
        self.assertEqual(paths_of(e), ['schema_version'])
        self.assertIn('version 1', e[0]['message'])
        d['schema_version'] = 'one'
        self.assertEqual(paths_of(profile.validate(d)), ['schema_version'])
        del d['schema_version']
        self.assertIn('schema_version', paths_of(profile.validate(d)))

    def test_missing_id(self):
        d = fixture(); del d['roles'][0]['bullets'][1]['id']
        e = profile.validate(d)
        self.assertEqual(paths_of(e), ['roles[0].bullets[1].id'])
        self.assertIn('is missing', e[0]['message'])

    def test_duplicate_and_malformed_id(self):
        d = fixture(); d['skills'][0]['id'] = 'role-1'
        self.assertIn('already used', profile.validate(d)[0]['message'])
        d = fixture(); d['skills'][0]['id'] = 'Bad Id'
        self.assertIn('lower-case', profile.validate(d)[0]['message'])

    def test_wrong_types_never_raise(self):
        for bad in (None, 5, 'x', [], {'schema_version': 1}):
            self.assertTrue(profile.validate(bad))
        d = fixture(); d['roles'] = 'none'; d['contact'] = []; d['preferences']['comp_floor'] = 'lots'
        d['preferences']['home_location']['city_pattern'] = '('
        self.assertEqual(len(profile.validate(d)), 4)

    def test_unknown_field(self):
        d = fixture(); d['hobbies'] = []
        self.assertIn('not a known field', profile.validate(d)[0]['message'])

    def test_all_ids_resolve(self):
        ids = profile.all_ids(fixture())
        self.assertEqual(ids['role-1-b2'], 'roles[0].bullets[1]')
        self.assertIn('story-1', ids)


class FileTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        os.environ['JOBKIT_DATA'] = self.tmp

    def tearDown(self):
        os.environ['JOBKIT_DATA'] = DATA
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_import_then_export_is_byte_identical(self):
        raw = FIX.read_bytes()
        profile.import_text(raw.decode('utf-8'))
        self.assertEqual((Path(self.tmp) / 'profile.json').read_bytes(), raw)
        self.assertEqual(profile.export_text().encode('utf-8'), raw)

    def test_data_folder_comes_from_env(self):
        profile.save(profile.empty_profile())
        self.assertTrue((Path(self.tmp) / 'profile.json').is_file())

    def test_invalid_import_writes_nothing(self):
        d = fixture(); d['schema_version'] = 9
        with self.assertRaises(profile.ProfileError) as c:
            profile.import_text(json.dumps(d))
        self.assertTrue(c.exception.errors)
        self.assertFalse(profile.exists())
        with self.assertRaises(profile.ProfileError):
            profile.import_text('{not json')
        self.assertFalse(profile.exists())

    def test_empty_profile_roundtrip(self):
        profile.save(profile.empty_profile())
        self.assertEqual(profile.load(), profile.empty_profile())


class ApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = 'http://127.0.0.1:%d/api/profile' % cls.srv.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        os.environ['JOBKIT_DATA'] = self.tmp

    def tearDown(self):
        os.environ['JOBKIT_DATA'] = DATA
        shutil.rmtree(self.tmp, ignore_errors=True)

    def call(self, method, body=None):
        headers = {'Content-Type': 'application/json', 'X-Jobkit-Token': app.TOKEN}
        if method == 'PUT':   # like the Profile screen: the revision of the profile it loaded ('' when there is none)
            got = urllib.request.Request(self.base, method='GET', headers={'X-Jobkit-Token': app.TOKEN})
            try:
                with urllib.request.urlopen(got) as r:
                    headers['X-Profile-Revision'] = r.headers.get('X-Profile-Revision') or ''
            except urllib.error.HTTPError as e:
                e.close()
                headers['X-Profile-Revision'] = ''
        req = urllib.request.Request(self.base, data=body, method=method, headers=headers)
        try:
            r = urllib.request.urlopen(req)
            return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_get_404_then_put_then_get(self):
        self.assertEqual(self.call('GET')[0], 404)
        raw = FIX.read_bytes()
        self.assertEqual(self.call('PUT', raw)[0], 200)
        code, got = self.call('GET')
        self.assertEqual((code, got), (200, fixture()))
        self.assertEqual((Path(self.tmp) / 'profile.json').read_bytes(), raw)

    def test_bad_put_gives_422_and_writes_nothing(self):
        d = fixture(); d['schema_version'] = 7; del d['skills'][0]['id']
        code, body = self.call('PUT', json.dumps(d).encode())
        self.assertEqual(code, 422)
        self.assertEqual(len(body['errors']), 2)
        self.assertFalse(profile.exists())
        code, body = self.call('PUT', b'garbage')
        self.assertEqual(code, 422)
        self.assertFalse(profile.exists())

    def test_bad_put_keeps_old_profile(self):
        self.call('PUT', FIX.read_bytes())
        d = fixture(); d['summary'] = 5
        self.assertEqual(self.call('PUT', json.dumps(d).encode())[0], 422)
        self.assertEqual(self.call('GET')[1], fixture())


if __name__ == '__main__':
    unittest.main()
