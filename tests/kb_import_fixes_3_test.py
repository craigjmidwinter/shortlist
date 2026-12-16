"""KB import fixes, round 3. Invented demo data only (tests/fixtures/kb-demo/shapes mirrors the structure of a real
KB: an `## open source` section of 10 bold lines with prose and no list lines, beside roles with many bullets, so an
untrimmed draft is about a page over max_pages 2).

(a) Bold lines inside an open-source or projects section are the bullets of ONE project, not one project each.
(b) Tailor and fill fit max_pages by trimming projects and skills before role bullets: no role drops below 3
    bullets while a project bullet or a skill above the floor is left. The export never refuses a draft the app
    built: over max_pages it trims further and returns a PDF within max_pages, never 422.
No `**` reaches the exported text. The tailor runs through the fake command adapter: no model is called.
"""
try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import json, math, os, re, sys, tempfile, unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))
from core import kb_import, postings, render_resume, tailor
from sources.base import Posting
from server_tailor_test import fake_argv, serve, call

SHAPES = ROOT / 'tests' / 'fixtures' / 'kb-demo' / 'shapes'
DESC = ('We need a platform engineer to run Kubernetes and Terraform, keep paging calm with good alert rules, and '
        'write incident reviews. Python and SQL help.')
PER_PAGE = 25   # the stand-in browser: one page per 25 list items, so the untrimmed demo draft is about a page over


def demo_profile():
    draft, _ = kb_import.import_kb([('master-resume.md', (SHAPES / 'master-resume.md').read_bytes())])
    draft.pop('ledger', None)
    draft['contact']['name'] = 'Robin Example'
    return draft


def li_pages(doc):
    return max(1, math.ceil(doc.count('<li') / PER_PAGE))


def fake_pdf(docs=None):
    """A stand-in for the browser: a PDF with one page object per PER_PAGE list items, the document as its text."""
    def run(doc, out):
        if docs is not None:
            docs.append(doc)
        Path(out).write_bytes(b'%PDF-1.4\n' + b'<< /Type /Page >>\n' * li_pages(doc) + doc.encode('utf-8'))
    return run


def pages_of(p, tpl='classic'):
    return lambda d: li_pages(tailor.render(d, p, tpl))


def thin_reply(p):
    """The shape of the reply that failed: one bullet per role, many skills, education."""
    return {'summary': {'text': 'Platform engineer who also writes the runbooks.', 'cites': [p['roles'][0]['id']]},
            'bullets': [{'text': r['bullets'][0]['text'], 'cites': [r['bullets'][0]['id']]} for r in p['roles'] if r['bullets']],
            'skills': [s['id'] for s in p['skills'][:22]], 'education': [e['id'] for e in p['education']]}


def kb_counts(p):
    return {r['id']: len(r['bullets']) for r in p['roles']}


def text_of(doc):
    return re.sub(r'<[^>]+>', ' ', doc)


class OpenSourceIsOneProject(unittest.TestCase):
    def test_the_bold_lines_import_as_one_project_with_those_lines_as_its_bullets(self):
        p = demo_profile()
        src = (SHAPES / 'master-resume.md').read_text('utf-8')
        sec = src.split('## open source\n', 1)[1].split('\n## ', 1)[0]
        bold = [kb_import.md_text(x) for x in sec.splitlines() if x.startswith('**')]
        self.assertEqual(len(bold), 10)
        self.assertFalse([x for x in sec.splitlines() if re.match(r'^\s*[-*+]\s', x)])     # no list lines
        got = [x for x in p['projects'] if x['name'] == 'Open source']
        self.assertEqual(len(got), 1)
        self.assertEqual([b['text'] for b in got[0]['bullets']], bold)
        self.assertEqual(len(p['projects']), 4)                            # Lumen, Open source, product, Cobalt
        names = {x['name'].lower() for x in p['projects']}
        self.assertFalse(names & {'ledgerkit', 'tidepool-cli', 'docs-lint'})
        self.assertFalse([b for x in p['projects'] for b in x['bullets'] if '**' in b['text'] or '__' in b['text']])

    def test_the_prose_under_the_bold_lines_is_listed_not_dropped(self):
        _, unplaced = kb_import.import_kb([('master-resume.md', (SHAPES / 'master-resume.md').read_bytes())])
        listed = {u['text'] for u in unplaced}
        self.assertIn('It caches each day of readings so a second request costs nothing.', listed)

    def test_bold_lines_in_a_projects_section_are_one_project_too(self):
        md = b'# Robin Example\nrobin@example.com\n\n## Projects\n**ledgerkit** - CSV reconciliation.\n**pgsnap** - query plans.\n'
        d, _ = kb_import.import_kb([('resume.md', md)])
        self.assertEqual([(x['name'], len(x['bullets'])) for x in d['projects']], [('Projects', 2)])


