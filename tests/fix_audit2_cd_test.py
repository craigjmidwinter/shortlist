"""FIX-AUDIT2 bundles C and D. Invented fixture data only (Robin Example, Example Corp, Sample Labs).

C #8  a fill measured by the estimate, because the browser failed or is missing, says so: fill_stats and the pick
C #16 business-development titles are outside the engineering role family
C #17 reposts are merged at ingest by core/dedupe
D #9  an export that fails because the browser cannot sandbox names JOBKIT_BROWSER_NO_SANDBOX=1
D #19 a style nonce per response; connect-src is 'self' except the app page (template Preview URL, see SECURITY.md)
D #20 the source task index: ashby shipped, linkedin not built by ruling
and:  the general (profile) export folder can never be a posting's folder, even for a posting id of 'profile'
"""
try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import json, os, re, subprocess, sys, tempfile, unittest
from dataclasses import asdict
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))
from core import paths, postings, render_resume, rolefamily, tailor, track
from server import app
from sources.base import Posting
from server_tailor_test import PROFILE, serve, call


def demo():
    robin = json.loads((ROOT / 'tests' / 'fixtures' / 'robin-full.json').read_text('utf-8'))
    b = robin['roles'][0]['bullets'][0]
    posting = {'posting_id': 'fixture:demo', 'company': 'Example Corp', 'title': 'Engineer',
               'description': 'Requirements\n- Python\n- reporting'}
    return robin, tailor.build_draft(robin, posting, {'bullets': [{'text': b['text'], 'cites': [b['id']]}]})


