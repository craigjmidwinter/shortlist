"""The ranked-list cache: GET /api/picks answers from ranked.json in the data folder and ranks only when what the
ranking reads has changed. Offline; every posting is invented."""
try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import contextlib, dataclasses, io, json, os, socket, stat, struct, sys, threading, time, unittest, urllib.request
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import picks_api_test as base
from core import match, postings, rankcache
from server import app
from sources.base import Posting

call = base.call
BODY = ('Northwind Example builds route planning tools.\n\nRequirements\n- 5+ years of experience with Python\n- Experience with SQL\n'
        '- Experience running automated testing in CI\n\nNice to have\n- Experience with Kubernetes\n')


def many(n):
    """n invented postings of a realistic size (about 2,400 characters each)."""
    return [Posting('fixture', 'p%d' % i, 'Northwind Example %d' % (i % 37), ('Backend Engineer', 'Data Engineer', 'Account Executive')[i % 3],
                    'https://boards.example.com/northwind/jobs/%d' % i, ('Remote', 'Springfield')[i % 2],
                    BODY + ('We ship small reliable services and write things down. ' * 40) + 'Team %d.' % i, '2026-12-0%d' % (i % 9 + 1))
            for i in range(n)]


class Counter:
    """Counts calls to match.rank without changing what it returns."""
    def __init__(self):
        self.calls, self.real = 0, match.rank

    def __call__(self, *a, **k):
        self.calls += 1
        return self.real(*a, **k)


