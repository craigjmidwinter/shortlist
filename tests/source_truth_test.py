"""The source list tells the truth: display names only for sources that fetch, every planning note says whether it is
built, and the README names exactly the wired providers and the opt-in scraper. Reads files only; no network."""
try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from core import postings  # noqa: E402
from sources.scrapers import SITES  # noqa: E402

WIRED = {c.id for c in postings.PROVIDERS}
FETCHING = WIRED | set(SITES)
NOT_BUILT = 'Status: not built. Shortlist does not fetch from this source.'
UNWIRED = ('remotive', 'himalayas', 'remoteok', 'hn', 'arbeitnow', 'adzuna')


def notes():
    for f in sorted((ROOT / 'tasks' / 'sources').glob('*.md')):
        text = f.read_text('utf-8')
        m = re.match(r'---\n(.*?)\n---\n', text, re.S)
        yield f.name, m, text


class DisplayNames(unittest.TestCase):
    def names(self):
        js = (ROOT / 'web' / 'sources.js').read_text('utf-8')
        m = re.search(r'const NAMES = \{(.*?)\};', js, re.S)
        self.assertIsNotNone(m)
        return re.findall(r'([A-Za-z0-9_-]+)\s*:', m.group(1))

    def test_every_display_name_is_a_source_that_fetches(self):
        self.assertEqual(WIRED, {'greenhouse', 'lever', 'ashby'})
        self.assertEqual([i for i in self.names() if i not in FETCHING], [])
        self.assertEqual(sorted(self.names()), sorted(FETCHING))

    def test_the_six_unwired_ids_are_gone(self):
        for i in UNWIRED:
            self.assertNotIn(i, self.names())


class PlanningNotes(unittest.TestCase):
    def test_every_note_opens_with_a_status_line_and_built_matches_the_providers(self):
        seen = set()
        for name, m, text in notes():
            self.assertIsNotNone(m, name)
            fid = re.search(r'^id: (.+)$', m.group(1), re.M).group(1).strip()
            first = text[m.end():].splitlines()[0]
            self.assertTrue(first.startswith('Status: '), name)
            if fid in FETCHING:
                seen.add(fid)
                mod = re.fullmatch(r'Status: built \((sources/[a-z_]+\.py), .+\)\.', first)
                self.assertIsNotNone(mod, (name, first))
                self.assertTrue((ROOT / mod.group(1)).is_file(), (name, mod.group(1)))
            else:
                self.assertEqual(first, NOT_BUILT, name)
        self.assertEqual(seen, FETCHING)   # every source that fetches has a note saying it is built


class Readme(unittest.TestCase):
    def test_the_readme_names_exactly_the_sources_that_fetch(self):
        readme = (ROOT / 'README.md').read_text('utf-8')
        item = readme[readme.index('- **Network calls happen only when you ask:**'):]
        item = item[:item.index('\n- ')]
        js = (ROOT / 'web' / 'sources.js').read_text('utf-8')
        names = dict(re.findall(r"([a-z0-9_-]+): '([^']+)'", re.search(r'const NAMES = \{(.*?)\};', js, re.S).group(1)))
        self.assertEqual(set(names), FETCHING)
        for sid in FETCHING:
            self.assertIn(names[sid], item, sid)
        self.assertIn('opt-in Indeed scraper', item)
        for i in ('Remotive', 'Himalayas', 'RemoteOK', 'Remote OK', 'Arbeitnow', 'Adzuna', 'Who is hiring'):
            self.assertNotIn(i, readme)

    def test_the_source_list_names_exactly_the_wired_providers_and_the_opt_in_scraper(self):
        # the full outbound list moved to docs/privacy.md with the rest of the README's depth
        item = next(l for l in (ROOT / 'docs' / 'privacy.md').read_text('utf-8').splitlines() if l.startswith('3. **Enabled sources**'))
        named = set(re.findall(r'`([a-z0-9-]+)`', item)) - {'sources.json'}
        self.assertEqual({n for n in named if not n.startswith('scraper-')}, FETCHING)
        self.assertEqual({n for n in named if n.startswith('scraper-')}, {'scraper-' + s for s in SITES})
        for i in UNWIRED + ('Remotive', 'Himalayas', 'Adzuna', 'Arbeitnow'):
            self.assertNotIn(i, item)


if __name__ == '__main__':
    unittest.main()
