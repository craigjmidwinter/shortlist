"""The README rewrite: nothing true was deleted, and every relative link resolves.

Coverage: every sentence of the README as it was at 26f9786 (a fixed fixture, tests/fixtures/readme-26f9786.json)
appears in README.md or one of the four pages its depth moved to (docs/privacy.md, guide.md, modules.md and
security.md), ignoring whitespace, heading marks, quote marks and link targets. A sentence fixed because it was wrong
is listed in the fixture under "replaced", with its new wording and the reason. Links: every relative link and image
in README.md and those pages names a file that exists, and an anchor names a heading in it. Reads files only."""
try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PAGES = ('README.md', 'docs/privacy.md', 'docs/guide.md', 'docs/modules.md', 'docs/security.md')
FIXTURE = ROOT / 'tests' / 'fixtures' / 'readme-26f9786.json'


def norm(text):
    text = re.sub(r'\[([^\]]*)\]\([^)\s]*\)', r'\1', text)   # a link counts as its text
    text = re.sub(r'(?m)^[ \t]*#{1,6}[ \t]+', '', text)        # heading marks, whatever the level
    text = re.sub(r'(?m)^[ \t]*>[ \t]?', '', text)             # quote marks
    return re.sub(r'\s+', ' ', text).strip()


def sentences(markdown):
    """How the fixture was made from the old README: each block (blank-line separated), normalised, cut after . ! ?"""
    out = []
    for block in re.split(r'\n[ \t]*\n', markdown):
        for s in re.split(r'(?<=[.!?])\s+(?=[A-Z0-9"`*(\[])', norm(block)):
            if s:
                out.append(s)
    return out


def corpus(pages=PAGES):
    return norm('\n\n'.join((ROOT / p).read_text('utf-8') for p in pages))


def missing(fixture, text):
    """The old sentences found nowhere in `text`; a replaced one counts when its new wording is there instead."""
    replaced = {r['old']: r for r in fixture['replaced']}
    gone = []
    for s in fixture['sentences']:
        r = replaced.get(s)
        if r is not None:
            if norm(r['new']) not in text or (s in text):
                gone.append(s)
        elif s not in text:
            gone.append(s)
    return gone


def slug(heading):
    """The anchor GitHub makes for a heading."""
    h = re.sub(r'\[([^\]]*)\]\([^)]*\)', r'\1', heading).strip().lower()
    h = re.sub(r'[^\w\- ]', '', h)
    return h.replace(' ', '-')


def anchors(path):
    text = re.sub(r'(?ms)^```.*?^```', '', path.read_text('utf-8'))
    return {slug(m.group(1)) for m in re.finditer(r'(?m)^#{1,6}\s+(.+?)\s*$', text)}


def links(path):
    text = path.read_text('utf-8')
    text = re.sub(r'`[^`\n]*`', '', text)   # code spans are not links
    return re.findall(r'!?\[[^\]]*\]\(([^)\s]+)\)', text)


class Coverage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixture = json.loads(FIXTURE.read_text('utf-8'))

    def test_every_old_sentence_is_in_the_readme_or_a_docs_page(self):
        self.assertGreater(len(self.fixture['sentences']), 250)
        self.assertEqual(missing(self.fixture, corpus()), [])

    def test_each_replaced_sentence_gives_its_new_wording_and_a_reason(self):
        # the Docker binding sentence, which was wrong (the image alone binds 127.0.0.1), and the sandbox sentence,
        # which changed (root no longer turns the sandbox off; only the Docker image sets the switch)
        self.assertEqual([r['old'][-60:] for r in self.fixture['replaced']],
                         [' use `docker compose up` (it publishes on `127.0.0.1` only).',
                          'container) or when you set `SHORTLIST_BROWSER_NO_SANDBOX=1`.'])
        for r in self.fixture['replaced']:
            self.assertIn(r['old'], self.fixture['sentences'])
            self.assertTrue(r['new'].strip() and r['reason'].strip(), r)

    def test_the_check_fails_when_a_page_or_a_sentence_is_gone(self):
        without = corpus([p for p in PAGES if p != 'docs/modules.md'])
        self.assertTrue(any('Mail triage' in s for s in missing(self.fixture, without)))
        one = 'Idle connections are closed after 30 s.'
        self.assertIn(one, self.fixture['sentences'])
        self.assertEqual(missing(self.fixture, corpus().replace(one, '')), [one])
        # a replaced sentence counts only when its new wording is there and the old one is not
        fake = dict(self.fixture, replaced=self.fixture['replaced'] + [
            {'old': one, 'new': 'Idle connections close after 30 seconds.', 'reason': 'x'}])
        self.assertEqual(missing(fake, corpus()), [one])
        self.assertEqual(missing(fake, corpus().replace(one, 'Idle connections close after 30 seconds.')), [])

    def test_the_fixture_is_the_old_readme_cut_the_same_way(self):
        sample = '## Limits\n\nIt does not submit\napplications. LinkedIn input is [yours](x.md) only.\n\n> Status: v0.1.\n'
        self.assertEqual(sentences(sample), ['Limits', 'It does not submit applications.',
                                             'LinkedIn input is yours only.', 'Status: v0.1.'])


