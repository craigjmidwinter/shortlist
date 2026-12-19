"""tools/container_check.py without a container daemon: the HTTP layer and docker are stubbed, so the checks the
container route makes, and the diagnostics it prints on a failure, are proven here; public CI runs the real route."""
try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import contextlib, io, json, os, subprocess, sys, unittest, urllib.error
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
        import tempfile
        tmp = tempfile.TemporaryDirectory()   # a fresh data folder: the export probe saves a profile into it
        self.addCleanup(tmp.cleanup)
        env = mock.patch.dict(os.environ, {'JOBKIT_DATA': tmp.name})
        env.start()
        self.addCleanup(env.stop)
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

    def test_the_export_probe_makes_downloads_and_reads_back_a_pdf(self):
        # the same requests the container check sends, against the app itself with a real browser; the read-back
        # here uses the host's pdftotext on the same file the container's would read
        from core import ats_check, paths
        base, token = self.serve(True)
        profile = json.loads(cc.FIXTURE.read_text('utf-8'))
        ok, rel, why = cc.export_probe(base, token, profile)
        self.assertEqual((ok, why), (True, ''))
        self.assertTrue(rel.endswith('/Robin Example Resume.pdf'), rel)
        text, pages, tool = ats_check.extract_text(str(paths.out_dir() / rel))
        self.assertIn(pages, (1, 2))
        self.assertEqual(tool, 'pdftotext')
        self.assertTrue(cc.reads_back(text, profile))
        self.assertFalse(cc.reads_back(text.replace('Robin Example', 'Robin'), profile))

    def test_with_no_browser_the_export_probe_fails_and_says_why(self):
        base, token = self.serve(True)
        profile = json.loads(cc.FIXTURE.read_text('utf-8'))
        with mock.patch.dict(os.environ, {'CHROME_BIN': '/nonexistent/chromium'}):
            ok, rel, why = cc.export_probe(base, token, profile)
        self.assertFalse(ok)
        self.assertIsNone(rel)
        self.assertIn('the export answered 503: No Chrome or Edge was found', why)


class FakeDocker:
    """subprocess.run for git and docker: records each command and the environment it got; `git clone` makes the
    target folder. down_rc: what `compose down -v` returns. left: {'volume': ['_jobkit-data']}, names (after the
    project name) the container, volume and network lists still show after the teardown."""

    def __init__(self, up_fails=False, logs=b'app-1  serving on 0.0.0.0:8787', down_rc=0, left=None, list_rc=0):
        self.cmds, self.envs, self.up_fails, self.logs = [], [], up_fails, logs
        self.down_rc, self.left, self.list_rc, self.proj = down_rc, left or {}, list_rc, None

    def __call__(self, argv, cwd=None, env=None, check=False, timeout=None, capture_output=False):
        self.cmds.append(list(argv))
        self.envs.append(env)
        if argv[:2] == ['git', 'clone']:
            os.makedirs(argv[-1])
        elif argv[:2] == ['docker', 'compose']:
            self.proj = argv[argv.index('-p') + 1] if '-p' in argv else self.proj
            if 'up' in argv and self.up_fails:
                raise subprocess.CalledProcessError(1, argv)
            if 'down' in argv:
                return subprocess.CompletedProcess(argv, self.down_rc, b'', b'Error: no such network' if self.down_rc else b'')
        elif argv[:2] in (['docker', 'ps'], ['docker', 'volume'], ['docker', 'network']):
            kind = {'ps': 'container'}.get(argv[1], argv[1])
            names = ['otherproject_app_1', 'otherproject_default', 'bridge'] + [self.proj + n for n in self.left.get(kind, [])]
            return subprocess.CompletedProcess(argv, self.list_rc, '\n'.join(names).encode(), b'')
        out = self.logs if 'logs' in argv else b'NAME  STATUS\napp-1  running'
        return subprocess.CompletedProcess(argv, 0, out, b'')

    def compose_calls(self):
        return [(c, e) for c, e in zip(self.cmds, self.envs) if c[:2] == ['docker', 'compose']]


ALL_EXPORTED = (dict.fromkeys(cc.EXPORT_CHECKS, True), '')


