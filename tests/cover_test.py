"""Cover note: HTML, one-page fit, file name, and the export route, offline."""
try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import json, os, re, sys, tempfile, unittest, urllib.parse
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))
from core import ats_check, postings, render_cover, render_resume, tailor
from sources.base import Posting
from server_tailor_test import PROFILE, call, serve

PROF = json.loads(PROFILE)
POSTING = {'company': 'Acme Widgets', 'title': 'Backend Engineer'}
COVER = [{'text': 'I build reliable services in Python.', 'cites': ['skill-python', 'role-1']},
         {'text': 'I cut nightly build time from 40 minutes to 12 by caching dependencies.', 'cites': ['role-1-b1']}]


def draft(cover=COVER):
    return tailor.Draft(posting_id='p1', cover=[dict(c) for c in cover])


class CoverHtmlTest(unittest.TestCase):
    def test_both_templates_cite_every_paragraph(self):
        for tpl in ('two-rail', 'ledger'):
            html = render_cover.render_cover_html(draft(), PROF, POSTING, tpl, {'date': '2026-12-10'})
            self.assertIn('Robin Example', html)
            self.assertIn('Acme Widgets', html)
            self.assertIn('10 December 2026', html)
            for c in COVER:
                self.assertIn('data-item="%s">%s</p>' % (' '.join(c['cites']), c['text']), html)
            body = re.search(r'<body>(.*)</body>', html, re.S).group(1)
            for m in re.finditer(r'<p\b([^>]*)>', body):
                self.assertRegex(m.group(1), r'data-(item|source)=|class="(lab|org|label)"', 'uncited paragraph: ' + m.group(0))
            self.assertNotIn('<script', html)

    def test_same_tokens_as_the_resume(self):
        for tpl in ('two-rail', 'ledger'):
            tokens = render_resume.resolve_tokens(PROF, tpl, {'accent': '#5a1d1d', 'page': 'Letter'})
            html = render_cover.render_cover_html(draft(), PROF, POSTING, tpl, {'accent': '#5a1d1d', 'page': 'Letter'})
            self.assertIn('--accent:#5a1d1d', html)
            self.assertIn('size:Letter', html)
            self.assertIn(tokens['font_display'], html)
        self.assertIn('size:Letter', render_cover.render_cover_html(draft(), PROF, POSTING))            # classic, the default
        self.assertIn('size:A4', render_cover.render_cover_html(draft(), PROF, POSTING, 'two-rail'))

    def test_no_text_beyond_draft_and_profile(self):
        html = render_cover.render_cover_html(draft(), PROF, None, 'two-rail')
        self.assertNotIn('Hiring team,', html.split('<main>')[1].split('Dear')[0])
        self.assertNotIn('Acme', html)

    def test_empty_cover_and_bad_template_are_plain_errors(self):
        with self.assertRaisesRegex(render_resume.RenderError, 'no cover note'):
            render_cover.render_cover_html(draft([]), PROF, POSTING)
        with self.assertRaisesRegex(render_resume.RenderError, 'no cover note template'):
            render_cover.render_cover_html(draft(), PROF, POSTING, 'nope')

    def test_overflow_is_reported_never_cut(self):
        long = [{'text': 'I build reliable services in Python and care about the quiet work around them. ' * 3, 'cites': ['role-1']}] * 8
        for tpl in ('two-rail', 'ledger'):
            msg = render_cover.fit_problem(draft(long), tpl)
            self.assertIn('too long for one page', msg)
            self.assertIn('Nothing was cut', msg)
            self.assertEqual(render_cover.fit_problem(draft(), tpl), '')
            html = render_cover.render_cover_html(draft(long), PROF, POSTING, tpl)
            self.assertEqual(html.count('<p data-item="role-1">'), 8)  # every sentence still there

    def test_file_name_comes_from_the_profile(self):
        self.assertEqual(ats_check.cover_name(PROF), 'Robin Example Cover Note.pdf')
        self.assertEqual(ats_check.cover_name({'contact': {'name': ' '}}), 'Cover Note.pdf')
        self.assertNotRegex(ats_check.cover_name({'contact': {'name': '../x\\Rob'}}), r'[\\/]')


@unittest.skipUnless(render_resume.find_browser(), 'no Chrome or Edge found, so a PDF cannot be made')
class CoverExportTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, {'JOBKIT_DATA': tmp.name})
        env.start()
        self.addCleanup(env.stop)
        self.data = Path(tmp.name)
        (self.data / 'profile.json').write_text(PROFILE, 'utf-8')
        self.pid = postings.add(Posting('fixture', 'p1', 'Acme Widgets', 'Backend Engineer', '', 'Springfield',
                                        'Requirements\n- Python services', '2026-12-01'), 'paste')[0].id
        self.srv = serve()
        self.addCleanup(self.srv.shutdown)

    def path(self):
        return '/api/drafts/%s/export-cover' % urllib.parse.quote(self.pid, safe='')

    def save(self, cover):
        tailor.save_draft(draft(cover), self.pid)

    def test_export_writes_named_pdf_and_ats(self):
        self.save(COVER)
        for body in ({}, {'template': 'ledger'}):
            st, res, _ = call(self.srv, self.path(), 'POST', body)
            self.assertEqual(st, 200, res)
            self.assertEqual(res['file'], self.pid + '/Robin Example Cover Note.pdf')
            self.assertEqual(res['name'], 'Robin Example Cover Note.pdf')
            pdf = self.data / 'out' / res['file']
            self.assertEqual(pdf.read_bytes()[:4], b'%PDF')
            st, raw, _ = call(self.srv, res['url'])
            self.assertEqual(st, 200)
            self.assertIn('ats', res)
            if res['ats'].get('ran'):
                self.assertTrue(res['ats']['ok'], res['ats'])

    def test_too_long_is_422_with_no_file(self):
        # every claim is backed (Python by its skill, as in COVER), so the citation check passes and the length check runs
        self.save([{'text': 'I build reliable services in Python and care about the quiet work. ' * 4,
                    'cites': ['skill-python', 'role-1']}] * 9)
        st, res, _ = call(self.srv, self.path(), 'POST', {})
        self.assertEqual(st, 422)
        self.assertIn('too long for one page', res['error'])
        self.assertFalse((self.data / 'out' / self.pid / 'Robin Example Cover Note.pdf').exists())

    def test_no_draft_and_traversal(self):
        self.assertEqual(call(self.srv, self.path(), 'POST', {})[0], 404)
        self.assertEqual(call(self.srv, '/api/drafts/nope/export-cover', 'POST', {})[0], 404)
        for bad in ('..%2f..%2fprofile.json', '%2e%2e%2fprofile.json', 'a%5c..%5cprofile.json'):
            self.assertEqual(call(self.srv, '/api/out/' + bad)[0], 404)


if __name__ == '__main__':
    unittest.main()
