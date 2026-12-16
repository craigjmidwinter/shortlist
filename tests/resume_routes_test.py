"""The draft and export routes after the resume changes: the layout on offer, what is not on the page, the
headline chosen by id, the page count, and the reading-order check that fails loudly when it cannot run.
Offline: the provider is a python one-liner with a canned reply, as in server_tailor_test."""
try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import io, json, sys, unittest, zipfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import server_tailor_test as base
from core import ats_check, extract, render_resume
from server import app

call = base.call


class Routes(unittest.TestCase):
    setUp = base.ServerTailorTest.setUp
    set_provider = base.ServerTailorTest.set_provider
    tailor = base.ServerTailorTest.tailor

    def edit_profile(self, fn):
        p = json.loads((self.data / 'profile.json').read_text('utf-8'))
        fn(p)
        (self.data / 'profile.json').write_text(json.dumps(p), 'utf-8')
        return p

    def test_the_draft_reply_says_what_is_not_on_the_page_without_layout_choices(self):
        def change(p):
            p['headlines'] = [{'id': 'headline-1', 'text': 'Backend engineer for small reliable services'}, {'id': 'headline-2', 'text': 'Engineer who writes the guide'}]
            p['roles'].append({'id': 'role-9', 'company': 'Placeholder Inc', 'title': 'Intern', 'start': '2012-01', 'end': '2012-06', 'location': '', 'bullets': []})
            p['deny'] = ['reporting tool']
        self.edit_profile(change)
        self.set_provider()
        st, d, _ = self.tailor()
        self.assertEqual(st, 200)
        self.assertNotIn('layouts', d)
        self.assertEqual(d['max_pages'], 2)
        self.assertEqual([x['id'] for x in d['report']['left_out']], ['role-9'])
        self.assertEqual([x['id'] for x in d['report']['stripped']], ['role-2-b1'])
        self.assertNotIn('role-2-b1', {x['id'] for x in d['report']['omitted']})   # listed once, under stripped
        self.assertTrue(all(x['reason'] for x in d['report']['omitted']))
        self.assertEqual([x['id'] for x in d['report']['reworded']], ['role-1-b1', 'role-1-b3'])
        self.assertIn(d['headline']['id'], ('headline-1', 'headline-2'))
        self.assertEqual([r['role_id'] for r in d['roles']], ['role-1', 'role-2'])   # the empty role is not in the draft
        self.assertTrue(all(r['bullets'] for r in d['roles']))
        # the headline can be changed to another of the person's own, by id; free text is not taken
        st, _b, _ = call(self.srv, '/api/drafts/%s' % self.pid, 'PUT', {'headline': {'id': 'headline-2', 'text': 'Chief Everything Officer'}})
        self.assertEqual(st, 200)
        d = call(self.srv, '/api/drafts/%s' % self.pid)[1]
        self.assertEqual(d['headline'], {'id': 'headline-2', 'text': 'Engineer who writes the guide', 'cites': ['headline-2']})
        call(self.srv, '/api/drafts/%s' % self.pid, 'PUT', {'headline': {'id': 'nope', 'text': 'Chief Everything Officer'}, 'max_pages': 9})
        d = call(self.srv, '/api/drafts/%s' % self.pid)[1]
        self.assertEqual((d['headline']['id'], d['max_pages']), ('headline-2', 2))

    def test_a_third_page_only_when_asked(self):
        self.set_provider()
        with patch.object(app.tailor_mod, 'measured', return_value=lambda d: 1):
            self.assertEqual(call(self.srv, '/api/postings/%s/tailor' % self.pid, 'POST', {'max_pages': 3})[1]['max_pages'], 3)
            self.assertEqual(call(self.srv, '/api/postings/%s/tailor' % self.pid, 'POST', {'max_pages': 7})[1]['max_pages'], 2)

    def test_tailoring_measures_the_rendered_pages(self):
        self.set_provider()
        seen = []

        def measured(prof, options=None):
            def pages(d):
                seen.append(sum(len(r['bullets']) for r in d.roles))
                return 1
            return pages
        with patch.object(app.tailor_mod, 'measured', side_effect=measured):
            st, d, _ = self.tailor()
        self.assertEqual((st, d['trimmed']), (200, []))
        self.assertTrue(seen)

    @unittest.skipUnless(render_resume.find_browser(), 'no Chrome or Edge on this machine')
    def test_export_uses_the_chosen_layout_counts_pages_and_never_passes_unchecked(self):
        self.set_provider()
        self.tailor()
        with patch.object(ats_check, 'extractor', return_value=''):
            st, b, _ = call(self.srv, '/api/drafts/%s/export' % self.pid, 'POST', {})
            self.assertEqual((st, b['template'], b['pages'], b['max_pages']), (200, 'classic', 1, 2))
            self.assertNotIn('layout_warning', b)
            self.assertEqual((b['ats']['ran'], b['ats']['ok']), (False, False))
            self.assertIn('pdftotext', b['ats']['note'])
            st, b, _ = call(self.srv, '/api/drafts/%s/export' % self.pid, 'POST', {'template': 'two-rail'})
            self.assertEqual((st, b['template']), (200, 'classic'))
            self.assertNotIn('layout_warning', b)
            st, b, _ = call(self.srv, '/api/drafts/%s/export' % self.pid, 'POST', {'template': '../../etc'})
            self.assertEqual(b['template'], 'classic')
            st, b, _ = call(self.srv, '/api/postings/%s/export-untailored' % self.pid, 'POST', {})
            self.assertEqual((st, b['template'], b['left_out']), (200, 'classic', []))

    def test_a_reading_order_problem_is_an_export_warning(self):
        with patch.object(ats_check, 'extractor', return_value='pypdf'), patch.object(ats_check, 'check'), \
                patch.object(ats_check, 'order_check', return_value={'ok': False, 'problems': ['out of order in the PDF text: "Engineer"'], 'tool': 'pypdf'}):
            pdf = self.data / 'x.pdf'
            pdf.write_bytes(b'%PDF-1.4')
            got = app._ats(json.loads(base.PROFILE), pdf, '', order_of=json.loads(base.PROFILE))
        self.assertEqual((got['ran'], got['ok'], got['warnings']), (True, False, ['reading order: out of order in the PDF text: "Engineer"']))


