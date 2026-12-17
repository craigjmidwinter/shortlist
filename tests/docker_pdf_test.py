"""PDF export in the Docker image, and the conditions it runs under (docs/security.md, "PDF export in the Docker
image"): (a) the no-sandbox switch is set by the image only, and unset means sandboxed; (b) a non-root user and no
added privilege anywhere; (c) the browser prints only the app's own HTML and fetches nothing while it does (a real
browser, a local server that counts requests, and a control run without the guard that does see them); (d) headless,
with a fresh temporary profile deleted after each render; (e) the paragraph in docs/security.md. The image build and
the export from the running container are proven by tools/container_check.py (CI's container step)."""
try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import os
import re
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))
from core import render_resume as rr  # noqa: E402

NAMES = ('SHORTLIST_BROWSER_NO_SANDBOX', 'JOBKIT_BROWSER_NO_SANDBOX')


def tracked():
    out = subprocess.run(['git', '-C', str(ROOT), 'ls-files'], capture_output=True, text=True).stdout.split('\n')
    return [f for f in out if f]


def dockerfile():
    return (ROOT / 'Dockerfile').read_text('utf-8')


class SetOnlyInTheImage(unittest.TestCase):
    """(a)"""

    def test_unset_means_sandboxed_whoever_runs_it(self):
        clean = {k: v for k, v in os.environ.items() if k not in NAMES}
        for euid in (0, 1000):
            with self.subTest(euid=euid), mock.patch.dict(os.environ, clean, clear=True), \
                    mock.patch.object(os, 'geteuid', lambda: euid, create=True):
                self.assertEqual(rr._sandbox_flags(), [])
        with mock.patch.dict(os.environ, dict(clean, SHORTLIST_BROWSER_NO_SANDBOX='1'), clear=True):
            self.assertEqual(rr._sandbox_flags(), ['--no-sandbox'])

    def test_the_dockerfile_is_the_only_file_that_sets_it(self):
        self.assertRegex(dockerfile(), r'(?m)^ENV SHORTLIST_BROWSER_NO_SANDBOX=1$')
        # config, scripts and the image: NAME=1 or NAME: 1; code: an assignment into the environment or a dict
        setting = re.compile(r'BROWSER_NO_SANDBOX["\']?\s*[=:]\s*["\']?1\b')
        in_code = re.compile(r'(?:environ\b[^\n]*BROWSER_NO_SANDBOX[^\n]*(?:\]\s*=|,)\s*["\']1|'
                             r'["\'](?:SHORTLIST|JOBKIT)_BROWSER_NO_SANDBOX["\']\s*:\s*["\']1|BROWSER_NO_SANDBOX=["\']1)')
        hits = []
        for f in tracked():
            if f.startswith('tests/') or f.endswith(('.md', '.png', '.pdf', '.woff2')):
                continue   # tests set it for their own runs; docs tell a person how to turn it on
            text = (ROOT / f).read_text('utf-8', errors='replace')
            if (in_code if f.endswith(('.py', '.js')) else setting).search(text):
                hits.append(f)
        self.assertEqual(hits, ['Dockerfile'])
        self.assertNotIn('NO_SANDBOX', (ROOT / 'docker-compose.yml').read_text('utf-8'))
        self.assertNotIn('NO_SANDBOX', (ROOT / 'package.json').read_text('utf-8'))


class NonRootNoPrivilege(unittest.TestCase):
    """(b)"""

    def test_the_image_runs_as_a_fixed_non_root_user_that_owns_the_data_folder(self):
        text = dockerfile()
        users = re.findall(r'(?m)^USER\s+(\S+)', text)
        self.assertEqual(users, ['10001:10001'])
        self.assertLess(text.index('USER 10001'), text.index('CMD '))
        self.assertIn('chown 10001:10001 /data', text)
        self.assertNotRegex((ROOT / 'docker-compose.yml').read_text('utf-8'), r'(?m)^\s*user\s*:')

    def test_no_added_privilege_anywhere_in_compose_the_image_or_the_docs(self):
        forbidden = re.compile(r'(?i)--privileged|privileged\s*:\s*true|SYS_ADMIN|seccomp\s*[=:]\s*unconfined|'
                               r'cap_add|--cap-add|security_opt|--security-opt')
        files = ['Dockerfile', 'docker-compose.yml', 'README.md'] + [f for f in tracked() if
                                                                     f.startswith(('docs/', '.github/'))]
        hits = [f for f in files if f.endswith(('.md', '.yml', '.yaml', 'Dockerfile')) and
                forbidden.search((ROOT / f).read_text('utf-8', errors='replace'))]
        self.assertEqual(hits, [])

    def test_the_image_has_the_browser_and_the_pdf_reader(self):
        text = dockerfile()
        self.assertIn('apt-get install -y --no-install-recommends chromium poppler-utils', text)
        self.assertIn('CHROME_BIN=/usr/bin/chromium', text)
        self.assertNotIn('pip install', text)   # pdftotext is read first; pypdf is not needed in the image


class Counter(BaseHTTPRequestHandler):
    def do_GET(self):
        self.server.hits.append(self.path)
        body = b'body{}' if self.path.endswith('.css') else b'x'
        self.send_response(200)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


