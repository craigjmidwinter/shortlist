"""Offline template contract, gated preview, export and real print tests."""
try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import base64
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core import fonts, render_resume as rr, resume_style as styles, tailor, resume_design
from server import app, resume_preview

RGB = base64.b64encode(bytes([80, 140, 155]) * 160 * 160).decode()


def fixture(name='robin-full'):
    return json.loads((ROOT / 'tests' / 'fixtures' / (name + '.json')).read_text())


def text_of(doc):
    def flatten(nodes):
        for n in nodes:
            if isinstance(n, str):
                if n.strip():
                    yield n
            else:
                yield from flatten(n[2])
    return list(flatten(resume_preview.describe(doc)['nodes']))


class Styles(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'needs node')
    def test_local_and_https_reads(self):
        subprocess.run(['node', str(ROOT / 'tests/js/template.test.js')], check=True, timeout=20)

    def test_round_trip_and_exact_same_text(self):
        p = fixture()
        expected = text_of(rr.render_html(p))
        for name, s in styles.PRESETS.items():
            with self.subTest(name=name):
                got = styles.loads(json.dumps(s, indent=2))
                self.assertEqual(got, s)
                doc = rr.render_html(p, options={'style': got})
                self.assertCountEqual(text_of(doc), expected)
                self.assertEqual('<aside>' in doc, s['layout'] == 'two-column')
                self.assertNotIn('Empty idea', doc)
                self.assertNotIn('@import', doc)
                self.assertNotIn('url(', fonts.without_faces(doc))
                self.assertEqual(fonts.families(doc), [f for f in fonts.FAMILIES
                                                       if f in styles.FONTS[s['body']] + styles.FONTS[s['display']]])

    def test_closed_schema(self):
        for k, v in [('version', True), ('version', 2), ('css', 'color:red'), ('image', 'https://example.com'),
                     ('accent', '#ffffff'), ('ink', '#000000;'), ('display', 'url(x)'), ('body', '<script>'),
                     ('size', 9.11), ('size', 14), ('nameSize', 1), ('layout', []), ('rules', 1),
                     ('caps', 'false'), ('markers', {}), ('hidden', styles.SECTIONS), ('hidden', ['header']),
                     ('sidebar', ['skills'] * 2), ('sidebar', [{}]), ('order', ['summary']), ('spacing', None)]:
            with self.subTest(field=k), self.assertRaises(ValueError):
                styles.loads(json.dumps(dict(styles.PLAIN, **{k: v})))
        raw = json.dumps(styles.PLAIN)
        for bad in ['{}', '[]', None, raw + ' ' * 16384, '{"size":10,' + raw[1:], '[' * 3000]:
            with self.assertRaises(ValueError):
                styles.loads(bad)

    def test_order_visibility_and_picture(self):
        s = dict(styles.PLAIN, image='circle', hidden=['experience'], order=styles.SECTIONS[::-1])
        doc = styles.render(fixture(), s, RGB)
        self.assertLess(doc.index('Education'), doc.index('Summary'))
        self.assertNotIn('>Experience<', doc)
        self.assertIn('src="data:image/png;base64,', doc)
        self.assertNotIn(RGB, json.dumps(s))
        for value in ['https://example.com', RGB + '!', '!' * len(RGB), RGB[:-1] + '=']:
            with self.assertRaises(ValueError):
                styles.picture(value)

    def test_an_omitted_employer_cannot_become_the_headline(self):
        p = fixture()
        p['roles'][-1]['company'] = 'Sample Labs'
        p['roles'] = [p['roles'][0], p['roles'][-1]]
        p['headlines'] = [{'id': 'headline-1', 'text': 'Sample Labs'}]
        for s in styles.PRESETS.values():
            self.assertNotIn('Sample Labs', text_of(styles.render(p, s)))

    def test_deny_and_guard(self):
        p = fixture()
        p['deny'] = [p['roles'][0]['bullets'][0]['text']]
        self.assertNotIn(p['deny'][0], text_of(styles.render(p, styles.PLAIN)))
        p['deny'] = [p['contact']['email']]
        with self.assertRaises(rr.RenderError):
            styles.render(p, styles.PLAIN)
        p['deny'] = []
        with patch.object(tailor, 'check_line', return_value='rejected'), self.assertRaises(rr.RenderError):
            styles.render(p, styles.PLAIN)
        draft = tailor.whole_draft(p)
        draft.roles[0]['bullets'][0]['text'] = 'Built 987654 services.'
        with self.assertRaises(ValueError):
            app._checked_resume(p, {}, draft)