def docx(paragraphs):
    """A minimal Word file: [(text, bold)]."""
    body = ''.join('<w:p><w:r>%s<w:t>%s</w:t></w:r></w:p>' % ('<w:rPr><w:b/></w:rPr>' if bold else '', text) for text, bold in paragraphs)
    ns = extract._W[1:-1]   # the Word namespace, as the reader knows it
    doc = '<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="%s"><w:body>%s</w:body></w:document>' % (ns, body)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as z:
        z.writestr('word/document.xml', doc)
    return buf.getvalue()


RESUME = [('Robin Example', True), ('robin@example.com', False), ('EXPERIENCE', True), ('Example Corp | Mar 2021 - Present', True),
          ('Senior Software Engineer', True), ('- Cut nightly build time from 40 minutes to 12.', True), ('- Wrote the on-call guide.', False),
          ('- Built an internal reporting tool.', False)]


class Import(unittest.TestCase):
    def test_a_bullet_set_in_bold_in_a_word_file_is_imported_as_flagship(self):
        d, _u = extract.extract_files_report([('resume.docx', docx(RESUME))])
        self.assertEqual([(b['text'], b['flagship']) for b in d['roles'][0]['bullets']],
                         [('Cut nightly build time from 40 minutes to 12.', True), ('Wrote the on-call guide.', False), ('Built an internal reporting tool.', False)])
        self.assertEqual((d['roles'][0]['company'], d['roles'][0]['title']), ('Example Corp', 'Senior Software Engineer'))


class ImportDeny(unittest.TestCase):
    setUp = base.ServerTailorTest.setUp

    def test_a_re_read_strips_lines_on_the_deny_list_and_reports_them(self):
        p = json.loads((self.data / 'profile.json').read_text('utf-8'))
        p['deny'] = ['on-call guide']
        (self.data / 'profile.json').write_text(json.dumps(p), 'utf-8')
        import base64
        st, d, _ = call(self.srv, '/api/onboarding/extract', 'POST', {'files': [{'filename': 'resume.docx', 'base64': base64.b64encode(docx(RESUME)).decode()}]})
        self.assertEqual(st, 200)
        self.assertEqual([b['text'] for b in d['roles'][0]['bullets']], ['Cut nightly build time from 40 minutes to 12.', 'Built an internal reporting tool.'])
        self.assertEqual([u for u in d['unplaced'] if u['section'] == 'Not true of me'],
                         [{'section': 'Not true of me', 'text': 'Stripped: Wrote the on-call guide. (matches "on-call guide")'}])


if __name__ == '__main__':
    unittest.main()