class RankCacheTest(unittest.TestCase):
    setUp = base.PicksApiTest.setUp
    start = base.PicksApiTest.start
    tearDown = base.PicksApiTest.tearDown

    def seed(self, n=3):
        (self.data / 'profile.json').write_text(base.PROFILE, 'utf-8')
        for p in many(n):
            postings.add(p, 'paste')
        self.rank = Counter()
        p = patch.object(match, 'rank', self.rank)
        p.start()
        self.addCleanup(p.stop)
        return self.start()

    def test_a_second_request_with_nothing_changed_does_not_rank_again(self):
        b = self.seed()
        st, one = call(b, '/api/picks')
        self.assertEqual((st, self.rank.calls, one['stale']), (200, 1, False))
        self.assertRegex(one['ranked_at'], r'^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$')
        st, two = call(b, '/api/picks')
        self.assertEqual((self.rank.calls, two), (1, one))          # same rows, same ranked_at, from the cache
        self.assertTrue((self.data / 'ranked.json').is_file())

    def test_a_changed_posting_profile_or_preference_ranks_once_more_each(self):
        b = self.seed()
        call(b, '/api/picks')
        postings.add(Posting('fixture', 'new1', 'Sample Labs', 'Platform Engineer', '', 'Remote', BODY, '2026-12-02'), 'paste')
        st, body = call(b, '/api/picks')
        self.assertEqual((self.rank.calls, len(body['picks'])), (2, 4))
        call(b, '/api/picks')
        self.assertEqual(self.rank.calls, 2)
        prof = json.loads(base.PROFILE)
        prof['summary'] += ' Also Kubernetes.'
        (self.data / 'profile.json').write_text(json.dumps(prof), 'utf-8')
        call(b, '/api/picks'), call(b, '/api/picks')
        self.assertEqual(self.rank.calls, 3)
        prof['preferences']['locations'] = ['Remote']
        (self.data / 'profile.json').write_text(json.dumps(prof), 'utf-8')
        call(b, '/api/picks'), call(b, '/api/picks')
        self.assertEqual(self.rank.calls, 4)

    def test_pick_skip_and_restore_never_rank_and_the_state_is_merged_on_read(self):
        b = self.seed()
        ids = [r['posting_id'] for r in call(b, '/api/picks')[1]['picks']]
        self.assertEqual(self.rank.calls, 1)
        self.assertEqual(call(b, '/api/picks/%s/pick' % ids[0], 'POST')[1]['state'], 'picked')
        self.assertEqual(call(b, '/api/picks/%s/skip' % ids[1], 'POST')[1]['state'], 'skipped')
        rows = call(b, '/api/picks')[1]['picks']
        self.assertEqual({r['posting_id']: r['state'] for r in rows}, {ids[0]: 'picked', ids[2]: 'new'})
        rows = call(b, '/api/picks?include_skipped=1')[1]['picks']
        self.assertEqual([r['state'] for r in rows], ['picked', 'skipped', 'new'])
        call(b, '/api/picks/%s/unskip' % ids[1], 'POST')
        self.assertEqual([r['state'] for r in call(b, '/api/picks')[1]['picks']], ['picked', 'new', 'new'])
        self.assertEqual(self.rank.calls, 1)
        self.assertNotIn('state', json.loads((self.data / 'ranked.json').read_text('utf-8'))['rows'][0])   # state is not cached

    def test_a_cut_off_or_foreign_cache_is_rebuilt_never_trusted(self):
        b = self.seed()
        good = call(b, '/api/picks')[1]['picks']
        path = self.data / 'ranked.json'
        whole = path.read_text('utf-8')
        cases = [whole[:len(whole) // 2], '', '[]', '{"schema": 1}',
                 json.dumps(dict(json.loads(whole), fingerprint='0' * 64)),                      # another fingerprint
                 json.dumps(dict(json.loads(whole), code='other-code')),                          # made by other ranking code
                 json.dumps(dict(json.loads(whole), rows=[{'posting_id': 'planted', 'title': 'Planted', 'score': 99}], fingerprint='f' * 64))]
        for n, bad in enumerate(cases, start=2):
            path.write_text(bad, 'utf-8')
            st, body = call(b, '/api/picks')
            self.assertEqual((st, body['picks'], body['stale']), (200, good, False), n)
            self.assertEqual(self.rank.calls, n)
            self.assertEqual(json.loads(path.read_text('utf-8'))['fingerprint'], rankcache.fingerprint(json.loads(base.PROFILE), [dataclasses.asdict(p) for p in postings.load_all()]))

    def test_the_file_is_private_like_the_rest_of_the_data_folder_and_nowhere_else(self):
        b = self.seed()
        call(b, '/api/picks')
        path = self.data / 'ranked.json'
        self.assertEqual(rankcache.path(), path)
        if os.name == 'posix':
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), stat.S_IMODE((self.data / 'picks.json').stat().st_mode) if (self.data / 'picks.json').exists() else 0o600)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual([p.name for p in self.data.iterdir() if p.name.startswith('.ranked-')], [])   # no temporary file left behind
        self.assertFalse((base.ROOT / 'ranked.json').exists())

    def test_the_day_and_the_ranking_code_are_part_of_the_fingerprint(self):
        from datetime import date
        prof, rows = json.loads(base.PROFILE), [{'id': 'a', 'title': 'T'}]
        a = rankcache.fingerprint(prof, rows, date(2026, 12, 11))
        self.assertEqual(a, rankcache.fingerprint(prof, rows, date(2026, 12, 11)))
        self.assertNotEqual(a, rankcache.fingerprint(prof, rows, date(2026, 12, 12)))
        self.assertNotEqual(a, rankcache.fingerprint(prof, [{'id': 'a', 'title': 'U'}], date(2026, 12, 11)))
        with patch.object(rankcache, '_code_version', 'changed'):
            self.assertNotEqual(a, rankcache.fingerprint(prof, rows, date(2026, 12, 11)))

    def test_a_long_list_answers_at_once_and_ranks_in_the_background_one_at_a_time(self):
        with patch.object(rankcache, 'INLINE', 0):
            b = self.seed(6)
            gate = threading.Event()
            real = self.rank.real

            def slow(prof, items, *a, **k):
                self.rank.calls += 1
                out = []
                for it in items:          # take the postings one by one, as the ranking does, then wait at the gate
                    out.append(it)
                    if len(out) == 3:
                        gate.wait(10)
                return real(prof, out, *a, **k)
            with patch.object(match, 'rank', slow):
                t0 = time.time()
                st, first = call(b, '/api/picks')
                self.assertLess(time.time() - t0, 2)
                self.assertEqual((st, first['picks'], first['stale'], first['ranked_at']), (200, [], True, ''))   # first run: progress, never an error
                self.assertEqual(first['progress']['total'], 6)
                time.sleep(0.3)
                again = call(b, '/api/picks')[1]
                self.assertEqual((again['stale'], again['progress']), (True, {'done': 2, 'total': 6}))
                self.assertEqual(self.rank.calls, 1)                    # still the one ranking
                gate.set()
                rankcache.wait()
                done = call(b, '/api/picks')[1]
                self.assertEqual((done['stale'], len(done['picks']), 'progress' in done), (False, 6, False))
                self.assertEqual(self.rank.calls, 1)
                # a change while a cache exists: the old list is served at once, marked stale, and replaced after one ranking
                gate.clear()
                postings.add(Posting('fixture', 'late', 'Sample Labs', 'Platform Engineer', '', 'Remote', BODY, '2026-12-02'), 'paste')
                old = call(b, '/api/picks')[1]
                self.assertEqual((old['stale'], len(old['picks']), old['ranked_at']), (True, 6, done['ranked_at']))
                gate.set()
                rankcache.wait()
                new = call(b, '/api/picks')[1]
                self.assertEqual((new['stale'], len(new['picks']), self.rank.calls), (False, 7, 2))

    def test_a_client_that_closes_before_reading_gets_one_log_line_and_the_server_keeps_serving(self):
        b = self.seed()
        call(b, '/api/picks')

        class Gone:
            def write(self, data):
                raise ConnectionResetError('the client went away')

            def flush(self):
                pass
        err = io.StringIO()
        for exc in (ConnectionResetError, BrokenPipeError):
            h = app.Handler.__new__(app.Handler)
            h.path, h.request_version, h.requestline, h.command = '/api/picks?x=1', 'HTTP/1.1', 'GET /api/picks HTTP/1.1', 'GET'
            h.wfile, h.close_connection = Gone(), False
            h.client_address, h.server = ('127.0.0.1', 0), None
            h._headers_buffer = []
            Gone.write = lambda self, data, exc=exc: (_ for _ in ()).throw(exc('gone'))
            with contextlib.redirect_stderr(err):
                h._send(200, {'picks': []})      # must not raise
            self.assertTrue(h.close_connection)
        lines = err.getvalue().strip().split('\n')
        self.assertEqual(lines, ['Shortlist: the client closed the connection before the reply to /api/picks was sent'] * 2)
        self.assertNotIn('Traceback', err.getvalue())
        # a real socket that asks and hangs up at once; then the server still answers
        host, port = b.replace('http://', '').split(':')
        for _ in range(3):
            s = socket.create_connection((host, int(port)))
            s.sendall(('GET /api/picks HTTP/1.1\r\nHost: x\r\nX-Jobkit-Token: %s\r\n\r\n' % app.TOKEN).encode())
            s.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack('ii', 1, 0))
            s.close()
        self.assertEqual(call(b, '/api/picks')[0], 200)