class TrimOrder(unittest.TestCase):
    def test_projects_and_skills_go_before_any_role_bullet(self):
        p = demo_profile()
        d = tailor.whole_draft(p, DESC)
        self.assertGreater(pages_of(p)(d), 2)                              # untrimmed: over max_pages
        cut = tailor.trim(d, 2, pages=pages_of(p), profile=p)
        self.assertLessEqual(pages_of(p)(cut), 2)
        kinds = [t.get('kind', 'bullet') for t in cut.trimmed]
        self.assertIn('project', kinds)
        self.assertEqual(kinds, sorted(kinds, key=['project', 'skill', 'bullet'].index))   # projects, skills, bullets
        want = kb_counts(p)
        for r in cut.roles:
            self.assertGreaterEqual(len(r['bullets']), min(3, want[r['role_id']]), r['role_id'])

    def test_no_role_drops_below_3_while_a_project_bullet_or_spare_skill_is_left(self):
        p = demo_profile()
        d = tailor.whole_draft(p, DESC)
        cut = tailor.trim(d, 2, pages=lambda x: 9, profile=p)              # never fits: every allowed cut is made
        n = {r['role_id']: len(r['bullets']) for r in d.roles}
        nproj = sum(len(x['bullets']) for x in p['projects'])
        seen_proj = seen_skill = 0
        for t in cut.trimmed:
            kind = t.get('kind', 'bullet')
            if kind == 'project':
                seen_proj += 1
            elif kind == 'skill':
                seen_skill += 1
            else:
                role = next(r for r in d.roles if any(b['text'] == t['text'] for b in r['bullets']))
                n[role['role_id']] -= 1
                if n[role['role_id']] < 3:                                 # a role below 3: projects and skills went first
                    self.assertEqual(seen_proj, nproj)
                    self.assertEqual(len(d.skills) - seen_skill, tailor.SKILL_FLOOR)
        self.assertEqual(tailor.shown_projects(cut, p), [])
        self.assertTrue(cut.notice)

    def test_the_newest_role_keeps_the_most_bullets(self):
        p = demo_profile()
        for pages in (pages_of(p), lambda x: 9):                           # a fit, and every allowed cut
            cut = tailor.trim_to_pages(tailor.whole_draft(p, DESC), 2, pages=pages, profile=p)
            n = [len(r['bullets']) for r in cut.roles]
            self.assertEqual(n[0], max(n), n)
            self.assertGreaterEqual(n[0], 3)

    def test_one_shared_trim_order_for_tailor_fill_and_export(self):
        from core import fit
        from server import app as app_src
        self.assertIs(fit.trim_to_pages, tailor.trim_to_pages)
        self.assertIs(tailor.trim, tailor.trim_to_pages)
        src = Path(app_src.__file__).read_text('utf-8')
        self.assertNotIn('tailor_mod.trim(', src)
        self.assertIn('tailor_mod.trim_to_pages(', src)
        with mock.patch.object(tailor, 'trim_to_pages', wraps=tailor.trim_to_pages) as shared:
            p = demo_profile()
            tailor.fit_export(tailor.whole_draft(p, DESC), p, 2, pages_of(p))
            self.assertTrue(shared.called)                                 # export
            posting = {'posting_id': 'demo', 'title': 'Platform Engineer', 'company': 'Example Corp', 'description': DESC}
            shared.reset_mock()
            tailor.fill(tailor.build_draft(p, posting, thin_reply(p)), p, 2, pages=lambda d: 9)
            self.assertTrue(shared.called)                                 # fill, when the floor does not fit

    def test_fill_brings_each_role_to_3_bullets_and_trim_pays_with_projects(self):
        p = demo_profile()
        posting = {'posting_id': 'demo', 'title': 'Platform Engineer', 'company': 'Example Corp', 'description': DESC}
        d = tailor.build_draft(p, posting, thin_reply(p))
        self.assertEqual([len(r['bullets']) for r in d.roles], [1, 1, 1])
        d = tailor.fill(d, p, 2, pages=pages_of(p), template='classic')
        d = tailor.trim(d, 2, pages=pages_of(p), profile=p, template='classic')
        self.assertLessEqual(pages_of(p)(d), 2)
        want = kb_counts(p)
        for r in d.roles:
            self.assertGreaterEqual(len(r['bullets']), min(3, want[r['role_id']]))
        self.assertFalse([t for t in d.trimmed if t.get('kind', 'bullet') == 'bullet'])


