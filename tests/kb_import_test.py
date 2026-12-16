"""The knowledge-base import and the fact safety around it. Invented demo data only (tests/fixtures/kb-demo).

- Denied education never reaches a resume: build_draft refuses the id the model picked, the prompt never lists it,
  and the renderer strips it (and so the PDF never has it). The deny patterns of claims.json count the same.
- A markdown KB keeps its structure: roles with company, title and dates as fields, merged employer fragments,
  skills, summaries, education, projects, claims and deny patterns; notes never reach the profile or the page.
- A role's title is never lost to the title-as-first-bullet shape, and trim never takes a role's last bullet.
- Export never hands out a file over max_pages: it trims until within, or refuses with a message.
"""
try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import json, math, os, re, stat, sys, tempfile, unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))
from core import extract, fact_guard, kb_import, postings, profile as profile_mod, render_resume, tailor
from sources.base import Posting
from server_tailor_test import fake_argv, serve, call
from fit_questions_test import PROFILE, REPLY, DESC, POSTING

KB = ROOT / 'tests' / 'fixtures' / 'kb-demo'
TRUTH = json.loads((KB / 'truth.json').read_text('utf-8'))
DENIED_EDU = 'Certificate in Data Engineering'


def kb_files():
    return [(f.name, f.read_bytes()) for f in sorted(KB.iterdir()) if f.is_file() and f.name != 'truth.json']


