"""Embedded résumé fonts: every design names a font the repository carries, with its licence, and the printed
document holds the faces itself, so no installed font decides page count or fill."""
try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import base64, json, re, sys, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from core import fonts, render_cover, render_resume as rr, resume_style as styles, tailor
from server import app

PROFILE = json.loads((ROOT / 'fixtures' / 'robin-profile.json').read_text('utf-8'))
FIRST = re.compile(r'^"(%s)", (sans-serif|serif|monospace)$' % '|'.join(fonts.FAMILIES))


class Files(unittest.TestCase):
    def test_every_family_has_its_files_and_licence(self):
        for fam, folder in fonts.FAMILIES.items():
            with self.subTest(family=fam):
                lic = (fonts.DIR / folder / 'OFL.txt').read_text('utf-8')
                self.assertIn('SIL Open Font License, Version 1.1', lic)
                self.assertIn(fam, lic.splitlines()[0])
                self.assertNotIn('with Reserved Font Name', lic.split('This Font Software')[0])
                for subset, weight, style in fonts._FACES:
                    raw = (fonts.DIR / folder / ('%s-%s-%d-%s.woff2' % (folder, subset, weight, style))).read_bytes()
                    self.assertEqual(raw[:4], b'wOF2')
        readme = (fonts.DIR / 'README.md').read_text('utf-8')
        for fam, folder in fonts.FAMILIES.items():
            self.assertIn('`%s/OFL.txt`' % folder, readme)
        self.assertEqual(sorted(p.name for p in fonts.DIR.iterdir() if p.is_dir()), sorted(fonts.FAMILIES.values()))


class Stacks(unittest.TestCase):
    def test_every_design_starts_with_an_embedded_font(self):
        for t in rr.templates():
            tokens = json.loads((rr.TEMPLATES / t / 'tokens.json').read_text('utf-8'))
            for k in ('font_display', 'font_body'):
                self.assertRegex(tokens[k], FIRST, (t, k))
        for k, stack in styles.FONTS.items():
            self.assertRegex(stack, FIRST, k)

    def test_documents_carry_their_faces(self):
        docs = [('resume ' + t, rr.render_html(PROFILE, t)) for t in rr.templates()]
        docs += [('style ' + n, rr.render_html(PROFILE, options={'style': s})) for n, s in styles.PRESETS.items()]
        d = tailor.Draft(posting_id='p1', cover=[{'text': 'I build reliable services in Python.', 'cites': ['skill-python', 'role-1']}])
        docs += [('cover ' + t, render_cover.render_cover_html(d, PROFILE, None, t)) for t in render_cover.templates()]
        for name, doc in docs:
            with self.subTest(doc=name):
                fams = fonts.families(doc)
                self.assertTrue(fams)
                for fam in fams:
                    self.assertIn('@font-face{font-family:"%s";font-style:normal;font-weight:400;' % fam, doc)
                    self.assertIn('@font-face{font-family:"%s";font-style:normal;font-weight:700;' % fam, doc)
                self.assertEqual('font-style:italic;font-weight:400' in doc,
                                 'italic' in fonts.without_faces(doc).split('</style>')[0])
                self.assertNotIn('latin-ext', doc)
                self.assertNotRegex(fonts.without_faces(doc), r'@font-face|url\(')
                self.assertIn('font-variant-ligatures:none', doc)
                for m in re.finditer(r'base64,([A-Za-z0-9+/=]+)\)', doc):
                    self.assertEqual(base64.b64decode(m.group(1))[:4], b'wOF2')

    def test_extended_latin_only_when_the_text_needs_it(self):
        p = json.loads(json.dumps(PROFILE))
        p['summary'] = 'Built the Sample Labs \u0175idget service.'   # w with a circumflex: latin-ext
        doc = rr.render_html(p)
        self.assertIn('U+0100-02BA', doc)
        self.assertEqual(doc.count('@font-face{font-family:"Arimo";'), 4)
        self.assertNotIn('U+0100-02BA', rr.render_html(PROFILE))

    def test_page_text_never_adds_a_family(self):
        p = json.loads(json.dumps(PROFILE))
        p['summary'] = 'Inter Cousine Gelasio italic'
        self.assertEqual(fonts.families(rr.render_html(p)), ['Arimo'])
        self.assertEqual(fonts.embed('<p>no style</p>'), '<p>no style</p>')

    def test_the_preview_policy_allows_inline_fonts_only(self):
        csp = app.csp('x' * 24, page=True)
        self.assertIn('font-src data:;', csp)
        self.assertNotRegex(csp, r"font-src[^;]*(https|'self'|\*)")


if __name__ == '__main__':
    unittest.main()
