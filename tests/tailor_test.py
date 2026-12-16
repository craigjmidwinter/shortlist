try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import json, os, subprocess, sys, tempfile, unittest
from unittest import mock

DATA = tempfile.mkdtemp()
TEST_DATA_DIR = DATA   # tests/isolation.py points the data folder here for each test
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core import tailor, render_resume
from core.provider import Completion, Provider, ProviderOff

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROFILE = json.load(open(os.path.join(ROOT, 'fixtures', 'robin-profile.json'), encoding='utf-8'))
POSTING = {'posting_id': 'greenhouse:123', 'company': 'Acme Widgets', 'title': 'Backend Engineer',
           'description': 'Requirements\n- Python services\n- automated testing\n- build time and on-call guides'}


class Fake:
    def __init__(self, text, truncated=False):
        self.text, self.calls, self.truncated = text, 0, truncated

    def complete(self, prompt):
        self.calls += 1
        self.prompt = prompt
        return Completion(self.text, self.truncated, 'fake')


def reply(**over):
    r = {'summary': {'text': 'Software engineer with over a decade of experience.', 'cites': ['role-1']},
         'bullets': [{'text': 'Cut nightly build time from 40 minutes to 12 by caching dependencies.', 'cites': ['role-1-b1']},
                     {'text': 'Wrote the on-call guide used by the engineering group.', 'cites': ['role-1-b3']}],
         'skills': ['skill-python', 'skill-testing'], 'education': ['edu-1'],
         'cover': [[{'text': 'I build reliable services in Python.', 'cites': ['skill-python', 'role-1']},
                    {'text': 'I want to join Acme Widgets.', 'cites': ['role-1']}]]}
    r.update(over)
    return r


def run(r, wrap=lambda s: s):
    return tailor.tailor(PROFILE, POSTING, Fake(wrap(json.dumps(r))))


def bullets(d, rid):
    return next(r for r in d.roles if r['role_id'] == rid)['bullets']


class TrimAgeTest(unittest.TestCase):
    def profile(self):
        roles = []
        for year, words in [(2013, 'billing invoices receipts credits'), (2022, 'search indexing queries filters'),
                            (2016, 'alerts outages repairs incidents'), (2019, 'reports charts exports totals')]:
            roles.append({'id': str(year), 'start': f'{year}-03', 'end': '' if year == 2022 else str(year + 3),
                          'bullets': [{'id': f'{year}-{word}', 'text': f'Built {word} tools', 'flagship': False}
                                      for word in words.split()]})
        return {'roles': roles}

    def test_repeat_keeps_newer_copy(self):
        for reverse in (False, True):
            with self.subTest(reverse=reverse):
                p = self.profile()
                old, new = p['roles'][:2]
                old['bullets'][0]['text'] = 'Automated weekly billing reports'
                new['bullets'][0]['text'] = 'Automated weekly billing reports locally'
                if reverse:
                    p['roles'].reverse()
                d = tailor._trim(tailor.whole_draft(p), 1, lambda d: bool(d.trimmed), p)
                self.assertEqual(d.trimmed[0]['reason'], 'repeats another bullet')
                self.assertEqual(d.trimmed[0]['text'], old['bullets'][0]['text'])
                self.assertEqual(bullets(d, '2022')[0]['text'], new['bullets'][0]['text'])

    def test_oldest_cut_first_without_reordering(self):
        p = self.profile()
        d = tailor._trim(tailor.whole_draft(p), 1, lambda d: bool(d.trimmed), p)
        self.assertEqual([r['role_id'] for r in d.roles], [r['id'] for r in p['roles']])
        self.assertEqual([len(r['bullets']) for r in d.roles], [3, 4, 4, 4])

    def test_two_newest_keep_floor(self):
        p = self.profile()
        floor = tailor.ROLE_FLOOR

        def pages(d):
            return 1 if sum(len(r['bullets']) for r in d.roles) <= 2 * floor + 2 else 2

        d = tailor.trim_to_pages(tailor.whole_draft(p), 1, pages=pages, profile=p)
        self.assertEqual([len(r['bullets']) for r in d.roles], [1, floor, 1, floor])