class TempData(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        env = mock.patch.dict(os.environ, {'JOBKIT_DATA': tmp.name, 'JOBKIT_EXTRA_PROGRAMS': sys.executable})
        env.start()
        self.addCleanup(env.stop)


def denied_profile():
    p = json.loads(json.dumps(PROFILE))
    p['deny'] = ['certificate in data engineering']
    return p


class DeniedEducation(TempData):
    """Item D: a denied education entry is refused at build, never offered in the prompt, and stripped at render."""

    def test_1_build_draft_rejects_a_denied_education_id_the_model_picked(self):
        reply = dict(REPLY, education=['edu-1', 'edu-2'])
        d = tailor.build_draft(denied_profile(), POSTING, reply)
        self.assertEqual(d.education, ['edu-1'])
        why = [r for r in d.rejected if r['section'] == 'education']
        self.assertEqual(len(why), 1)
        self.assertIn('not true of you', why[0]['reason'])

    def test_2_the_prompt_never_lists_denied_education(self):
        p = denied_profile()
        prompt = json.dumps(tailor.build_prompt(p, POSTING))
        self.assertNotIn(DENIED_EDU, prompt)
        self.assertNotIn('edu-2', prompt)
        self.assertIn('BSc Computer Science', prompt)            # the rest is still offered
        self.assertIn(DENIED_EDU, json.dumps(tailor.build_prompt(PROFILE, POSTING)))   # it was there before the deny

    def test_3_render_strips_denied_education_even_when_a_draft_holds_it(self):
        p = denied_profile()
        d = tailor.build_draft(p, POSTING, REPLY)
        d.education = ['edu-1', 'edu-2']                         # a draft saved before the deny, or edited by hand
        for tpl in render_resume.templates():
            html = tailor.render(d, p, tpl)
            self.assertNotIn(DENIED_EDU, html, tpl)
            self.assertIn('BSc Computer Science', html, tpl)
        shown = tailor.draft_to_profile(d, p)
        self.assertNotIn(DENIED_EDU, ' '.join(render_resume.source_lines(shown)))
        self.assertIn('edu-2', [x['id'] for x in render_resume.stripped(shown)])

    def test_a_deny_pattern_in_claims_json_is_enforced_the_same_way(self):
        (self.data / 'claims.json').write_text(json.dumps({'deny': [{'id': 'd1', 'pattern': r'data\s+engineering', 'reason': 'x'}]}), 'utf-8')
        d = tailor.build_draft(PROFILE, POSTING, dict(REPLY, education=['edu-1', 'edu-2']))
        self.assertEqual(d.education, ['edu-1'])
        self.assertNotIn(DENIED_EDU, json.dumps(tailor.build_prompt(PROFILE, POSTING)))
        d.education = ['edu-1', 'edu-2']
        self.assertNotIn(DENIED_EDU, tailor.render(d, PROFILE, 'classic'))

    def test_a_denied_education_line_never_reaches_the_exported_pdf(self):
        (self.data / 'profile.json').write_text(json.dumps(denied_profile()), 'utf-8')
        pid = postings.add(Posting('fixture', 'kbd1', POSTING['company'], POSTING['title'], '', 'Springfield', DESC,
                                   '2026-12-01'), 'paste')[0].id
        srv = serve()
        self.addCleanup(srv.shutdown)
        self.assertEqual(call(srv, '/api/provider', 'PUT', {'argv': fake_argv(dict(REPLY, education=['edu-1', 'edu-2']))})[0], 200)
        st, out, _ = call(srv, '/api/postings/%s/tailor' % pid, 'POST', {})
        self.assertEqual(st, 200, out)
        f = tailor.draft_path(pid)
        saved = json.loads(f.read_text('utf-8'))
        saved['education'] = ['edu-1', 'edu-2']                  # force it into the draft: the render must still strip it
        f.write_text(json.dumps(saved), 'utf-8')
        docs = []
        with mock.patch.object(render_resume, 'export_pdf', side_effect=fake_pdf(docs)):
            st, res, _ = call(srv, '/api/drafts/%s/export' % pid, 'POST', {'template': 'classic'})
        self.assertEqual(st, 200, res)
        self.assertTrue(docs)
        for doc in docs:
            self.assertNotIn(DENIED_EDU, doc)
        pdf = self.data / 'out' / res['file']
        self.assertNotIn(DENIED_EDU.encode(), pdf.read_bytes())


def fake_pdf(docs=None, per_page=40):
    """A stand-in for the browser: a PDF with one page object per `per_page` list items of the document."""
    def run(doc, out):
        if docs is not None:
            docs.append(doc)
        n = max(1, math.ceil(doc.count('<li') / per_page))
        Path(out).write_bytes(b'%PDF-1.4\n' + b'<< /Type /Page >>\n' * n + doc.encode('utf-8'))
    return run


class KbImport(TempData):
    def setUp(self):
        super().setUp()
        self.bank = []
        self.draft, self.unplaced = kb_import.import_kb(kb_files(), bank=self.bank)
        self.prof = {k: v for k, v in self.draft.items() if k != 'ledger'}

    def all_text(self, prof):
        out = []
        for r in prof['roles']:
            out += [b['text'] for b in r['bullets']]
        for p in prof.get('projects') or []:
            out += [b['text'] for b in p['bullets']]
        return out

    def test_retention_per_section(self):
        p = self.prof
        self.assertEqual(profile_mod.validate(p), [])
        kept = set(self.all_text(p))
        bullets = [b for b in TRUTH['bullets'] if b in kept]
        missing = [b for b in TRUTH['bullets'] if b not in kept]
        # the one bank bullet that names no employer is listed to place, not guessed into a role
        self.assertEqual(missing, ['Built a self-serve metrics catalogue used by 60 analysts.'])
        self.assertIn(missing[0], self.bank)
        self.assertEqual(len(bullets), len(TRUTH['bullets']) - 1)
        self.assertEqual(sorted(s['name'] for s in p['skills']), sorted(TRUTH['skills']))
        text = ' '.join([p['summary']] + [s['text'] for s in p['stories']])
        self.assertEqual([s for s in TRUTH['summary'] if s not in text], [])
        self.assertEqual(sorted((e['degree'], e['school']) for e in p['education']), sorted(tuple(x) for x in TRUTH['education']))
        self.assertEqual(len(self.draft['ledger']['claims']), TRUTH['claims'])
        self.assertEqual(len(self.draft['ledger']['deny']) + len(p.get('deny') or []), TRUTH['deny_patterns'])

    def test_roles_are_fields_merged_and_never_dated_by_a_version_range(self):
        got = [[r['company'], r['title'], r['start'], r['end']] for r in self.prof['roles']]
        self.assertEqual(got, TRUTH['roles'])
        self.assertEqual(len([r for r in self.prof['roles'] if r['company'] == 'Example Corp']), 1)   # three files, one role
        titles = {r['title'] for r in self.prof['roles']}
        self.assertFalse(titles & set(self.all_text(self.prof)))   # no title is a bullet
        flag = [b['text'] for r in self.prof['roles'] for b in r['bullets'] if b['flagship']]
        self.assertEqual(flag, [TRUTH['bullets'][0]])               # a bold bullet is a flagship

    def test_no_notes_text_reaches_the_profile_or_the_page(self):
        body = json.dumps(self.prof, ensure_ascii=False)
        pages = ''.join(render_resume.render_html(self.prof, t) for t in render_resume.templates())
        for n in TRUTH['notes']:
            self.assertNotIn(n, body, n)
            self.assertNotIn(n, re.sub(r'<[^>]+>', ' ', pages), n)
        listed = json.dumps(self.unplaced, ensure_ascii=False)
        for n in TRUTH['notes'][:9]:                               # the review screen names notes sections, never their text
            self.assertNotIn(n, listed, n)
        for t in TRUTH['denied']:
            self.assertNotIn(t, body)

    def test_the_route_reads_a_kb_and_confirm_saves_the_ledger_without_overwriting(self):
        import base64
        (self.data / 'claims.json').write_text(json.dumps({'claims': [{'id': 'c1', 'fact': 'Kept as it was', 'status': 'verified'}]}), 'utf-8')
        srv = serve()
        self.addCleanup(srv.shutdown)
        body = {'files': [{'filename': n, 'base64': base64.b64encode(d).decode()} for n, d in kb_files()]}
        st, draft, _ = call(srv, '/api/onboarding/extract', 'POST', body)
        self.assertEqual(st, 200, draft)
        self.assertEqual(len(draft['ledger']['claims']), 3)
        prof = {k: v for k, v in draft.items() if k not in ('unplaced',)}
        st, out, _ = call(srv, '/api/onboarding/confirm', 'POST', prof)
        self.assertEqual(st, 200, out)
        saved = profile_mod.load()
        self.assertNotIn('ledger', saved)
        self.assertEqual(saved['deny'], ['people manager'])
        led = json.loads((self.data / 'claims.json').read_text('utf-8'))
        self.assertEqual([c['fact'] for c in led['claims']][0], 'Kept as it was')   # c1 existed: never replaced
        self.assertEqual(len(led['claims']), 3)
        self.assertEqual(len(led['deny']), 3)
        self.assertEqual(stat.S_IMODE((self.data / 'claims.json').stat().st_mode), 0o600)
        # a re-import sent with a profile save adds nothing twice
        saved['ledger'] = draft['ledger']
        st, out, _ = call(srv, '/api/profile', 'PUT', saved)
        self.assertEqual(st, 200, out)
        self.assertEqual(len(json.loads((self.data / 'claims.json').read_text('utf-8'))['deny']), 3)
        self.assertNotIn('ledger', profile_mod.load())
        # the imported patterns now guard tailoring: a line with "$2M budget" is refused
        self.assertTrue(fact_guard.deny_match('Owned a $2M budget.', fact_guard.deny_list(saved)))

    def test_hostile_claims_json_is_capped_and_bad_patterns_listed(self):
        bad = {'claims': [{'fact': 'x' * 5000}, {'no': 'fact'}, 'str'],
               'deny': [{'pattern': '('}, {'pattern': 'a' * 400}, {'pattern': 'ok', 'near': '['}, {'pattern': 'fine', 'evil': 1}]}
        led, phrases, n = kb_import.clean_ledger(bad)
        self.assertEqual(len(led['claims'][0]['fact']), kb_import.MAX_FACT)
        # every pattern is kept (one the matcher refuses is literal text, listed with its reason); unknown fields go
        self.assertEqual([d['pattern'] for d in led['deny']], ['(', 'a' * 400, 'ok', 'fine'])
        self.assertNotIn('evil', led['deny'][3])
        self.assertEqual([r['reason'] for r in kb_import.refused_patterns(led['deny'])],
                         ['it is not a valid regular expression', 'it is longer than 300 characters', 'near: it is not a valid regular expression'])
        self.assertEqual(n, 2)
        with self.assertRaises(extract.ExtractError):
            kb_import.import_kb([('claims.json', b'{not json')])

    @unittest.skipUnless(render_resume.find_browser(), 'no browser to count pages')
    def test_the_demo_kb_exports_within_two_pages(self):
        d = tailor.whole_draft(self.prof, DESC)
        cut, before, after = tailor.fit_export(d, self.prof, 2, tailor.measured(self.prof, 'classic'))
        self.assertLessEqual(after, 2)


class TitleKept(unittest.TestCase):
    """Item 4: a role's title is a field, never a bullet; fill and trim never drop it."""

    def profile(self, roles):
        p = profile_mod.empty_profile()
        p['contact'].update(name='Robin Example', email='robin@example.com')
        p['roles'] = roles
        return p

    def test_a_title_stored_as_the_first_bullet_comes_back_as_the_title(self):
        role = {'id': 'role-1', 'company': 'Example Corp', 'title': '', 'start': '2020', 'end': '', 'location': '',
                'bullets': [{'id': 'role-1-b1', 'text': 'Staff Engineer', 'flagship': False},
                            {'id': 'role-1-b2', 'text': 'Supported the on-call rotation.', 'flagship': False}]}
        p = self.profile([role])
        fixed = profile_mod.restore_titles(p)
        self.assertEqual(fixed['roles'][0]['title'], 'Staff Engineer')
        self.assertEqual([b['id'] for b in fixed['roles'][0]['bullets']], ['role-1-b2'])
        self.assertEqual(p['roles'][0]['title'], '')                  # the input is not changed
        d = tailor.Draft(roles=[{'role_id': 'role-1', 'bullets': [{'text': 'Staff Engineer', 'cites': ['role-1-b1'], 'flagship': False},
                                                                  {'text': 'Supported the on-call rotation.', 'cites': ['role-1-b2'], 'flagship': False}]}])
        shown = tailor.draft_to_profile(d, p)
        self.assertEqual(shown['roles'][0]['title'], 'Staff Engineer')
        self.assertEqual([b['text'] for b in shown['roles'][0]['bullets']], ['Supported the on-call rotation.'])   # not also a bullet
        self.assertIn('Staff Engineer', tailor.render(d, p, 'classic'))

    def test_a_one_bullet_role_keeps_its_title_through_trim(self):
        roles = [{'id': 'role-1', 'company': 'Example Corp', 'title': 'Senior Engineer', 'start': '2021', 'end': '', 'location': '',
                  'bullets': [{'id': 'role-1-b%d' % i, 'text': 'Supported team %d with routine work on internal tools.' % i, 'flagship': False} for i in range(1, 8)]},
                 {'id': 'role-2', 'company': 'Sample Labs', 'title': 'Platform Analyst', 'start': '2018', 'end': '2021', 'location': '',
                  'bullets': [{'id': 'role-2-b1', 'text': 'Helped with weekly reports.', 'flagship': False}]}]
        p = self.profile(roles)
        d = tailor.whole_draft(p, 'Kubernetes Terraform Cassandra')
        cut = tailor.trim(d, 1, pages=lambda x: 9)                    # never fits: every cut the order allows is made
        self.assertEqual([len(r['bullets']) for r in cut.roles], [3, 1])   # the newest role keeps 3
        self.assertIn('Platform Analyst', tailor.render(cut, p, 'classic'))
        self.assertTrue(cut.notice)


def big_profile(flagship=False):
    p = profile_mod.empty_profile()
    p['contact'].update(name='Robin Example', email='robin@example.com', phone='+1 555 0100', location='Springfield')
    p['summary'] = 'Platform engineer.'
    for i in range(1, 13):
        p['roles'].append({'id': 'role-%d' % i, 'company': 'Example Corp %d' % i, 'title': 'Engineer', 'start': str(2025 - 2 * i),
                           'end': str(2026 - 2 * i), 'location': '',
                           'bullets': [{'id': 'role-%d-b%d' % (i, j), 'text': 'Built service %d-%d that handled steady traffic for internal teams.' % (i, j),
                                        'flagship': flagship} for j in range(1, 11)]})
    p['skills'] = [{'id': 'skill-%d' % i, 'name': 'Tool %d' % i, 'category': ''} for i in range(1, 6)]
    return p


class MaxPages(TempData):
    """Item 4: export enforces max_pages on a large input: trim until within; past the usual order, trim further (never refuse)."""

    def pages(self, p):
        return lambda d: max(1, math.ceil(render_resume.render_html(tailor.draft_to_profile(d, p), 'classic').count('<li') / 40))

    def test_a_large_input_is_trimmed_to_the_limit(self):
        p = big_profile()
        d = tailor.whole_draft(p)
        cut, before, after = tailor.fit_export(d, p, 2, self.pages(p))
        self.assertGreater(before, 2)
        self.assertLessEqual(after, 2)
        self.assertTrue(cut.trimmed)

    def test_a_large_input_the_usual_order_cannot_cut_is_trimmed_further(self):
        # round 3: the export never refuses a draft the app built; past the usual order it makes the hard cuts
        p = big_profile(flagship=True)
        cut, before, after = tailor.fit_export(tailor.whole_draft(p), p, 2, self.pages(p))
        self.assertGreater(before, 2)
        self.assertLessEqual(after, 2)
        self.assertIn('cut further', cut.notice)

    def export(self, p):
        (self.data / 'profile.json').write_text(json.dumps(p), 'utf-8')
        pid = postings.add(Posting('fixture', 'mp%d' % id(p), 'Example Corp', 'Engineer', '', 'Springfield', DESC, '2026-12-01'), 'paste')[0].id
        srv = serve()
        self.addCleanup(srv.shutdown)
        with mock.patch.object(render_resume, 'export_pdf', side_effect=fake_pdf()):
            return call(srv, '/api/postings/%s/export-untailored' % pid, 'POST', {'template': 'classic'})

    def test_the_export_route_trims_a_large_profile_within_max_pages(self):
        st, res, _ = self.export(big_profile())
        self.assertEqual(st, 200, res)
        self.assertGreater(res['pages_before'], 2)
        self.assertLessEqual(res['pages'], 2)
        self.assertTrue(res['trimmed'])
        self.assertLessEqual(render_resume.page_count(self.data / 'out' / res['file']), 2)

    def test_the_export_route_trims_further_and_never_refuses(self):
        st, res, _ = self.export(big_profile(flagship=True))
        self.assertEqual(st, 200, res)
        self.assertLessEqual(res['pages'], 2)
        self.assertLessEqual(render_resume.page_count(self.data / 'out' / res['file']), 2)


if __name__ == '__main__':
    unittest.main()
