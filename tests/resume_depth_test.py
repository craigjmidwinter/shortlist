"""Resume depth: a senior profile must fill its page limit from the knowledge base, word for word and cited.

The cause of thin resumes: the draft held only the lines the model chose (it was told to leave out what does not
help), a role it left out got one bullet back, skills and education were only the model's few, and nothing ever
added the person's own items back when the page had room. tailor.fill() is the fix. Fixture: a synthetic senior
profile (tests/fixtures/senior-profile.json, invented) and a short model reply (tests/fixtures/senior-reply.json).
"""
try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import json, os, sys, tempfile, unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from core import tailor, render_resume

PROFILE = json.loads((ROOT / 'tests' / 'fixtures' / 'senior-profile.json').read_text('utf-8'))
REPLY = json.loads((ROOT / 'tests' / 'fixtures' / 'senior-reply.json').read_text('utf-8'))
POSTING = {'posting_id': 'fixture:senior', 'company': 'Northwind Example', 'title': 'Principal Platform Engineer',
           'description': 'Requirements\n- Kubernetes and Terraform at scale\n- Kafka or another event platform\n'
                          '- reliability programmes, incident response and on-call\n- Python or Go\n- mentoring senior engineers'}


def thin():
    return tailor.build_draft(PROFILE, POSTING, REPLY)


def bullets(d):
    return [b for r in d.roles for b in r['bullets']]


def per_role(d):
    return {r['role_id']: len(r['bullets']) for r in d.roles}


PROFILE_TEXT = {b['id']: b['text'] for r in PROFILE['roles'] for b in r['bullets']}