class TempData(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        env = mock.patch.dict(os.environ, {'JOBKIT_DATA': tmp.name, 'JOBKIT_EXTRA_PROGRAMS': sys.executable})
        env.start()
        self.addCleanup(env.stop)
        self.p = demo_profile()
        (self.data / 'profile.json').write_text(json.dumps(self.p), 'utf-8')
        self.pid = postings.add(Posting('fixture', 'kb3-%d' % id(self), 'Example Corp', 'Platform Engineer', '',
                                        'Springfield', DESC, '2026-12-01'), 'paste')[0].id
        self.srv = serve()
        self.addCleanup(self.srv.shutdown)

    def tailor_and_export(self):
        self.assertEqual(call(self.srv, '/api/provider', 'PUT', {'argv': fake_argv(thin_reply(self.p))})[0], 200)
        st, res, _ = call(self.srv, '/api/postings/%s/tailor' % self.pid, 'POST', {'max_pages': 2})
        self.assertEqual(st, 200, res)
        st, res, _ = call(self.srv, '/api/drafts/%s/export' % self.pid, 'POST', {})
        return st, res


class ExportNeverRefuses(TempData):
    def test_the_demo_kb_tailors_and_exports_a_pdf_within_2_pages(self):
        docs = []
        with mock.patch.object(render_resume, 'export_pdf', side_effect=fake_pdf(docs)):
            st, res = self.tailor_and_export()
        self.assertEqual(st, 200, res)
        self.assertLessEqual(res['pages'], 2)
        self.assertLessEqual(render_resume.page_count(self.data / 'out' / res['file']), 2)
        d = tailor.load_draft(self.pid)
        want = kb_counts(self.p)
        for r in d.roles:
            self.assertGreaterEqual(len(r['bullets']), min(3, want[r['role_id']]))
        text = text_of(docs[-1])
        self.assertEqual(text.count('**'), 0)
        self.assertIn('ledgerkit', text + json.dumps(d.trimmed))           # on the page, or named as cut

    def test_an_app_built_draft_over_max_pages_is_trimmed_further_at_export_never_422(self):
        # every bullet flagship: the usual order cannot cut a role bullet, so the export trims further
        for r in self.p['roles']:
            for b in r['bullets']:
                b['flagship'] = True
        (self.data / 'profile.json').write_text(json.dumps(self.p), 'utf-8')
        d = tailor.whole_draft(self.p, DESC)
        d.posting_id = self.pid
        self.assertGreater(pages_of(self.p)(d), 2)
        tailor.save_draft(d, self.pid)
        docs = []
        with mock.patch.object(render_resume, 'export_pdf', side_effect=fake_pdf(docs)):
            st, res, _ = call(self.srv, '/api/drafts/%s/export' % self.pid, 'POST', {})
        self.assertEqual(st, 200, res)
        self.assertLessEqual(res['pages'], 2)
        self.assertGreater(res['pages_before'], 2)
        self.assertLessEqual(render_resume.page_count(self.data / 'out' / res['file']), 2)
        self.assertEqual(text_of(docs[-1]).count('**'), 0)
        self.assertTrue(res['trimmed'])

    def test_a_file_longer_than_its_measure_is_cut_once_more_never_422(self):
        d = tailor.whole_draft(self.p, DESC)
        d.posting_id = self.pid
        tailor.save_draft(d, self.pid)
        calls = []

        def lying(doc, out):   # the measure says 2 pages; the exported file of that draft says 3
            calls.append(out)
            n = li_pages(doc)
            if 'measure.pdf' not in str(out) and n == 2 and len([c for c in calls if 'measure.pdf' not in str(c)]) == 2:
                n = 3
            Path(out).write_bytes(b'%PDF-1.4\n' + b'<< /Type /Page >>\n' * n + doc.encode('utf-8'))
        with mock.patch.object(render_resume, 'export_pdf', side_effect=lying):
            st, res, _ = call(self.srv, '/api/drafts/%s/export' % self.pid, 'POST', {})
        self.assertEqual(st, 200, res)
        self.assertLessEqual(render_resume.page_count(self.data / 'out' / res['file']), 2)


@unittest.skipUnless(render_resume.find_browser(), 'no Chrome or Edge on this machine')
class RealBrowser(TempData):
    def test_the_demo_kb_exports_a_real_pdf_within_2_pages_with_3_bullets_a_role(self):
        p = self.p
        untrimmed = tailor.measured(p)(tailor.whole_draft(p, DESC))
        self.assertGreater(untrimmed, 2)
        st, res = self.tailor_and_export()
        self.assertEqual(st, 200, res)
        self.assertLessEqual(res['pages'], 2)
        self.assertLessEqual(render_resume.page_count(self.data / 'out' / res['file']), 2)
        d = tailor.load_draft(self.pid)
        want = kb_counts(p)
        for r in d.roles:
            self.assertGreaterEqual(len(r['bullets']), min(3, want[r['role_id']]))
        self.assertEqual(text_of(tailor.render(d, p)).count('**'), 0)


if __name__ == '__main__':
    unittest.main()