class Requests(unittest.TestCase):
    def request(self, path, payload, token=True, profile=None):
        h = object.__new__(app.Handler)
        h.command, h.path = 'POST', path
        h.server = SimpleNamespace(server_address=('', 8787))
        data = json.dumps(payload).encode()
        h.rfile = io.BytesIO(data)
        h.headers = {'Host': '127.0.0.1:8787', 'Content-Type': 'application/json', 'Content-Length': str(len(data))}
        if token:
            h.headers[app.TOKEN_HEADER] = app.TOKEN
        h._send = Mock()
        h._need_profile_posting = Mock(return_value=(profile or fixture(), {}))
        h.do_POST()
        return h._send.call_args.args

    def test_token_and_validation(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.enterContext(patch.object(app.paths, 'data_dir', return_value=Path(folder.name)))
        path = '/api/resume-preview'
        payload = {'posting': 'demo', 'style': json.dumps(styles.PLAIN)}
        self.assertEqual(self.request(path, payload, False)[0], 401)
        status, preview = self.request(path, payload)
        self.assertEqual(status, 200)
        self.assertEqual(preview['style'], styles.PLAIN)
        self.assertIn('Robin Example', str(preview['nodes']))
        self.assertEqual(self.request(path, dict(payload, style='{}'))[0], 422)
        self.assertEqual(self.request(path, dict(payload, rgb='bad'))[0], 422)

    def test_every_preset_uses_shared_oldest_first_cuts(self):
        profile = fixture('robin-long')
        # Equal strength, distinct wording so repeats do not take precedence over age.
        owners = {}
        for i, role in enumerate(profile['roles']):
            for j, bullet in enumerate(role['bullets']):
                bullet['text'] = 'Tested module%s%s.' % (chr(97 + i), chr(97 + j))
                owners[bullet['text']] = i
        base = tailor.whole_draft(profile)
        limit = len(owners) - 3  # exhaust the oldest role's surplus, then cut the next oldest

        def measure(doc):
            return 3 if doc.count('<li data-item="role-') > limit else 2

        def export(doc, path):
            path.write_bytes(b'/Type /Page\n' * measure(doc))

        for name in styles.PRESETS:
            with self.subTest(preset=name), tempfile.TemporaryDirectory() as tmp, \
                    patch.object(app.paths, 'data_dir', return_value=Path(tmp)), \
                    patch.object(app, '_ats', return_value={}), patch.object(rr, 'export_pdf', export), \
                    patch.object(rr, 'measure_pages', measure), \
                    patch.object(tailor, 'trim_to_pages', wraps=tailor.trim_to_pages) as trim:
                resume_design.design({'preset': name})
                tailor.save_draft(base, 'demo')
                status, got = self.request('/api/drafts/demo/export', {'preset': name}, profile=profile)
                self.assertEqual(status, 200, got)
                trim.assert_called()
                self.assertEqual((got['template'], got['pages_before'], got['pages']), (('classic' if name == 'Classic' else name), 3, 2))
                saved = tailor.load_draft('demo')
                self.assertGreaterEqual(len(saved.roles[0]['bullets']), tailor.ROLE_FLOOR)
                oldest = len(base.roles) - 1
                self.assertEqual([owners[c['text']] for c in saved.trimmed if c['text'] in owners],
                                 [oldest, oldest, oldest - 1])

    def test_two_column_fit_and_final_cap(self):
        style = dict(styles.PRESETS['Margin'], image='square')
        payload = {'style': json.dumps(style), 'rgb': RGB}
        seen = []

        def measure(doc):
            seen.append(doc)
            return 3 if doc.count('<li ') > 6 else 2

        def export(doc, path):
            path.write_bytes(b'/Type /Page\n' * measure(doc))

        with tempfile.TemporaryDirectory() as tmp, patch.object(app.paths, 'data_dir', return_value=Path(tmp)), \
                patch.object(rr, 'export_pdf', side_effect=export), patch.object(rr, 'measure_pages', side_effect=measure), \
                patch.object(app, '_ats', return_value={}):
            resume_design.design(payload)
            route = '/api/postings/demo/export-untailored'
            status, got = self.request(route, payload)
            self.assertEqual((status, got['pages_before'], got['pages']), (200, 3, 2))
            self.assertIn('ATS', got['layout_warning'])
            self.assertEqual(seen[-1].count('<li '), 6)
            self.assertTrue(all('<aside>' in d and 'data:image/png' in d for d in seen))
            with patch.object(rr, 'page_count', return_value=3):
                self.assertEqual(self.request(route, payload)[0], 422)
            self.assertEqual(rr.page_count(Path(tmp, 'out', got['file'])), 2)

            for name in ('Two-rail', 'Ledger'):
                with self.subTest(preset=name):
                    resume_design.design({'preset': name})
                    seen.clear()
                    tailor.save_draft(tailor.whole_draft(fixture()), 'demo')
                    status, got = self.request('/api/drafts/demo/export', {'preset': name})
                    self.assertEqual(status, 200, got)
                    self.assertEqual((got['template'], got['pages_before'], got['pages']), (name, 3, 2))
                    self.assertIn('<aside>', seen[0])  # Ledger's skills sidebar can be cut entirely
                    saved = tailor.load_draft('demo')
                    self.assertTrue(got['trimmed'])
                    self.assertEqual([dict(text=c['text'], reason=c['reason']) for c in saved.trimmed], got['trimmed'])
                    self.assertFalse({b['text'] for r in saved.roles for b in r['bullets']} &
                                     {cut['text'] for cut in got['trimmed']})


@unittest.skipUnless(rr.find_browser(), 'needs a local print browser')
class Print(unittest.TestCase):
    def test_presets_and_embedded_picture(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name, s in styles.PRESETS.items():
                pdf = Path(tmp, name + '.pdf')
                rr.export_pdf(styles.render(fixture(), s), pdf)
                self.assertGreater(rr.page_count(pdf), 0)
            rr.export_pdf(styles.render(fixture(), dict(styles.PLAIN, image='circle'), RGB), pdf)
            self.assertRegex(pdf.read_bytes(), rb'/Subtype\s*/Image')

    def test_index_page_cap(self):
        for name in ('robin-full', 'robin-long'):
            with self.subTest(profile=name), tempfile.TemporaryDirectory() as tmp, \
                    patch.object(app.paths, 'data_dir', return_value=Path(tmp)), patch.object(app, '_ats', return_value={}):
                resume_design.design({'preset': 'Index'})
                status, got = Requests().request('/api/postings/demo/export-untailored',
                                                 {'preset': 'Index'}, profile=fixture(name))
                self.assertEqual(status, 200, got)
                self.assertLessEqual(rr.page_count(Path(tmp, 'out', got['file'])), got['max_pages'])

    def test_two_column_page_fill(self):
        p = fixture('senior-profile')
        style = styles.PRESETS['Margin']
        measure = tailor.measured(p, 'classic', {'style': style})
        d = tailor.build_draft(p, {}, json.loads((ROOT / 'tests/fixtures/senior-reply.json').read_text()))
        d = tailor.fill(d, p, 2, pages=measure)
        d, _, count = tailor.fit_export(d, p, 2, measure)
        self.assertEqual(count, 2)
        self.assertEqual(measure(d), 2)
        self.assertTrue(all(r['bullets'] for r in d.roles))


if __name__ == '__main__':
    unittest.main()