class Timing(unittest.TestCase):
    setUp = base.PicksApiTest.setUp
    start = base.PicksApiTest.start
    tearDown = base.PicksApiTest.tearDown

    def test_a_cached_list_of_433_postings_answers_in_under_300_ms(self):
        (self.data / 'profile.json').write_text(base.PROFILE, 'utf-8')
        with patch.object(os, 'fsync', lambda fd: None):   # seeding only: 433 saves need not each reach the disk
            for p in many(433):
                postings.add(p, 'paste')
        b = self.start()
        t0 = time.perf_counter()
        st, cold = call(b, '/api/picks')
        cold_s = time.perf_counter() - t0
        deadline = time.time() + 240
        while cold['stale'] and time.time() < deadline:
            rankcache.wait(240)
            st, cold = call(b, '/api/picks')
        self.assertEqual((st, cold['stale'], len(cold['picks'])), (200, False, 433))
        times = []
        for _ in range(5):
            t0 = time.perf_counter()
            req = urllib.request.Request(b + '/api/picks', headers={'X-Jobkit-Token': app.TOKEN})
            with urllib.request.urlopen(req) as r:
                raw = r.read()
            times.append(time.perf_counter() - t0)
        ids = [r['posting_id'] for r in json.loads(raw)['picks']]
        t0 = time.perf_counter()
        self.assertEqual(call(b, '/api/picks/%s/pick' % ids[0], 'POST')[1]['state'], 'picked')
        pick_s = time.perf_counter() - t0
        print('\n  rank cache timing: first reply %.2f s; cached GET /api/picks best %.0f ms, median %.0f ms, %d bytes for 433 postings; pick %.0f ms'
              % (cold_s, min(times) * 1000, sorted(times)[2] * 1000, len(raw), pick_s * 1000))
        self.assertLess(min(times), 0.3)
        self.assertLess(pick_s, 1.0)



class BackgroundFailure(unittest.TestCase):
    def test_a_failed_background_ranking_is_one_line_on_stderr_and_saves_nothing(self):
        def build(job):
            raise ValueError('posting p7 has no text\nsecond line')
        err = io.StringIO()
        with patch.object(rankcache, 'save', side_effect=AssertionError('nothing is saved')), contextlib.redirect_stderr(err):
            rankcache._run('/no/such/folder', {'fingerprint': 'x'}, build)
        lines = err.getvalue().splitlines()
        self.assertEqual(lines, ['Shortlist: background ranking failed (ValueError: posting p7 has no text second line); the next list load tries again.'])


if __name__ == '__main__':
    unittest.main()
