try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core import modules, postings
from sources import base, scrapers

FIX = Path(__file__).parent / 'fixtures' / 'sources'
ALLOW = b'User-agent: *\nAllow: /\n'
SEARCH = dict(keywords=['Engineer'], location='Springfield', remote=False)


class ScrapersTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, JOBKIT_DATA=tmp.name)
        env.start()
        self.addCleanup(env.stop)
        self.now = 1800000000
        self.calls = []
        self.rules = ALLOW
        self.block = None

    def enable(self, site):
        mid = 'scraper-' + site
        modules.enable(mid, modules.start_confirm(mid)['nonce'], True)

    def sleep(self, seconds):
        self.now += seconds

    def open(self, req, timeout):
        self.assertEqual(req.get_method(), 'GET')
        self.assertEqual(dict(req.header_items()), {'User-agent': base.USER_AGENT})
        self.calls.append((req.full_url, self.now))
        site = req.host.split('.')[1]
        if req.selector == '/robots.txt':
            data = self.rules
        elif self.block:
            data = self.block
        else:
            kind = 'job' if req.selector.startswith('/viewjob?') else 'results'
            data = (FIX / (site + '-' + kind + '.html')).read_bytes()
        if isinstance(data, int):
            raise HTTPError(req.full_url, data, '', {}, io.BytesIO())
        response = io.BytesIO(data)
        response.status = 200
        return response

    def run_site(self, site, search=SEARCH):
        src = scrapers.Scraper(site, self.open, self.sleep, lambda: self.now)
        return list(src.list_postings(search)), src.error

    def test_off(self):
        for site in scrapers.SITES:
            with self.assertRaises(modules.ModuleOff):
                self.run_site(site)
        postings.refresh(self.open, self.sleep, SEARCH)
        self.assertFalse(self.calls)

    def test_pages_and_pacing(self):
        self.rules += b'User-agent: Shortlist\nCrawl-delay: 8\nAllow: /'
        site, url, date = 'indeed', '/viewjob?jk=abc123', '1 day ago'
        self.enable(site)
        self.calls.clear()
        items, err = self.run_site(site, dict(SEARCH, remote=True))
        self.assertFalse(err)
        self.assertEqual(len(self.calls), 4)
        self.assertIn('Springfield', self.calls[1][0])
        self.assertIn('Engineer', self.calls[1][0])
        self.assertIn('sc=', self.calls[2][0])
        for a, b in zip(self.calls, self.calls[1:]):
            self.assertGreater(b[1] - a[1], 8)
        p, = items
        self.assertEqual((p.title, p.company, p.location, p.description, p.posted_at, p.url),
                         ('Engineer', 'Example Corp', 'Springfield', 'Build tools & tests.', date,
                          scrapers.SITES[site] + url))

    def test_refresh_dedupe(self):
        for site in scrapers.SITES:
            self.enable(site)
        rows = postings.refresh(self.open, self.sleep, SEARCH)
        rows += postings.refresh(self.open, self.sleep, SEARCH)
        self.assertEqual([r['added'] for r in rows if r['ran']], [1, 0])
        self.assertEqual(len(postings.load_all()), 1)

    def test_robots(self):
        for site, root in scrapers.SITES.items():
            self.enable(site)
            for self.rules in (404, 503, b'\xff', b'', b'unreadable', ALLOW + b'User-agent: Shortlist\nDisallow: /jobs'):
                self.calls.clear()
                items, err = self.run_site(site)
                self.assertFalse(items)
                self.assertIn('does not allow' if isinstance(self.rules, bytes) and b'Disallow' in self.rules else 'no robots.txt', err)
                self.assertEqual([c[0] for c in self.calls], [root + '/robots.txt'])
            self.rules = ALLOW + b'User-agent: Shortlist\nDisallow: /viewjob'
            self.calls.clear()
            self.assertIn('does not allow', self.run_site(site)[1])
            self.assertEqual(len(self.calls), 2)

    def test_blocks(self):
        for site in scrapers.SITES:
            self.enable(site)
            for self.block in (403, 429, 999, (FIX / 'challenge.html').read_bytes(), (FIX / 'login.html').read_bytes()):
                self.now += 86400
                self.calls.clear()
                items, err = self.run_site(site)
                self.assertIn('rest of the day', err)
                self.assertEqual(self.run_site(site), ([], err))
                self.assertEqual(len(self.calls), 2)
                with patch('sources.scrapers.time.time', return_value=self.now):
                    self.assertIn(err, [m['note'] for m in modules.listing()])

    def test_caps(self):
        for site in scrapers.SITES:
            self.enable(site)
            self.calls.clear()
            for n in range(3):
                err = self.run_site(site, dict(SEARCH, keywords=list('abcdefghijk')))[1]
                self.assertIn("this run" if n < 2 else "Daily", err)
                self.assertEqual(len(self.calls), (n + 1) * 10)
            self.assertIn('Daily', self.run_site(site)[1])
            self.assertEqual(len(self.calls), 30)
            self.assertGreater(self.calls[10][1] - self.calls[9][1], 5)
            self.now += 86400
            self.assertTrue(self.run_site(site)[0])

    def test_disable_during_wait(self):
        self.enable('indeed')
        src = scrapers.Scraper('indeed', self.open, lambda _: modules.disable('scraper-indeed'))
        with self.assertRaises(modules.ModuleOff):
            list(src.list_postings(SEARCH))
        self.assertEqual(len(self.calls), 1)

    def test_block_at_robots(self):
        self.enable('indeed')
        self.rules = 429
        self.assertIn('429', self.run_site('indeed')[1])
        self.assertIn('429', self.run_site('indeed')[1])
        self.assertEqual(len(self.calls), 1)