class TailorTest(unittest.TestCase):
    def test_traced_draft_renders(self):
        d = run(reply())
        self.assertEqual(d.rejected, [])
        html = render_resume.render_html(tailor.draft_to_profile(d, PROFILE))
        self.assertIn('Cut nightly build time from 40 minutes to 12 by caching dependencies.', html)
        self.assertIn('data-item="role-1-b1"', html)
        self.assertIn('data-item="skill-python"', html)
        self.assertNotIn('SQL', html)  # skill not chosen
        self.assertNotIn('Reduced support tickets', html)
        self.assertEqual(len(d.cover), 1)

    def test_prose_and_fence_wrapped_json(self):
        d = run(reply(), lambda s: 'Here you go:\n```json\n%s\n```\nHope it helps {not json}' % s)
        self.assertEqual(d.rejected, [])
        with self.assertRaises(tailor.TailorError):
            tailor.tailor(PROFILE, POSTING, Fake('sorry, no'))
        with self.assertRaises(tailor.TailorError):
            tailor.tailor(PROFILE, POSTING, Fake('{"bullets": [', truncated=True))

    def test_untraced_claim_rejected_and_named(self):
        bad = 'Led a department of other engineers.'
        d = run(reply(bullets=[{'text': bad}, {'text': 'Wrote the on-call guide.', 'cites': ['role-1-b3']}]))
        self.assertIn(bad, [r['text'] for r in d.rejected])
        self.assertIn('cites no profile item', d.rejected[0]['reason'])
        html = tailor.render(d, PROFILE)
        self.assertNotIn(bad, html)

    def test_missing_id_rejected(self):
        d = run(reply(cover=[[{'text': 'I fixed things.', 'cites': ['role-9-b1']}]]))
        self.assertEqual(d.cover, [])
        self.assertIn('role-9-b1', d.rejected[0]['reason'])

    def test_invented_number_employer_skill_rejected(self):
        d = run(reply(bullets=[
            {'text': 'Cut nightly build time by 90% with caching.', 'cites': ['role-1-b1']},
            {'text': 'Wrote the on-call guide at Sample Labs.', 'cites': ['role-1-b3']},
            {'text': 'Wrote the on-call guide using kafka.', 'cites': ['role-1-b3']}]))
        reasons = ' | '.join(r['reason'] for r in d.rejected)
        self.assertIn('number', reasons)
        self.assertEqual(len(d.rejected), 3, d.rejected)
        texts = [b['text'] for r in d.roles for b in r['bullets']]
        self.assertFalse(any('90%' in t or 'kafka' in t or 'Sample Labs' in t for t in texts))

    def test_bad_skill_id_named(self):
        d = run(reply(skills=['skill-python', 'skill-cobol']))
        self.assertEqual(d.skills, ['skill-python'])
        self.assertEqual(d.rejected[0]['text'], 'skill-cobol')

    def test_flagship_added_and_survive_trim(self):
        d = run(reply(bullets=[]))
        self.assertEqual([b['cites'] for b in bullets(d, 'role-1')], [['role-1-b1'], ['role-1-b2']])
        t = tailor.trim(d, 0)  # impossible budget: only flagship remain
        self.assertEqual(len(bullets(t, 'role-1')), 2)
        self.assertEqual(len(bullets(t, 'role-2')), 1)
        self.assertTrue(t.notice)

    def _draft(self):
        d = tailor.Draft(posting_id='p', ask=['python', 'servic'])
        long = ' with services'
        d.roles = [
            {'role_id': 'role-1', 'bullets': [
                {'text': 'Built Python services handling 40 requests' + long, 'cites': ['role-1-b1'], 'flagship': True},
                {'text': 'Coached engineers on team practice', 'cites': ['role-1-b3'], 'flagship': False},
                {'text': 'Built Python services handling 40 requests per second' + long, 'cites': ['role-1-b2'], 'flagship': False},
                {'text': 'Organised the office plants rota', 'cites': ['role-1-b3'], 'flagship': False}]},
            {'role_id': 'role-2', 'bullets': [
                {'text': 'Wrote Python services for reports, 60 users', 'cites': ['role-2-b1'], 'flagship': False},
                {'text': 'Tidied the wiki pages', 'cites': ['role-2-b2'], 'flagship': False}]}]
        return d

    @mock.patch.object(tailor, 'BULLET_CHARS', 92)
    def test_trim_order(self):
        d = self._draft()
        full = tailor.line_count(d)
        # budget that needs exactly one cut: repeat goes first
        import core.tailor as T
        with mock.patch.object(T, 'LINES_PER_PAGE', full - 1):
            t = T.trim(d, 1)
        self.assertEqual([x['reason'] for x in t.trimmed], ['repeats another bullet'])
        with mock.patch.object(T, 'LINES_PER_PAGE', full - 3):
            t = T.trim(d, 1)
        reasons = [x['reason'] for x in t.trimmed]
        self.assertEqual(reasons[0], 'repeats another bullet')
        self.assertTrue(all(r in ('repeats another bullet', 'states a duty without a result',
                                  'the posting does not ask for it') for r in reasons[:3]))
        # Both roles keep their floor, including a role that started below it.
        self.assertEqual(len(bullets(t, 'role-1')), 3)
        self.assertEqual(len(bullets(t, 'role-2')), 2)
        with mock.patch.object(T, 'LINES_PER_PAGE', 1):
            t = T.trim(d, 1)
        self.assertEqual(t.notice != '', True)
        self.assertEqual(len(bullets(t, 'role-1')), 3)  # the newest role keeps ROLE_FLOOR
        self.assertEqual(len(bullets(t, 'role-2')), 2)
        self.assertEqual(tailor.trim(d, 5).trimmed, [])
        self.assertEqual(len(bullets(d, 'role-1')), 4)  # input untouched

    def test_trim_cuts_older_role_first_in_step_two(self):
        d = tailor.Draft(posting_id='p', ask=['python'])
        d.roles = [{'role_id': 'role-1', 'bullets': [
                        {'text': 'Python alpha work 10', 'cites': ['a'], 'flagship': False},
                        {'text': 'Python beta tooling 11', 'cites': ['b'], 'flagship': False}]},
                   {'role_id': 'role-2', 'bullets': [
                        {'text': 'Python gamma systems 12', 'cites': ['c'], 'flagship': False},
                        {'text': 'Python delta modules 13', 'cites': ['d'], 'flagship': False}]}]
        d.roles.insert(1, {'role_id': 'middle', 'bullets': [{'text': 'Python billing', 'cites': ['e']}]})
        import core.tailor as T
        with mock.patch.object(T, 'LINES_PER_PAGE', T.line_count(d) - 1):
            t = T.trim(d, 1)
        self.assertEqual(len(t.trimmed), 1)
        self.assertEqual(len(bullets(t, 'role-1')), 2)
        self.assertEqual(len(bullets(t, 'role-2')), 1)

    def test_provider_off_plain_error_no_process(self):
        with mock.patch('subprocess.Popen') as popen, mock.patch('socket.socket') as sock:
            with mock.patch.dict(os.environ, {'JOBKIT_DATA': tempfile.mkdtemp()}):
                for k in ('ANTHROPIC_API_KEY', 'OPENAI_API_KEY'):
                    os.environ.pop(k, None)
                with self.assertRaises(tailor.TailorError) as cm:
                    tailor.tailor(PROFILE, POSTING, Provider())
            popen.assert_not_called()
            sock.assert_not_called()
        self.assertIn('No provider', str(cm.exception))

    def test_save_load_roundtrip_atomic(self):
        d = run(reply())
        p = tailor.save_draft(d)
        self.assertEqual(p.parent.name, 'drafts')
        self.assertNotIn(':', p.name)
        self.assertEqual([f for f in os.listdir(p.parent) if f.endswith('.tmp')], [])
        self.assertEqual(tailor.load_draft('greenhouse:123').to_dict(), d.to_dict())
        self.assertIsNone(tailor.load_draft('nope'))

    def test_prompt_has_ids_and_posting(self):
        f = Fake(json.dumps(reply()))
        tailor.tailor(PROFILE, POSTING, f)
        self.assertIn('[role-1-b1]', f.prompt)
        self.assertIn('Backend Engineer', f.prompt)