class DataDir(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        env = mock.patch.dict(os.environ, {'JOBKIT_DATA': tmp.name})
        env.start()
        self.addCleanup(env.stop)


class EstimateIsNamed(unittest.TestCase):
    """#8"""

    def test_fill_to_target_names_a_failed_browser(self):
        robin, d = demo()
        f = tailor.fill_to_target(d, robin, 2, mock.Mock(side_effect=tailor.MeasureError('the browser could not print')))
        self.assertEqual((f.fill_stats['measure'], f.fill_stats['measure_note']), ('estimate', 'browser_failed'))
        self.assertEqual(tailor.Draft.from_dict(f.to_dict()).fill_stats['measure_note'], 'browser_failed')   # kept with the draft

    def test_fill_to_target_names_a_missing_browser(self):
        robin, d = demo()

        def estimated(_draft):
            c = render_resume.PageCount(1)
            c.estimated, c.fill = True, .5
            return c
        f = tailor.fill_to_target(d, robin, 2, estimated)
        self.assertEqual((f.fill_stats['measure'], f.fill_stats['measure_note']), ('estimate', 'no_browser'))

    def test_a_pdf_measure_has_no_note(self):
        robin, d = demo()

        def printed(_draft):
            c = render_resume.PageCount(1)
            c.fill = .5
            return c
        f = tailor.fill_to_target(d, robin, 2, printed)
        self.assertEqual((f.fill_stats['measure'], f.fill_stats['measure_note']), ('pdf', None))

    def test_fill_names_a_failed_browser_but_not_a_chosen_estimate(self):
        robin, d = demo()
        g = tailor.fill(d, robin, 1, pages=mock.Mock(side_effect=tailor.MeasureError('no print')))
        self.assertEqual((g.fill_stats['measure'], g.fill_stats['measure_note']), ('estimate', 'browser_failed'))
        h = tailor.fill(d, robin, 1)
        self.assertEqual((h.fill_stats['measure'], h.fill_stats['measure_note']), ('estimate', None))

    def test_the_server_measure_raises_when_a_browser_is_there_and_fails(self):
        # so fill_to_target records browser_failed rather than quietly using the estimate as if no browser were found
        robin, d = demo()
        h = app.Handler.__new__(app.Handler)
        with mock.patch.object(render_resume, 'find_browser', return_value='browser-x'), \
                mock.patch.object(render_resume, 'measure_pages', side_effect=render_resume.RenderError('crashed')), \
                mock.patch.object(app.resume_design, 'design', return_value={'style': None}), \
                mock.patch.object(tailor, 'render', return_value='<html></html>'):
            count = h._design_measure(robin)
            with self.assertRaises(tailor.MeasureError):
                count(d)

    def test_the_pick_shows_the_notice(self):
        js = (ROOT / 'web' / 'pick.js').read_text('utf-8')
        self.assertIn('Measured by estimate; the page may be under-filled.', js)
        self.assertIn("fs.measure === 'estimate' && fs.measure_note", js)


class BusinessDevelopmentIsOffFamily(unittest.TestCase):
    """#16"""
    DUTIES = 'APIs in Python, Kubernetes, AWS, microservices, code review, software deployments and SaaS.'

    def test_business_development_titles(self):
        for title in ('Business Developer', 'Senior Business Developer - SaaS', 'New Business Developer (Software)',
                      'Business Development Manager', 'Business Development Engineer', 'BDR', 'BD Manager, Platform',
                      'Sales Development Representative', 'Account Development Representative', 'Biz Dev Lead',
                      'Partnerships Manager', 'Strategic Partnerships Lead, Cloud', 'Director, Business Development'):
            with self.subTest(title=title):
                self.assertEqual(rolefamily.family({'title': title, 'description': self.DUTIES}),
                                 ('other', 'business development'))

    def test_engineering_titles_are_unchanged(self):
        for title, group in (('Senior Software Engineer', 'software'), ('Backend Developer', 'software'),
                             ('Full Stack Developer', 'software'), ('Platform Engineer, Partner Integrations', 'software'),
                             ('Software Engineer, Channel Integrations', 'software'),
                             ('Engineering Manager, Partnerships Platform', 'leadership')):
            with self.subTest(title=title):
                self.assertEqual(rolefamily.family({'title': title, 'description': self.DUTIES})[0], group)


class RepostsMerge(DataDir):
    """#17"""
    BODY = 'Example Corp builds billing software.\nRequirements\n- Python services\n- PostgreSQL\nPosted %s.'

    def post(self, ext, title, url, when, company='Example Corp Inc.'):
        return postings.add(Posting('greenhouse', ext, company, title, url, 'Springfield',
                                    self.BODY % when, when), 'source:greenhouse')

    def test_two_reposts_become_one_posting(self):
        first, new1 = self.post('4000001', 'Backend Engineer', 'https://boards.example.com/examplecorp/jobs/4000001', '2026-11-01')
        again, new2 = self.post('4000002', 'Backend Engineer (Remote)', 'https://boards.example.com/examplecorp/jobs/4000002',
                                '2026-12-01', company='Example Corp')
        self.assertTrue(new1)
        self.assertFalse(new2)
        self.assertEqual(again.id, first.id)
        stored = postings.load_all()
        self.assertEqual(len(stored), 1)
        self.assertEqual(stored[0].also_seen, 'https://boards.example.com/examplecorp/jobs/4000002')
        self.assertIn('2026-11-01', stored[0].description)   # the first posting (and its picks and drafts) is kept
        # the same repost seen again changes nothing
        self.post('4000002', 'Backend Engineer', 'https://boards.example.com/examplecorp/jobs/4000002', '2026-12-02')
        self.assertEqual(postings.load_all()[0].also_seen, 'https://boards.example.com/examplecorp/jobs/4000002')

    def test_a_refresh_merges_reposts(self):
        class TwoReposts:
            def __init__(self, conf, **kw):
                pass

            def list_postings(self):
                for ext, when in (('4000001', '2026-11-01'), ('4000002', '2026-12-01')):
                    yield Posting('greenhouse', ext, 'Example Corp', 'Backend Engineer',
                                  'https://boards.example.com/examplecorp/jobs/' + ext, 'Springfield',
                                  RepostsMerge.BODY % when, when)
        with mock.patch.object(postings, '_providers', return_value={'greenhouse': TwoReposts}), \
                mock.patch.object(postings.base, 'load_config', return_value={'greenhouse': {'enabled': True, 'boards': ['examplecorp']}}), \
                mock.patch.object(postings, 'SITES', ()):
            report = postings.refresh()
        self.assertEqual(report[0]['added'], 1)
        self.assertEqual(len(postings.load_all()), 1)

    def test_different_jobs_stay_apart(self):
        self.post('1', 'Backend Engineer', '', '2026-11-01')
        self.post('2', 'Frontend Engineer', '', '2026-11-02')                         # another title
        self.post('3', 'Backend Engineer', '', '2026-11-03', company='Sample Labs')    # another company
        postings.add_from_text('Backend Engineer\nSomething else entirely.')          # no company: never merged by title
        postings.add_from_text('Backend Engineer\nA second unrelated text.')
        # pasted text is the person's own entry: kept as given, even with the same company and title
        postings.add_from_text('Pasted one', title='Backend Engineer', company='Example Corp')
        postings.add_from_text('Pasted two', title='Backend Engineer', company='Example Corp')
        self.assertEqual(len(postings.load_all()), 7)


class SandboxError(DataDir):
    """#9"""

    def fail(self, stderr):
        def run(cmd, **kw):
            raise subprocess.CalledProcessError(1, cmd, b'', stderr)
        env = {k: v for k, v in os.environ.items() if k not in ('JOBKIT_BROWSER_NO_SANDBOX', 'SHORTLIST_BROWSER_NO_SANDBOX')}
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(os, 'geteuid', lambda: 1000, create=True), \
                mock.patch.object(render_resume, 'find_browser', lambda: 'browser-x'), \
                mock.patch.object(render_resume.subprocess, 'run', run):
            with self.assertRaises(render_resume.RenderError) as e:
                render_resume.export_pdf('<html></html>', str(self.data / 'o.pdf'))
        return str(e.exception)

    def test_a_sandbox_failure_names_the_switch(self):
        text = self.fail(b'FATAL: No usable sandbox! Update your kernel or see ... for setting up the SUID sandbox.')
        self.assertTrue(text.startswith('The browser could not start its sandbox'))
        self.assertIn('SHORTLIST_BROWSER_NO_SANDBOX=1', text)
        self.assertNotIn('kernel', text)   # the browser's own output is never passed on

    def test_any_other_failure_still_names_it(self):
        self.assertIn('SHORTLIST_BROWSER_NO_SANDBOX=1', self.fail(b'something else'))

    def test_the_export_503_names_it(self):
        (self.data / 'profile.json').write_text(PROFILE, 'utf-8')
        pid = postings.add(Posting('fixture', 'x1', 'Example Corp', 'Backend Engineer', '', 'Springfield',
                                   'Requirements\n- Python services', '2026-12-01'), 'paste')[0].id
        srv = serve()
        self.addCleanup(srv.shutdown)

        def run(cmd, **kw):
            raise subprocess.CalledProcessError(1, cmd, b'', b'No usable sandbox!')
        env = {k: v for k, v in os.environ.items() if k not in ('JOBKIT_BROWSER_NO_SANDBOX', 'SHORTLIST_BROWSER_NO_SANDBOX')}
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(os, 'geteuid', lambda: 1000, create=True), \
                mock.patch.object(render_resume, 'find_browser', lambda: 'browser-x'), \
                mock.patch.object(render_resume.subprocess, 'run', run):
            st, body, _ = call(srv, '/api/postings/%s/export-untailored' % pid, 'POST')
        self.assertEqual(st, 503, body)
        self.assertIn('SHORTLIST_BROWSER_NO_SANDBOX=1', body['error'])

    def test_the_security_notes_name_it(self):   # moved from the README with the security notes
        self.assertIn('SHORTLIST_BROWSER_NO_SANDBOX=1 npm start', (ROOT / 'docs' / 'security.md').read_text('utf-8'))


class PolicyPerResponse(DataDir):
    """#19"""

    def setUp(self):
        super().setUp()
        self.srv = serve()
        self.addCleanup(self.srv.shutdown)

    @staticmethod
    def nonce(csp):
        return re.search(r"'nonce-([A-Za-z0-9_-]+)'", csp).group(1)

    def test_each_page_load_has_its_own_nonce_and_the_page_carries_it(self):
        seen = []
        for _ in range(2):
            st, page, h = call(self.srv, '/')
            self.assertEqual(st, 200)
            n = self.nonce(h['Content-Security-Policy'])
            self.assertIn(b'<meta name="jobkit-style-nonce" content="' + n.encode() + b'">', page)
            seen.append(n)
        self.assertNotEqual(seen[0], seen[1])
        self.assertGreaterEqual(len(seen[0]), 22)
        a = self.nonce(call(self.srv, '/api/health')[2]['Content-Security-Policy'])
        b = self.nonce(call(self.srv, '/api/health')[2]['Content-Security-Policy'])
        self.assertNotEqual(a, b)
        self.assertNotIn(a, seen)

    def test_connect_src(self):
        page = call(self.srv, '/')[2]['Content-Security-Policy']
        self.assertIn("connect-src 'self' https:;", page)     # only for the template Preview URL, see SECURITY.md
        for path in ('/api/health', '/app.js', '/api/nothing-here'):
            csp = call(self.srv, path)[2]['Content-Security-Policy']
            self.assertIn("connect-src 'self';", csp, path)
            self.assertNotIn('https:', csp, path)
        for csp in (page, app.csp('x' * 24)):
            self.assertNotIn('unsafe', csp)
            self.assertNotIn('*', csp)
        sec = (ROOT / 'SECURITY.md').read_text('utf-8')
        self.assertIn('connect-src', sec)
        self.assertIn('Preview URL', sec)

    def test_the_preview_uses_the_pages_nonce(self):
        self.assertFalse(hasattr(app, 'PREVIEW_NONCE'))   # no process-wide nonce any more
        from server import resume_preview
        html = resume_preview.paged('<html><head><style>p{}</style></head><body></body></html>', None,
                                    app.PREVIEW_NONCE_SLOT, render_resume.PageCount(1))['html']
        self.assertIn('<style nonce="jobkit-page-nonce">', html)
        js = (ROOT / 'web' / 'pick.js').read_text('utf-8')
        self.assertIn('meta[name="jobkit-style-nonce"]', js)
        self.assertIn('frame.srcdoc = withPageNonce(b.html)', js)


class TaskIndex(unittest.TestCase):
    """#20"""

    @staticmethod
    def front(name):
        text = (ROOT / 'tasks' / 'sources' / name).read_text('utf-8')
        m = re.match(r'---\n(.*?)\n---\n', text, re.S)
        return dict(line.split(': ', 1) for line in m.group(1).splitlines()) if m else {}

    def test_ashby_is_shipped(self):
        self.assertEqual(self.front('ashby.md')['status'], 'done')
        self.assertTrue((ROOT / 'sources' / 'ashby.py').is_file())

    def test_linkedin_is_not_built_by_ruling(self):
        fm = self.front('linkedin.md')
        self.assertEqual((fm['id'], fm['status']), ('linkedin', '"not built, by ruling"'))
        self.assertFalse((ROOT / 'sources' / 'linkedin.py').exists())


def fake_export(doc, pdf):
    Path(pdf).write_bytes(b'%PDF-1.4 ' + fake_export.marker.encode())


class GeneralExportFolder(DataDir):
    """The reserved general-export folder: a posting with the id 'profile' gets its own folder, never the general export's."""

    def test_the_general_folder_is_outside_the_posting_id_pattern(self):
        self.assertEqual(paths.GENERAL_OUT_FOLDER, '_profile')
        self.assertIsNone(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}', paths.GENERAL_OUT_FOLDER))
        self.assertIsNone(re.fullmatch(r'p-[0-9a-f]{16}', paths.GENERAL_OUT_FOLDER))   # nor the hashed form
        for pid in ('profile', '_profile', ' _profile ', 'Profile', '-profile'):
            self.assertNotEqual(paths.out_folder(pid), paths.GENERAL_OUT_FOLDER, pid)

    def test_a_posting_named_profile_gets_its_own_folder(self):
        general, grel = app._out_target(None, 'Robin Example Resume.pdf')
        own, orel = app._out_target('profile', 'Robin Example Resume.pdf')
        self.assertEqual((general.name, own.name), ('_profile', 'profile'))
        self.assertNotEqual(general, own)
        self.assertEqual((grel, orel), ('_profile/Robin Example Resume.pdf', 'profile/Robin Example Resume.pdf'))
        # the applied record of posting 'profile' takes its own file and never the general export
        self.assertEqual(track._name(orel, 'resume', 'profile'), orel)
        with self.assertRaises(track.TrackError):
            track._name(grel, 'resume', 'profile')

    def test_export_for_posting_profile_lands_in_its_own_folder(self):
        (self.data / 'profile.json').write_text(PROFILE, 'utf-8')
        sp = postings.add(Posting('fixture', 'p1', 'Example Corp', 'Backend Engineer', '', 'Springfield',
                                  'Requirements\n- Python services', '2026-12-01'), 'paste')[0]
        stored = json.loads(postings.store_path().read_text('utf-8'))
        stored[0]['id'] = 'profile'
        postings.store_path().write_text(json.dumps(stored), 'utf-8')
        # a general export was made before
        general, _ = app._out_target(None, 'Robin Example Resume.pdf')
        (general / 'Robin Example Resume.pdf').write_bytes(b'%PDF-1.4 general')
        srv = serve()
        self.addCleanup(srv.shutdown)
        fake_export.marker = 'profile'
        with mock.patch.object(render_resume, 'export_pdf', fake_export), \
                mock.patch.object(render_resume, 'page_count', lambda pdf: 1), \
                mock.patch.object(app, '_ats', lambda *a, **k: {'ran': False, 'note': 'not run in this test'}):
            st, body, _ = call(srv, '/api/postings/profile/export-untailored', 'POST')
        self.assertEqual(st, 200, body)
        self.assertEqual(body['file'], 'profile/Robin Example Resume.pdf')
        self.assertEqual(call(srv, body['url'])[1], b'%PDF-1.4 profile')
        self.assertEqual((general / 'Robin Example Resume.pdf').read_bytes(), b'%PDF-1.4 general')   # untouched
        self.assertEqual(call(srv, '/api/out/_profile/Robin%20Example%20Resume.pdf')[1], b'%PDF-1.4 general')
        self.assertIsNotNone(sp)


if __name__ == '__main__':
    unittest.main()
