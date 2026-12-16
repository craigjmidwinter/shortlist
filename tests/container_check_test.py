"""tools/container_check.py without a container daemon: the HTTP layer and docker are stubbed, so the checks the
container route makes, and the diagnostics it prints on a failure, are proven here; public CI runs the real route."""
try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import contextlib, io, os, subprocess, sys, unittest, urllib.error
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'tools'))
import container_check as cc  # noqa: E402

TOKEN = 'env-token-0123456789abcdef'
PAGE = '<html><head><meta name="jobkit-token" content="%s"></head><body><script src="app.js"></script></body></html>'


class FakeApp:
    """Answers like the app behind compose: 0.0.0.0 inside the container, so no token in the page by default."""

    def __init__(self, page_token='', health=200, page=PAGE, accept_env=True, refuse_bare=True, down=0):
        self.page_token, self.health, self.page = page_token, health, page
        self.accept_env, self.refuse_bare, self.down = accept_env, refuse_bare, down
        self.calls = []

    def __call__(self, req, timeout=None):
        url, token = req.full_url, req.get_header('X-jobkit-token')
        self.calls.append((url, token))
        if self.down:
            self.down -= 1
            raise urllib.error.URLError('connection refused')
        if url.endswith('/api/health'):
            return self.answer(url, self.health, '{"ok": true}')
        if url.endswith('/'):
            return self.answer(url, 200, self.page % self.page_token)
        if url.endswith('/api/provider'):
            if token is None:
                return self.answer(url, 401 if self.refuse_bare else 200, '{}')
            return self.answer(url, 200 if (token == TOKEN and self.accept_env) else 401, '{}')
        return self.answer(url, 404, '{}')

    @staticmethod
    def answer(url, status, body):
        if status >= 400:
            raise urllib.error.HTTPError(url, status, 'status', {}, io.BytesIO(body.encode()))
        resp = mock.MagicMock()
        resp.status = status
        resp.read.return_value = body.encode()
        resp.__enter__.return_value = resp
        return resp


class Probe(unittest.TestCase):
    def checks(self, app, token=TOKEN):
        return cc.probe('http://127.0.0.1:1', token, app)

    def test_the_app_behind_compose_passes_every_check(self):
        app = FakeApp()
        got = self.checks(app)
        self.assertEqual(list(got), list(cc.CHECKS))
        self.assertEqual(cc.failed(got), [])
        # the token sent is the environment's, never one read from the page; and one request carries none
        sent = [t for u, t in app.calls if u.endswith('/api/provider')]
        self.assertEqual(sent, [TOKEN, None])

    def test_each_check_fails_on_its_own(self):
        cases = {
            'health is 200': FakeApp(health=503),
            'the page loads app.js': FakeApp(page=PAGE.replace('app.js', 'other.js')),
            'the page does not carry the token': FakeApp(page_token=TOKEN),
            'the environment token is accepted (200)': FakeApp(accept_env=False),
            'a request with no token is refused (401)': FakeApp(refuse_bare=False),
        }
        self.assertEqual(sorted(cases), sorted(cc.CHECKS))
        for name, app in cases.items():
            with self.subTest(check=name):
                self.assertEqual(cc.failed(self.checks(app)), [name])

    def test_a_token_anywhere_in_the_page_counts_as_carried(self):
        page = PAGE + '<!-- %s -->' % TOKEN
        self.assertEqual(cc.failed(self.checks(FakeApp(page=page))), ['the page does not carry the token'])
        # any value in the token meta does too, even one that is not this token
        self.assertEqual(cc.failed(self.checks(FakeApp(page_token='something'))), ['the page does not carry the token'])

    def test_a_missing_check_is_a_failure(self):
        self.assertEqual(cc.failed({}), list(cc.CHECKS))
        self.assertEqual(cc.failed(dict.fromkeys(cc.CHECKS, True)), [])

    def test_wait_retries_until_the_app_answers_and_gives_up(self):
        naps = []
        got = cc.wait_and_probe('http://127.0.0.1:1', TOKEN, FakeApp(down=2), tries=5, sleep=naps.append)
        self.assertEqual(cc.failed(got), [])
        self.assertEqual(naps, [1, 1])
        self.assertIsNone(cc.wait_and_probe('http://127.0.0.1:1', TOKEN, FakeApp(down=99), tries=3, sleep=naps.append))


class AgainstTheRealApp(unittest.TestCase):
    """The same checks against the app itself: bound as compose binds it (non-loopback), it keeps the token out of
    the page, so reading the token from the page (the old check) could never pass; the environment token does."""

    def serve(self, non_loopback):
        import threading
        from http.server import ThreadingHTTPServer
        from server import app
        srv = ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
        srv.non_loopback = non_loopback
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        return 'http://127.0.0.1:%d' % srv.server_address[1], app.TOKEN

    def test_a_non_loopback_bind_passes_every_check(self):
        base, token = self.serve(True)
        self.assertEqual(cc.failed(cc.probe(base, token)), [])

    def test_a_loopback_bind_writes_the_token_and_the_check_says_so(self):
        base, token = self.serve(False)
        self.assertEqual(cc.failed(cc.probe(base, token)), ['the page does not carry the token'])