class Run(unittest.TestCase):
    def route(self, app, docker=None, exported=ALL_EXPORTED, **kw):
        docker = docker or FakeDocker()
        out = io.StringIO()
        real = cc.wait_and_probe
        with mock.patch.object(cc, 'daemon_up', return_value=True), \
                mock.patch.object(cc.subprocess, 'run', docker), \
                mock.patch.object(cc.secrets, 'token_urlsafe', return_value=TOKEN), \
                mock.patch.object(cc, 'wait_and_probe', lambda base, token: real(base, token, app, 3, lambda s: None)), \
                mock.patch.object(cc, 'export_checks', lambda *a, **k: exported), \
                contextlib.redirect_stdout(out):
            rc = cc.run(ROOT, **kw)
        return rc, out.getvalue(), docker.cmds

    def test_a_failed_export_names_itself_and_prints_ps_and_logs(self):
        report = {}
        bad = ({cc.EXPORT_CHECKS[0]: False, cc.EXPORT_CHECKS[1]: False}, 'the export answered 503: No Chrome or Edge was found')
        rc, out, cmds = self.route(FakeApp(), exported=bad, report=report)
        self.assertEqual(rc, 1)
        self.assertIn('G5 FAIL: PDF export in the container: NOT export makes a PDF of 1 or 2 pages; NOT the PDF reads back', out)
        self.assertIn('(the export answered 503: No Chrome or Edge was found)', out)
        self.assertEqual(report['failed'], list(cc.EXPORT_CHECKS))
        self.assert_diagnostics(out, cmds)
        rc, out, cmds = self.route(FakeApp(), exported=({cc.EXPORT_CHECKS[0]: True, cc.EXPORT_CHECKS[1]: False}, ''))
        self.assertEqual(rc, 1)
        self.assertIn('NOT the PDF reads back in the container', out)
        self.assertNotIn('NOT export makes', out)

    def test_the_pass_line_names_the_export_checks_and_an_override_lands_in_the_clone(self):
        written = []
        real_write = cc.Path.write_text

        def spy(path, text, *a, **k):
            written.append((path.name, text))
            return real_write(path, text, *a, **k)
        with mock.patch.object(cc.Path, 'write_text', spy):
            rc, out, cmds = self.route(FakeApp(), override=cc.MISSING_BROWSER)
        self.assertEqual(rc, 0, out)
        self.assertIn(cc.EXPORT_CHECKS[1], out)
        self.assertEqual(written, [(cc.OVERRIDE, cc.MISSING_BROWSER)])
        self.assertIn('CHROME_BIN: /nonexistent/chromium', cc.MISSING_BROWSER)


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

    def test_every_compose_call_gets_the_run_token_in_one_environment(self):
        """up, exec, ps, logs and down all get SHORTLIST_TOKEN: docker-compose.yml will not load without a token, so
        a call without it fails before it does anything. The export itself is not stubbed, so its exec is real."""
        for app, verbs in ((FakeApp(), {'up', 'exec', 'down'}), (FakeApp(refuse_bare=False), {'up', 'ps', 'logs', 'down'})):
            docker, out = FakeDocker(), io.StringIO()
            real = cc.wait_and_probe
            with self.subTest(verbs=sorted(verbs)), mock.patch.object(cc, 'daemon_up', return_value=True), \
                    mock.patch.object(cc.subprocess, 'run', docker), \
                    mock.patch.object(cc.secrets, 'token_urlsafe', return_value=TOKEN), \
                    mock.patch.object(cc, 'wait_and_probe', lambda base, token: real(base, token, app, 3, lambda s: None)), \
                    mock.patch.object(cc, 'export_probe', return_value=(True, 'dev-1/Robin Example Resume.pdf', '')), \
                    mock.patch.object(cc, 'reads_back', return_value=True), \
                    contextlib.redirect_stdout(out):
                cc.run(ROOT)
                calls = docker.compose_calls()
                seen = {v for c, _ in calls for v in ('up', 'exec', 'ps', 'logs', 'down') if v in c}
                self.assertEqual(seen, verbs, out.getvalue())
                for c, env in calls:
                    self.assertIsNotNone(env, 'no environment passed to: %s' % ' '.join(c))
                    self.assertEqual(env.get('SHORTLIST_TOKEN'), TOKEN, ' '.join(c))
                self.assertEqual(len({tuple(sorted(e.items())) for _, e in calls}), 1, 'one environment for every call')
                self.assertNotIn(TOKEN, out.getvalue())

    def test_a_failed_down_fails_the_run_and_says_why(self):
        report = {}
        rc, out, cmds = self.route(FakeApp(), FakeDocker(down_rc=125), report=report)
        self.assertEqual(rc, 1)
        self.assertIn('G5 FAIL: docker compose down -v failed (rc 125): Error: no such network', out)
        self.assertEqual(report['failed'], ['teardown'])
        rc, out, cmds = self.route(FakeApp(refuse_bare=False), FakeDocker(down_rc=1))   # both failures are named
        self.assertIn('NOT a request with no token is refused (401); docker compose down -v failed (rc 1)', out)

    def test_anything_left_for_the_project_fails_the_run_and_others_are_ignored(self):
        report = {}
        left = {'container': ['_app_1'], 'volume': ['_jobkit-data'], 'network': ['_default']}
        rc, out, cmds = self.route(FakeApp(), FakeDocker(left=left), report=report)
        self.assertEqual(rc, 1)
        proj = next(c[3] for c in cmds if c[:3] == ['docker', 'compose', '-p'])
        self.assertIn('left behind after down -v: container %s_app_1, volume %s_jobkit-data, network %s_default'
                      % (proj, proj, proj), out)
        self.assertNotIn('otherproject', out)
        self.assertEqual(report['failed'], ['teardown'])
        rc, out, cmds = self.route(FakeApp(), FakeDocker(list_rc=1))
        self.assertEqual(rc, 1)
        self.assertIn('container list could not be read (rc 1)', out)

    def test_the_leftover_lists_run_after_the_teardown_and_a_clean_one_passes(self):
        rc, out, cmds = self.route(FakeApp())
        self.assertEqual(rc, 0, out)
        down = next(i for i, c in enumerate(cmds) if c[:2] == ['docker', 'compose'] and 'down' in c)
        lists = [c[:2] for c in cmds[down + 1:]]
        self.assertEqual(lists, [['docker', 'ps'], ['docker', 'volume'], ['docker', 'network']])

    def test_the_control_does_not_fire_when_the_teardown_fails(self):
        report = {}
        bad = (dict.fromkeys(cc.EXPORT_CHECKS, False), 'no browser')
        self.route(FakeApp(), FakeDocker(down_rc=1), exported=bad, report=report)
        self.assertFalse(set(report['failed']) <= set(cc.EXPORT_CHECKS))

    def test_no_daemon_is_unproven_and_no_quickstart_line_fails(self):
        out = io.StringIO()
        with mock.patch.object(cc, 'daemon_up', return_value=False), contextlib.redirect_stdout(out):
            self.assertEqual(cc.run(ROOT), 2)
        self.assertIn('G5 unproven', out.getvalue())
        self.assertTrue(cc.container_commands((ROOT / 'README.md').read_text('utf-8')))
        self.assertEqual(cc.container_commands('## Quickstart\n    python3 server/app.py\n## Next\n'), [])