def _draft_from_profile(p, roles=None, per_role=None):
    d = tailor.Draft(posting_id='p')
    d.summary = {'text': p['summary'], 'cites': ['x']}
    d.roles = [{'role_id': r['id'], 'bullets': [{'text': b['text'], 'cites': [b['id']], 'flagship': b['flagship']}
                                                for b in r['bullets'][:per_role]]} for r in p['roles'][:roles]]
    d.skills = [x['id'] for x in p['skills']]
    d.education = [x['id'] for x in p['education']]
    return d


@unittest.skipUnless(render_resume.find_browser(), 'no Chrome or Edge on this machine')
class PageFitTest(unittest.TestCase):
    """The line estimate must never promise a page count the real render exceeds."""

    def _pages(self, d, p, template, page='A4'):
        try:
            import pypdf
        except ImportError:
            self.skipTest('pypdf is not installed, so PDF pages cannot be counted')
        out = os.path.join(tempfile.mkdtemp(), 'fit.pdf')
        render_resume.export_pdf(tailor.render(d, p, template, {'page': page}), out)
        return len(pypdf.PdfReader(out).pages)

    def test_estimate_is_not_optimistic(self):
        long = json.load(open(os.path.join(ROOT, 'tests', 'fixtures', 'robin-long.json'), encoding='utf-8'))
        cases = [(PROFILE, None, None), (long, 2, 3), (long, 3, 3), (long, 4, 5), (long, 6, 5)]
        for template in ('two-rail', 'ledger'):
            for p, roles, per in cases:
                d = _draft_from_profile(p, roles, per)
                pages = self._pages(d, p, template)
                for k in (1, 2):
                    if tailor.fits(d, k):
                        self.assertLessEqual(pages, k, (template, roles, per, tailor.line_count(d)))

    def test_robin_is_one_page_and_trimmed_long_fits_two(self):
        d = _draft_from_profile(PROFILE)
        self.assertTrue(tailor.fits(d, 1))
        self.assertEqual(self._pages(d, PROFILE, 'two-rail'), 1)
        long = json.load(open(os.path.join(ROOT, 'tests', 'fixtures', 'robin-long.json'), encoding='utf-8'))
        full = _draft_from_profile(long)
        self.assertFalse(tailor.fits(full, 2))
        self.assertGreaterEqual(self._pages(full, long, 'two-rail'), 3)
        trimmed = tailor.trim(full, 2)
        self.assertTrue(tailor.fits(trimmed, 2))
        self.assertLessEqual(self._pages(trimmed, long, 'two-rail'), 2)
        self.assertLessEqual(self._pages(trimmed, long, 'two-rail', 'Letter'), 2)


if __name__ == '__main__':
    unittest.main()