class Links(unittest.TestCase):
    def test_every_relative_link_in_the_readme_and_the_four_pages_resolves(self):
        seen = 0
        for page in PAGES:
            src = ROOT / page
            for target in links(src):
                if re.match(r'^[a-z][a-z0-9+.-]*:', target):   # https:, mailto: and the like are not relative
                    continue
                seen += 1
                path, _, anchor = target.partition('#')
                dest = (src.parent / path).resolve() if path else src
                with self.subTest(page=page, link=target):
                    self.assertTrue(dest.is_file(), dest)
                    self.assertTrue(dest.is_relative_to(ROOT), dest)
                    if anchor:
                        self.assertEqual(dest.suffix, '.md')
                        self.assertIn(anchor, anchors(dest))
        self.assertGreater(seen, 15)

    def test_the_provider_anchor_is_kept(self):
        self.assertIn('docs/privacy.md#what-is-sent-to-the-provider', (ROOT / 'README.md').read_text('utf-8'))
        self.assertIn('what-is-sent-to-the-provider', anchors(ROOT / 'docs' / 'privacy.md'))

    def test_a_broken_link_or_anchor_is_caught(self):
        self.assertNotIn('no-such-heading', anchors(ROOT / 'docs' / 'privacy.md'))
        self.assertFalse((ROOT / 'docs' / 'no-such-page.md').is_file())
        self.assertEqual(slug('Outbound calls (read before you start)'), 'outbound-calls-read-before-you-start')



def words(markdown):
    """The words a reader sees: links and images as their text, no heading, quote, table or emphasis marks."""
    t = re.sub(r'!?\[([^\]]*)\]\([^)]*\)', r'\1', markdown)
    t = re.sub(r'(?m)^\s*#+\s*', '', t)
    t = re.sub(r'(?m)^\s*>\s?', '', t)
    t = re.sub(r'(?m)^\|?[-| ]+\|?$', '', t)
    return re.sub(r'[*`|]', ' ', t).split()


class Bars(unittest.TestCase):
    def setUp(self):
        self.readme = (ROOT / 'README.md').read_text('utf-8')

    def test_800_to_1200_words(self):
        self.assertTrue(800 <= len(words(self.readme)) <= 1200, len(words(self.readme)))

    def test_no_paragraph_or_list_item_over_4_lines_at_120_columns(self):
        for block in re.split(r'\n\s*\n|\n(?=- |\|)', self.readme):   # a list item or a table row is its own
            lines = sum(max(1, -(-len(l) // 120)) for l in block.split('\n'))
            self.assertLessEqual(lines, 4, block[:80])

    def test_the_first_screen_says_what_it_is_the_privacy_line_and_shows_the_list(self):
        top = '\n'.join(self.readme.splitlines()[:25])
        self.assertIn('runs on your computer and does the tedious half of a job search', top)
        self.assertIn("Your data doesn't leave your machine unless you tell it to", top)
        self.assertIn('](docs/img/ux/04-home.png)', top)


class Standards(unittest.TestCase):
    def test_the_gate_passes_and_still_fails_without_the_linked_page(self):
        import shutil
        import sys
        import tempfile
        sys.path.insert(0, str(ROOT / 'tools'))
        import standards_check
        self.assertEqual(standards_check.check(ROOT), [])
        with tempfile.TemporaryDirectory() as t:
            for f in standards_check.REQUIRED + ['docs/privacy.md', 'docs/guide.md']:
                (Path(t) / f).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(ROOT / f, Path(t) / f)
            self.assertEqual(standards_check.check(t), [])
            (Path(t) / 'docs' / 'guide.md').unlink()
            self.assertEqual(standards_check.check(t), ['README lacks ## Limits'])
            (Path(t) / 'README.md').write_text((ROOT / 'README.md').read_text('utf-8').replace('](docs/privacy.md', '](x.md'), 'utf-8')
            self.assertEqual(standards_check.check(t), ['README lacks ## Outbound calls', 'README lacks ## Limits'])


if __name__ == '__main__':
    unittest.main()