class FillTest(unittest.TestCase):
    """No browser: the line estimate decides. These run everywhere."""

    def test_before_the_fix_the_draft_is_thin(self):
        d = thin()
        self.assertEqual(d.rejected, [])
        self.assertLessEqual(len(bullets(d)), 8)                       # 6 chosen, 2 put back one per role
        self.assertEqual(per_role(d), {'role-1': 3, 'role-2': 2, 'role-3': 1, 'role-4': 1, 'role-5': 1})
        self.assertEqual(len(d.skills), 6)
        self.assertLessEqual(tailor.line_count(d, PROFILE, 'classic'), 1.5 * tailor.CLASSIC_LINES_PER_PAGE)

    def test_fill_reaches_depth(self):
        d = tailor.fill(thin(), PROFILE, 2, template='classic')
        n = per_role(d)
        self.assertGreaterEqual(len(bullets(d)), 20, n)
        self.assertGreaterEqual(n['role-1'], 6, n)
        self.assertGreaterEqual(n['role-2'], 5, n)
        self.assertTrue(all(v >= 2 for v in n.values()), n)
        self.assertGreaterEqual(n['role-1'], n['role-2'])
        self.assertGreaterEqual(n['role-2'], n['role-4'])
        self.assertEqual(len(d.skills), len(PROFILE['skills']))       # every skill: the skills section is full
        self.assertEqual(len(d.education), 2)
        self.assertTrue(tailor.fits(d, 2, PROFILE, 'classic'))
        self.assertFalse(tailor.fits(d, 1, PROFILE, 'classic'))
        # trim with the same estimate keeps everything fill added
        self.assertEqual(tailor.trim(d, 2, profile=PROFILE, template='classic').trimmed, [])

    def test_every_added_line_is_a_profile_item_word_for_word(self):
        before = thin()
        d = tailor.fill(before, PROFILE, 2)
        idx, vocab = tailor._item_index(PROFILE), tailor._vocab(PROFILE)
        self.assertTrue(d.added)
        for a in d.added:
            self.assertEqual(a['reason'], tailor.FILL_REASON)
            self.assertEqual(len(a['cites']), 1)
        for b in bullets(d):
            self.assertEqual(tailor.check_line(b['text'], b['cites'], PROFILE, idx, vocab, POSTING), '', b)
        old = {b['text'] for b in bullets(before)}
        for b in bullets(d):
            if b['text'] not in old:
                self.assertEqual(b['text'], PROFILE_TEXT[b['cites'][0]])   # verbatim, cited by its own id
        cited = [c for b in bullets(d) for c in b['cites']]
        self.assertEqual(len(cited), len(set(cited)))                       # no bullet twice
        self.assertEqual(before.to_dict(), thin().to_dict())                # input untouched

    def test_the_rendered_resume_has_projects_skills_and_every_role(self):
        d = tailor.fill(thin(), PROFILE, 2)
        html = tailor.render(d, PROFILE, 'classic')
        for pr in PROFILE['projects']:
            self.assertIn('data-item="%s"' % pr['id'], html)
        for s in PROFILE['skills']:
            self.assertIn('data-item="%s"' % s['id'], html)
        for r in PROFILE['roles']:
            self.assertIn('data-item="%s"' % r['id'], html)

    def test_a_denied_line_is_never_added(self):
        p = json.loads(json.dumps(PROFILE))
        p['deny'] = ['first automated backups']
        d = tailor.fill(tailor.build_draft(p, POSTING, REPLY), p, 2)
        self.assertNotIn('role-5-b3', [c for b in bullets(d) for c in b['cites']])

    def test_a_draft_over_the_limit_is_left_for_trim(self):
        d = tailor.fill(thin(), PROFILE, 5)
        self.assertEqual(d.fill_stats['stop'], 'all_used')     # the premise: d already holds every item fill could add
        f = tailor.fill(d, PROFILE, 1)
        self.assertEqual(dict(f.to_dict(), fill_stats={}), dict(d.to_dict(), fill_stats={}))   # nothing placed
        self.assertEqual(f.fill_stats['added'], 0)

    def test_measured_fill_takes_the_most_that_fits(self):
        # a stand-in page counter: one page per 12 bullets, so the answer is known
        def pages(d):
            return 1 + (len(bullets(d)) - 1) // 12
        d = tailor.fill(thin(), PROFILE, 2, pages=pages)
        self.assertEqual(len(bullets(d)), 24)
        f = tailor.fill(thin(), PROFILE, 2, pages=mock.Mock(side_effect=tailor.MeasureError('no browser')))
        g = tailor.fill(thin(), PROFILE, 2)
        self.assertEqual(f.fill_stats.pop('measure_note'), 'browser_failed')   # falls back to the estimate, and says so
        self.assertIsNone(g.fill_stats.pop('measure_note'))                   # the estimate was the only measure asked for
        self.assertEqual(f.to_dict(), g.to_dict())

    def test_a_short_profile_keeps_everything_and_stays_short(self):
        robin = json.loads((ROOT / 'fixtures' / 'robin-profile.json').read_text('utf-8'))
        d = tailor.build_draft(robin, POSTING, {'bullets': [{'text': robin['roles'][0]['bullets'][0]['text'],
                                                             'cites': [robin['roles'][0]['bullets'][0]['id']]}]})
        f = tailor.fill(d, robin, 2)
        self.assertEqual(len(bullets(f)), sum(len(r['bullets']) for r in robin['roles']))
        self.assertTrue(tailor.fits(f, 1, robin, 'classic'))


def page_fill(pdf):
    """Last baseline in the Letter content box (10 inches at 96 CSS pixels per inch)."""
    pages = render_resume.page_count(pdf)
    return pages, render_resume.last_fill(pdf, pages, 960)


class ImportKeepsDepthTest(unittest.TestCase):
    """Not a cause: the built-in reader keeps every bullet of a long one-column resume (the senior fixture printed
    as text, as the classic layout lays it out)."""

    def test_reader_keeps_every_bullet(self):
        from core import extract
        lines = [('- ' if b['kind'] == 'bullet' else '') + b['text'] for b in render_resume.classic_blocks(PROFILE)]
        d, unplaced = extract.extract_files_report([('resume.txt', '\n'.join(lines).encode('utf-8'))])
        self.assertEqual([len(r['bullets']) for r in d['roles']], [len(r['bullets']) for r in PROFILE['roles']])
        self.assertEqual([len(x['bullets']) for x in d['projects']], [len(x['bullets']) for x in PROFILE['projects']])
        got = {b['text'] for r in d['roles'] for b in r['bullets']}
        self.assertEqual(got, set(PROFILE_TEXT.values()))
        self.assertEqual(unplaced, [])