class FakeDocker:
    """subprocess.run for git and docker: records each command; `git clone` makes the target folder."""

    def __init__(self, up_fails=False, logs=b'app-1  serving on 0.0.0.0:8787'):
        self.cmds, self.up_fails, self.logs = [], up_fails, logs

    def __call__(self, argv, cwd=None, env=None, check=False, timeout=None, capture_output=False):
        self.cmds.append(list(argv))
        if argv[:2] == ['git', 'clone']:
            os.makedirs(argv[-1])
        elif argv[:2] == ['docker', 'compose'] and 'up' in argv and self.up_fails:
            raise subprocess.CalledProcessError(1, argv)
        out = self.logs if 'logs' in argv else b'NAME  STATUS\napp-1  running'
        return subprocess.CompletedProcess(argv, 0, out, b'')


class Run(unittest.TestCase):
    def route(self, app, docker=None):
        docker = docker or FakeDocker()
        out = io.StringIO()
        real = cc.wait_and_probe
        with mock.patch.object(cc, 'daemon_up', return_value=True), \
                mock.patch.object(cc.subprocess, 'run', docker), \
                mock.patch.object(cc.secrets, 'token_urlsafe', return_value=TOKEN), \
                mock.patch.object(cc, 'wait_and_probe', lambda base, token: real(base, token, app, 3, lambda s: None)), \
                contextlib.redirect_stdout(out):
            rc = cc.run(ROOT)
        return rc, out.getvalue(), docker.cmds

    def assert_diagnostics(self, out, cmds):
        self.assertIn('--- docker compose ps -a', out)
        self.assertIn('--- docker compose logs', out)
        self.assertIn('app-1  serving on 0.0.0.0:8787', out)
        ps = next(c for c in cmds if 'ps' in c)
        self.assertEqual(ps[:3], ['docker', 'compose', '-p'])
        self.assertLess(cmds.index(ps), next(i for i, c in enumerate(cmds) if 'down' in c))   # before the teardown

    def test_pass_prints_no_diagnostics_and_tears_down(self):
        rc, out, cmds = self.route(FakeApp())
        self.assertEqual(rc, 0, out)
        self.assertIn('G5 PASS (route: container, clean clone)', out)
        self.assertNotIn('docker compose ps', out)
        self.assertTrue(any(c[:2] == ['docker', 'compose'] and 'up' in c and '-d' in c for c in cmds), cmds)
        self.assertTrue(any(c[:2] == ['docker', 'compose'] and 'down' in c for c in cmds))

    def test_a_failed_check_names_itself_and_prints_ps_and_logs(self):
        rc, out, cmds = self.route(FakeApp(refuse_bare=False))
        self.assertEqual(rc, 1)
        self.assertIn('G5 FAIL: the app did not answer with the onboarding page: NOT a request with no token is refused (401)', out)
        self.assert_diagnostics(out, cmds)

    def test_a_token_in_the_page_fails(self):
        rc, out, cmds = self.route(FakeApp(page_token=TOKEN))
        self.assertEqual(rc, 1)
        self.assertIn('NOT the page does not carry the token', out)
        self.assert_diagnostics(out, cmds)

    def test_no_answer_and_a_failed_compose_up_print_ps_and_logs(self):
        rc, out, cmds = self.route(FakeApp(down=99))
        self.assertEqual(rc, 1)
        self.assertIn('G5 FAIL: the app did not answer with the onboarding page (no answer', out)
        self.assert_diagnostics(out, cmds)
        rc, out, cmds = self.route(FakeApp(), FakeDocker(up_fails=True))
        self.assertEqual(rc, 1)
        self.assertIn('G5 FAIL: ', out)
        self.assert_diagnostics(out, cmds)

    def test_the_run_token_never_reaches_the_diagnostics(self):
        logs = ('app-1  serving on 0.0.0.0:8787\napp-1  SHORTLIST_TOKEN=%s\napp-1  401 for x-jobkit-token %s' % (TOKEN, TOKEN)).encode()
        rc, out, cmds = self.route(FakeApp(refuse_bare=False), FakeDocker(logs=logs))
        self.assertEqual(rc, 1)
        self.assert_diagnostics(out, cmds)
        self.assertNotIn(TOKEN, out)
        self.assertEqual(out.count(cc.MASK), 2)
        said = []
        cc.diagnostics('p', '.', lambda *a, **k: subprocess.CompletedProcess(a, 0, TOKEN.encode(), b''), said.append, TOKEN)
        self.assertNotIn(TOKEN, '\n'.join(said))
        self.assertEqual(cc.redact('x', ''), 'x')

    def test_no_daemon_is_unproven_and_no_quickstart_line_fails(self):
        out = io.StringIO()
        with mock.patch.object(cc, 'daemon_up', return_value=False), contextlib.redirect_stdout(out):
            self.assertEqual(cc.run(ROOT), 2)
        self.assertIn('G5 unproven', out.getvalue())
        self.assertTrue(cc.container_commands((ROOT / 'README.md').read_text('utf-8')))
        self.assertEqual(cc.container_commands('## Quickstart\n    python3 server/app.py\n## Next\n'), [])


if __name__ == '__main__':
    unittest.main()