class Export(unittest.TestCase):
    def test_pdftotext_runs_inside_the_app_container_on_the_exported_file(self):
        seen = []

        def runner(argv, **kw):
            seen.append(argv)
            return subprocess.CompletedProcess(argv, 0, b'Robin Example', b'')
        self.assertEqual(cc.container_text('proj', '.', 'dev-1/Robin Example Resume.pdf', runner), 'Robin Example')
        self.assertEqual(seen, [['docker', 'compose', '-p', 'proj', 'exec', '-T', 'app', 'pdftotext', '-layout',
                                 '/data/out/dev-1/Robin Example Resume.pdf', '-']])

    def test_reads_back_needs_the_name_and_the_bullet_with_spacing_folded(self):
        profile = json.loads(cc.FIXTURE.read_text('utf-8'))
        bullet = profile['roles'][0]['bullets'][0]['text']
        words = bullet.split()
        text = 'Robin\nExample\n' + ' '.join(words[:3]) + '\n   ' + ' '.join(words[3:])
        self.assertTrue(cc.reads_back(text, profile))
        self.assertFalse(cc.reads_back('Robin Example only', profile))
        self.assertFalse(cc.reads_back('', profile))

    def test_the_control_needs_both_runs_to_fail_and_the_second_only_on_export(self):
        def runs(*results):
            it = iter(results)

            def fake(root, override=None, report=None):
                rc, failed = next(it)
                if report is not None:
                    report['failed'] = failed
                return rc
            return fake
        cases = [((1, []), (1, list(cc.EXPORT_CHECKS)), 0),
                 ((1, []), (1, [cc.EXPORT_CHECKS[0], 'health is 200']), 1),   # it failed for another reason
                 ((1, []), (0, []), 1),
                 ((0, []), (1, list(cc.EXPORT_CHECKS)), 1),
                 ((1, []), (2, []), 2)]
        import tempfile
        with tempfile.TemporaryDirectory() as root:
            Path(root, 'README.md').write_text('## Quickstart\n\n    docker compose up --build\n\n## Next\n', 'utf-8')
            for first, second, want in cases:
                with self.subTest(first=first, second=second), mock.patch.object(cc, 'run', runs(first, second)), \
                        contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(cc.control(root), want)


if __name__ == '__main__':
    unittest.main()