@unittest.skipUnless(render_resume.find_browser(), 'no Chrome or Edge on this machine')
class PageFillTest(unittest.TestCase):
    """The rendered PDF: before the fix one page and a stub, after it two full pages (one more item makes three)."""

    def fill_of(self, d, profile=PROFILE):
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, 'r.pdf')
            fitted, _, _ = tailor.fit_export(d, profile, 2, tailor.measured(profile, 'classic'))
            render_resume.export_pdf(tailor.render(fitted, profile, 'classic'), out)
            return page_fill(out)

    def pages(self, d):
        return render_resume.measure_pages(tailor.render(d, PROFILE, 'classic'))

    def test_before_one_page_and_a_stub_after_two_full_pages(self):
        before = thin()
        n_before, fill_before = self.fill_of(before)
        self.assertEqual(n_before, 2)
        self.assertLess(fill_before, 0.4)            # page two holds only the end of the skills and education
        measure = tailor.measured(PROFILE, 'classic')
        after = tailor.trim(tailor.fill(before, PROFILE, 2, pages=measure, template='classic'), 2, pages=measure)
        n_after, fill_after = self.fill_of(after)
        self.assertEqual(n_after, 2)
        self.assertGreater(fill_after, 0.85)          # page two is full
        self.assertEqual(after.trimmed, [])
        n = per_role(after)
        self.assertGreaterEqual(len(bullets(after)), 20, n)
        self.assertGreaterEqual(n['role-1'], 6, n)
        self.assertTrue(all(v >= 2 for v in n.values()), n)
        left = tailor.fill_candidates(after, PROFILE)
        if left:   # page two is full: the next item the knowledge base holds would start a third page
            self.assertEqual(self.pages(tailor._with(after, PROFILE, left[:1])), 3)
        sys.stderr.write('\nresume depth (classic, Letter): before %d pages, last %.0f%% full, %d bullets; after %d pages, '
                         'last %.0f%% full, %d bullets %s, %d skills, %d projects\n'
                         % (n_before, 100 * fill_before, len(bullets(before)), n_after, 100 * fill_after,
                            len(bullets(after)), n, len(after.skills), len(PROFILE['projects'])))

    def test_the_classic_estimate_is_not_optimistic(self):
        for k in range(0, 60, 6):
            cands = tailor.fill_candidates(thin(), PROFILE)
            d = tailor._with(thin(), PROFILE, cands[:k])
            for limit in (1, 2):
                if tailor.fits(d, limit, PROFILE, 'classic'):
                    self.assertLessEqual(self.pages(d), limit, (k, limit, tailor.line_count(d, PROFILE, 'classic')))


class ServerFillTest(unittest.TestCase):
    """The tailor route fills after it fits, and the saved draft names what it added."""

    def test_route(self):
        sys.path.insert(0, str(ROOT / 'tests'))
        from server_tailor_test import fake_argv, serve, call
        from core import postings
        from sources.base import Posting
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {'JOBKIT_DATA': tmp, 'JOBKIT_EXTRA_PROGRAMS': sys.executable}):
            Path(tmp, 'profile.json').write_text(json.dumps(PROFILE), 'utf-8')
            pid = postings.add(Posting('fixture', 'sr1', POSTING['company'], POSTING['title'], '', 'Springfield',
                                       POSTING['description'], '2026-12-01'), 'paste')[0].id
            srv = serve()
            try:
                self.assertEqual(call(srv, '/api/provider', 'PUT', {'argv': fake_argv(REPLY)})[0], 200)
                st, d, _ = call(srv, '/api/postings/%s/tailor' % pid, 'POST', {})
                self.assertEqual(st, 200, d)
                self.assertGreaterEqual(sum(len(r['bullets']) for r in d['roles']), 20)
                self.assertTrue(any(a['kind'] == 'bullet' for a in d['added']))
                st, again, _ = call(srv, '/api/drafts/%s' % pid)
                self.assertEqual(again['added'], d['added'])
            finally:
                srv.shutdown()


if __name__ == '__main__':
    unittest.main()
