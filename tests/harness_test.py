"""CLI detection, the one-click presets and Test connection, offline: the fake CLI in tests/fake_cli stands in
for the real ones, so no model is ever called."""
try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import json, os, stat, sys, tempfile, threading, unittest, urllib.request, urllib.error
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from core import provider
from server import app, harness

FAKE = ROOT / 'tests' / 'fake_cli'
POSIX = os.name == 'posix'


def call(srv, path, method='POST', body=None):
    req = urllib.request.Request('http://127.0.0.1:%d%s' % (srv.server_address[1], path), method=method,
                                 data=json.dumps(body or {}).encode() if method != 'GET' else None,
                                 headers={'Content-Type': 'application/json', 'X-Jobkit-Token': app.TOKEN})
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.load(e)
        finally:
            e.close()


class PresetTest(unittest.TestCase):
    def test_presets_pass_the_provider_rules_unchanged(self):
        for c in harness.CLIS:
            for path in (c['program'], '/opt/tools/bin/' + c['program']):
                self.assertEqual(provider.check_argv([path] + c['args']), [path] + c['args'])

    def test_presets_are_the_two_named_ones(self):
        by = {c['id']: c['args'] for c in harness.CLIS}
        self.assertEqual(by['claude'], ['-p', '--tools', '', '--strict-mcp-config'])
        self.assertEqual(by['codex'], ['exec', '--sandbox', 'read-only'])

    def test_not_found(self):
        rows = harness.detect(which=lambda n: None, run_help=lambda p: self.fail('must not run anything'))
        self.assertEqual([r['found'] for r in rows], [False, False])
        self.assertTrue(all(not r['usable'] and not r['argv'] for r in rows))

    def test_found_runs_help_only(self):
        seen = []

        def run_help(path):
            seen.append(path)
            return True, 'usage: -p --tools --strict-mcp-config exec --sandbox'
        rows = harness.detect(which=lambda n: '/opt/tools/bin/' + n, run_help=run_help)
        self.assertEqual(seen, ['/opt/tools/bin/claude', '/opt/tools/bin/codex'])
        self.assertTrue(all(r['usable'] and r['note'] == '' for r in rows))
        self.assertEqual(rows[0]['argv'], ['/opt/tools/bin/claude', '-p', '--tools', '', '--strict-mcp-config'])

    def test_help_that_fails_or_lacks_the_flags(self):
        rows = harness.detect(which=lambda n: '/opt/tools/bin/' + n, run_help=lambda p: (False, ''))
        self.assertTrue(all(r['found'] and not r['usable'] and r['note'] for r in rows))
        rows = harness.detect(which=lambda n: '/opt/tools/bin/' + n, run_help=lambda p: (True, 'usage: something else'))
        self.assertTrue(all(r['usable'] and '--help does not list' in r['note'] for r in rows))

    def test_module_opens_no_file(self):
        src = (ROOT / 'server' / 'harness.py').read_text('utf-8')
        for word in ('open(', 'read_text', 'expanduser', '.config', 'credential' + 's.json', 'environ['):
            self.assertNotIn(word, src)


@unittest.skipUnless(POSIX, 'the fake CLI is a POSIX script')
class RoutesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for n in ('claude', 'codex'):
            os.chmod(FAKE / n, os.stat(FAKE / n).st_mode | stat.S_IXUSR)
        env = patch.dict(os.environ, {'JOBKIT_DATA': tmp.name, 'PATH': str(FAKE) + os.pathsep + os.path.dirname(sys.executable) + os.pathsep + '/usr/bin' + os.pathsep + '/bin'})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop('FAKE_CLI_FAIL', None)
        self.srv = ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)

    def test_detect_offers_the_found_path(self):
        st, body = call(self.srv, '/api/provider/detect')
        self.assertEqual(st, 200)
        by = {r['id']: r for r in body['clis']}
        self.assertEqual(by['claude']['path'], str(FAKE / 'claude'))
        self.assertTrue(by['claude']['usable'] and by['codex']['usable'])
        self.assertEqual(by['codex']['argv'], [str(FAKE / 'codex'), 'exec', '--sandbox', 'read-only'])

    def test_detect_needs_the_token_and_is_not_a_get(self):
        req = urllib.request.Request('http://127.0.0.1:%d/api/provider/detect' % self.srv.server_address[1], method='POST',
                                     data=b'{}', headers={'Content-Type': 'application/json'})
        with self.assertRaises(urllib.error.HTTPError) as cm:
            urllib.request.urlopen(req)
        self.assertEqual(cm.exception.code, 401)
        cm.exception.close()
        self.assertEqual(call(self.srv, '/api/provider/detect', 'GET')[0], 404)

    def test_one_click_then_test_connection(self):
        st, body = call(self.srv, '/api/provider/test')
        self.assertEqual((st, body['ok']), (409, False))
        argv = {r['id']: r for r in call(self.srv, '/api/provider/detect')[1]['clis']}['claude']['argv']
        self.assertEqual(call(self.srv, '/api/provider', 'PUT', {'argv': argv})[0], 200)
        st, body = call(self.srv, '/api/provider/test')
        self.assertEqual(st, 200, body)
        self.assertEqual((body['ok'], body['reply'], body['kind']), (True, 'OK', 'command'))

    def test_failed_test_connection_gives_the_reason(self):
        argv = {r['id']: r for r in call(self.srv, '/api/provider/detect')[1]['clis']}['codex']['argv']
        call(self.srv, '/api/provider', 'PUT', {'argv': argv})
        with patch.dict(os.environ, {'FAKE_CLI_FAIL': '1'}):
            st, body = call(self.srv, '/api/provider/test')
        self.assertEqual((st, body['ok']), (200, False))
        self.assertIn('status 3', body['error'])


if __name__ == '__main__':
    unittest.main()
