try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import copy, html, json, os, re, tempfile, unittest
from pathlib import Path
from core import fonts, render_resume as rr

FIX = Path(__file__).resolve().parent.parent / 'fixtures' / 'robin-profile.json'
HEADINGS = {'Summary', 'Experience', 'Contact', 'Skills', 'Education', 'Core Competencies', 'Projects'}


def prof():
    return json.loads(FIX.read_text('utf-8'))


def all_ids(p):
    ids = {x['id'] for k in ('roles', 'skills', 'education') for x in p[k]}
    ids |= {b['id'] for r in p['roles'] for b in r['bullets']}
    return ids


def texts(doc):
    body = doc.split('</style>', 1)[1]
    return [html.unescape(t).strip() for t in re.findall(r'>([^<>]+)<', body) if t.strip()]


class RenderTest(unittest.TestCase):
    def test_both_templates_render(self):
        self.assertEqual(rr.templates(), ['classic', 'ledger', 'two-rail'])
        for t in rr.templates():
            doc = rr.render_html(prof(), t)
            self.assertIn('Robin Example', doc)
            self.assertIn('Senior Software Engineer', doc)

    def test_two_rail_has_main_first_in_dom(self):
        doc = rr.render_html(prof(), 'two-rail')
        self.assertIn('size:A4', doc)
        self.assertLess(doc.index('<main>'), doc.index('<aside>'))
        self.assertLess(doc.index('data-section="experience"'), doc.index('data-section="skills"'))
        main, rail = doc.split('<aside>')
        self.assertIn('data-section="summary"', main)
        self.assertIn('data-section="skills"', rail)
        self.assertIn('data-section="education"', rail)
        self.assertIn('data-section="contact"', rail)

    def test_page_size_selectable(self):
        self.assertIn('size:Letter', rr.render_html(prof(), options={'page': 'Letter'}))
        with self.assertRaises(rr.RenderError):
            rr.render_html(prof(), options={'page': 'Tabloid'})

    def test_data_ids_resolve_and_cover_items(self):
        p = prof()
        for t in rr.templates():
            doc = rr.render_html(p, t)
            cited = set(re.findall(r'data-item="([^"]+)"', doc))
            self.assertTrue(cited <= all_ids(p), cited - all_ids(p))
            self.assertTrue(all_ids(p) <= cited, all_ids(p) - cited)

    def test_every_text_comes_from_the_profile(self):
        p = prof()
        corpus = json.dumps(p)
        for t in rr.templates():
            for s in texts(rr.render_html(p, t)):
                if s in HEADINGS or re.fullmatch(r'[A-Z][a-z]{2} \d{4}( \u2013 (Present|[A-Z][a-z]{2} \d{4}))?|\d{4} \u2013 \d{4}|/', s):
                    continue
                parts = [x.strip().rstrip(':') for x in re.split(r'[,|]', s)]
                parts = [x for x in parts if not re.fullmatch(r'[A-Z][a-z]{2} \d{4}( \u2013 (Present|[A-Z][a-z]{2} \d{4}))?|\d{4} \u2013 \d{4}', x)]
                for part in parts:
                    self.assertIn(part, corpus.replace('\\"', '"'), (t, s))

    def test_tokens_change_output(self):
        base = rr.render_html(prof())
        opts = {'font_display': 'Georgia, serif', 'accent': '#1a4d8f', 'spacing': 'roomy'}
        doc = rr.render_html(prof(), options=opts)
        self.assertIn('Georgia, serif', doc)
        self.assertIn('#1a4d8f', doc)
        self.assertIn('--k:1.15', doc)
        self.assertNotEqual(base, doc)

    def test_tokens_from_profile_preferences(self):
        p = prof(); p['preferences']['render'] = {'accent': '#1a4d8f'}
        self.assertIn('#1a4d8f', rr.render_html(p))

    def test_section_order(self):
        doc = rr.render_html(prof(), 'ledger', {'section_order': ['education', 'experience']})
        self.assertLess(doc.index('data-section="education"'), doc.index('data-section="experience"'))
        self.assertNotIn('data-section="skills"', doc)
        with self.assertRaises(rr.RenderError):
            rr.render_html(prof(), options={'section_order': ['hobbies']})

    def test_bad_inputs_give_plain_errors(self):
        for kw in ({'template': 'nope'}, {'options': {'accent': '#eeeeee'}}, {'options': {'accent': 'red'}},
                   {'options': {'font_body': 'a}b{'}}, {'options': {'spacing': 'tiny'}}):
            with self.assertRaises(rr.RenderError):
                rr.render_html(prof(), **kw)

    def test_escaping(self):
        p = prof(); p['contact']['name'] = '<script>alert(1)</script>'
        p['roles'][0]['bullets'][0]['text'] = 'A & B "quoted"'
        doc = rr.render_html(p)
        self.assertNotIn('<script>alert', doc)
        self.assertIn('A &amp; B &quot;quoted&quot;', doc)

    def test_empty_profile_does_not_crash(self):
        p = prof()
        for k in ('roles', 'skills', 'education'):
            p[k] = []
        p['summary'] = ''; p['contact'] = {'name': '', 'email': '', 'phone': '', 'location': '', 'links': []}
        for t in rr.templates():
            rr.render_html(p, t)

    def test_no_external_resources(self):
        for t in rr.templates():
            doc = rr.render_html(prof(), t)
            self.assertTrue(fonts.families(doc), t)                 # its fonts are carried inside it
            self.assertNotRegex(fonts.without_faces(doc), r'(?i)(src|href)\s*=|url\(|@import|https?:|@font-face')

    def test_pdf_missing_browser_is_a_plain_error(self):
        old = os.environ.get('CHROME_BIN')
        os.environ['CHROME_BIN'] = os.path.join(tempfile.gettempdir(), 'no-such-browser')
        try:
            with self.assertRaises(rr.RenderError) as cm:
                rr.export_pdf(rr.render_html(prof()), os.path.join(tempfile.gettempdir(), 'x.pdf'))
            self.assertIn('No Chrome or Edge', str(cm.exception))
        finally:
            if old is None:
                os.environ.pop('CHROME_BIN', None)
            else:
                os.environ['CHROME_BIN'] = old

    @unittest.skipUnless(rr.find_browser(), 'no Chrome or Edge on this machine')
    def test_pdf_export(self):
        with tempfile.TemporaryDirectory() as d:
            for t in rr.templates():
                out = rr.export_pdf(rr.render_html(prof(), t), os.path.join(d, t + '.pdf'))
                self.assertEqual(Path(out).read_bytes()[:5], b'%PDF-')

    @unittest.skipUnless(rr.find_browser(), 'no Chrome or Edge on this machine')
    def test_long_profile_paginates_in_both_sizes(self):
        # pages and size from the file itself (standard library); the text as an ATS reads it (pdftotext, or pypdf),
        # which fails rather than skips when neither is installed (ats_check.NoExtractor)
        from core import ats_check
        long = json.loads((FIX.parent.parent / 'tests' / 'fixtures' / 'robin-long.json').read_text('utf-8'))
        # compared without spaces and hyphens: a line that breaks after "one-" reads back as "onepage" (pdftotext
        # joins a hyphenated line end)
        bullets = [re.sub(r'[\s-]+', '', b['text']) for r in rr.renderable(long)['roles'] for b in r['bullets']]
        self.assertGreaterEqual(len(bullets), 30)
        with tempfile.TemporaryDirectory() as d:
            for t in rr.templates():
                for page, w in (('A4', 595), ('Letter', 612)):
                    out = rr.export_pdf(rr.render_html(long, t, {'page': page}), os.path.join(d, '%s-%s.pdf' % (t, page)))
                    self.assertGreaterEqual(rr.page_count(out), 2)
                    boxes = re.findall(rb'/MediaBox\s*\[\s*0 0 ([\d.]+) [\d.]+\s*\]', Path(out).read_bytes())
                    self.assertTrue(boxes)
                    self.assertEqual({round(float(b)) for b in boxes}, {w})
                    text, _pages, _tool = ats_check.extract_text(out, layout=False)
                    self.assertIn('Support Engineer', ' '.join(text.split()))
                    text = re.sub(r'[\s-]+', '', text)
                    # nothing is lost across the page break: every bullet of the long profile is in the text, once
                    for bullet in bullets:
                        self.assertEqual(text.count(bullet), 1, (t, page, bullet))


if __name__ == '__main__':
    unittest.main()