class NoRemoteFetch(unittest.TestCase):
    """(c) A real browser render of a page that names remote resources in every way a page can."""

    def setUp(self):
        self.srv = ThreadingHTTPServer(('127.0.0.1', 0), Counter)
        self.srv.hits = []
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        port = self.srv.server_address[1]
        self.base = 'http://127.0.0.1:%d' % port
        b = self.base
        self.page = ('<!DOCTYPE html><html><head><meta charset="utf-8"><link rel="stylesheet" href="%s/sheet.css">'
                     '<style>@import url("%s/import.css"); @font-face{font-family:X;src:url(%s/font.woff2)} '
                     'body{background:url(%s/bg.png);font-family:X}</style><script src="%s/script.js"></script>'
                     '</head><body><p>Robin Example</p><img src="%s/img.png"><img src="http://localhost:%d/name.png">'
                     '<iframe src="%s/frame.html"></iframe></body></html>' % (b, b, b, b, b, b, port, b))
        self.nav = ('<!DOCTYPE html><html><head><meta http-equiv="refresh" content="0;url=%s/nav.html"></head>'
                    '<body><p>Robin Example</p></body></html>' % b)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def export(self, doc, name):
        out = rr.export_pdf(doc, self.dir / name)
        self.assertTrue(Path(out).read_bytes().startswith(b'%PDF'))

    def test_a_page_naming_remote_urls_fetches_none_of_them(self):
        self.export(self.page, 'page.pdf')
        self.export(self.nav, 'nav.pdf')
        self.assertEqual(self.srv.hits, [])

    def test_each_layer_alone_already_blocks_every_fetch(self):
        with mock.patch.object(rr, 'OFFLINE_FLAGS', []):   # the document's policy alone
            self.export(self.page, 'policy.pdf')
        with mock.patch.object(rr, 'offline', lambda d: d):   # the browser flags alone (the proxy and the resolver)
            self.export(self.page, 'flags.pdf')
            self.export(self.nav, 'flags-nav.pdf')
        self.assertEqual(self.srv.hits, [])

    def test_control_without_the_guard_the_same_page_does_fetch(self):
        # proves the counter can see a fetch: the guard is what stops them
        with mock.patch.object(rr, 'OFFLINE_FLAGS', []), mock.patch.object(rr, 'offline', lambda d: d):
            self.export(self.page, 'open.pdf')
        self.assertTrue(self.srv.hits)

    def test_one_fixture_render_with_the_guard_finishes_well_under_the_export_timeout(self):
        # the guard must not slow a render down (a SOCKS proxy form did, several times over): a third of the timeout
        import json
        import time
        profile = json.loads((ROOT / 'tests' / 'fixtures' / 'robin-full.json').read_text('utf-8'))
        doc = rr.render_html(profile)
        start = time.monotonic()
        self.export(doc, 'robin.pdf')
        took = time.monotonic() - start
        print('\n  one guarded fixture render: %.1f s (export timeout %d s)' % (took, rr.RENDER_TIMEOUT))
        self.assertLess(took, rr.RENDER_TIMEOUT / 3)
        self.assertEqual(self.srv.hits, [])

    def test_the_policy_is_the_first_thing_in_the_head(self):
        doc = rr.offline('<html><head lang="en"><meta charset="utf-8"></head></html>')
        self.assertTrue(doc.startswith('<html><head lang="en"><meta http-equiv="Content-Security-Policy" content="default-src \'none\';'))
        self.assertTrue(rr.offline('<p>x</p>').startswith('<meta http-equiv="Content-Security-Policy"'))


class HeadlessFreshProfile(unittest.TestCase):
    """(d) Headless, with the guard on every render. The fresh temporary browser profile, a new one per render and
    removed after a success and after an error, is proven by tests/gates_test.py (BrowserProfile)."""

    def test_each_render_is_headless_and_guarded(self):
        seen = []

        def fake_run(cmd, **kw):
            seen.append((cmd, Path(cmd[-1].replace('file://', '')).read_text('utf-8')))
            out = [c for c in cmd if c.startswith(('--print-to-pdf=', '--screenshot='))][0].split('=', 1)[1]
            Path(out).write_bytes(b'x')

        with mock.patch.object(rr, 'find_browser', return_value='browser-x'), mock.patch.object(rr.subprocess, 'run', fake_run), \
                tempfile.TemporaryDirectory() as d:
            rr.export_pdf('<html><head></head><body>x</body></html>', Path(d) / 'a.pdf')
            rr.export_png('<html><head></head><body>x</body></html>', Path(d) / 'a.png')
        self.assertEqual(len(seen), 2)
        for cmd, src in seen:
            self.assertEqual(cmd[1], '--headless')
            for flag in rr.OFFLINE_FLAGS:
                self.assertIn(flag, cmd)
            self.assertIn('Content-Security-Policy', src)

    def test_the_profile_check_lives_in_the_gates_test(self):
        import gates_test
        self.assertTrue(hasattr(gates_test.BrowserProfile, 'test_fresh_temp_profile_removed_after_ok_and_error'))


class SecurityDoc(unittest.TestCase):
    """(e)"""

    def test_one_short_paragraph_says_it_plainly(self):
        text = (ROOT / 'docs' / 'security.md').read_text('utf-8')
        part = text.split('## PDF export in the Docker image', 1)[1].strip().split('\n\n')[0]
        for words in ('only the image (the Dockerfile) sets it', 'non-root user (uid 10001)', 'adds no capability',
                      'default seccomp profile', "host's `127.0.0.1` only", 'fresh temporary profile that is deleted',
                      'nothing is fetched while it prints'):
            self.assertIn(words, part)
        self.assertLess(len(part.split()), 160)


if __name__ == '__main__':
    unittest.main()
