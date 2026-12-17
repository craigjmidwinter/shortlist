"""Every line on the resume is one the person wrote and has not denied. One test per path that could let a denied
or unwritten line reach a resume: the page fill's education, the general profile editor, the answer edit route,
and the fit check's "yes". Synthetic profiles only (invented); the provider is a stand-in command under tests/.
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
sys.path.insert(0, str(ROOT / 'tests'))
from core import fit, fitq, postings, profile as profile_mod, tailor
from sources.base import Posting
from server_tailor_test import fake_argv, serve, call
from fit_questions_test import PROFILE, REPLY, DESC, POSTING, ANSWER


def lines(d):
    return [b for r in d['roles'] for b in r['bullets']]


class EducationFill(unittest.TestCase):
    """Fix 1: the page fill checks an education entry's label against the deny list, like skills and bullets."""

    def test_a_denied_education_entry_is_never_added_back(self):
        p = json.loads(json.dumps(PROFILE))
        p['deny'] = ['certificate in data engineering']
        d = tailor.build_draft(p, POSTING, REPLY)
        d.education = []                                    # the draft left all education out: fill may add it back
        cands = tailor.fill_candidates(d, p)
        self.assertNotIn('edu-2', [x[2]['id'] for x in cands if x[0] == 'education'])
        self.assertIn('edu-1', [x[2]['id'] for x in cands if x[0] == 'education'])   # the rest still fills the page
        out = tailor.fill(d, p, 3)
        self.assertNotIn('edu-2', out.education)
        self.assertNotIn(['edu-2'], [a['cites'] for a in out.added])
        self.assertIn('edu-1', out.education)
        self.assertNotIn('Certificate in Data Engineering', tailor.render(out, p, 'classic'))


class Routes(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        env = mock.patch.dict(os.environ, {'JOBKIT_DATA': tmp.name, 'JOBKIT_EXTRA_PROGRAMS': sys.executable})
        env.start()
        self.addCleanup(env.stop)
        (self.data / 'profile.json').write_text(json.dumps(PROFILE), 'utf-8')
        self.pid = postings.add(Posting('fixture', 'ff1', POSTING['company'], POSTING['title'], '', 'Springfield', DESC,
                                        '2026-12-01'), 'paste')[0].id
        self.srv = serve()
        self.addCleanup(self.srv.shutdown)
        self.assertEqual(call(self.srv, '/api/provider', 'PUT', {'argv': fake_argv(REPLY)})[0], 200)
        st, d, _ = call(self.srv, '/api/postings/%s/tailor' % self.pid, 'POST', {})
        self.assertEqual(st, 200, d)

    def answer(self):
        base = '/api/postings/%s/questions' % self.pid
        st, v, _ = call(self.srv, base)
        q = next(x for x in v['questions'] if 'Cassandra' in x['requirement'])
        st, out, _ = call(self.srv, base, 'POST', {'row_id': q['row_id'], 'text': ANSWER, 'role': 'role-1', 'role_confirmed': True})
        self.assertEqual(st, 200, out)
        return out['saved']['id']

    def draft_lines(self):
        st, d, _ = call(self.srv, '/api/drafts/%s' % self.pid)
        self.assertEqual(st, 200, d)
        return lines(d), d

    def put_profile(self, change):
        prof = profile_mod.load()
        change(prof)
        return call(self.srv, '/api/profile', 'PUT', prof)

    def test_the_general_editor_applies_the_cap_the_deny_list_and_sync_answer(self):
        """Fix 2: PUT /api/profile checks the person's own answers like the fit-question routes do."""
        aid = self.answer()
        disk = (self.data / 'profile.json').read_text('utf-8')

        def set_text(t, deny=None):
            def f(p):
                next(a for a in p['answers'] if a['id'] == aid)['text'] = t
                if deny is not None:
                    p['deny'] = deny
            return f

        # the 300-character cap: refused, nothing written, the resume keeps the old words
        st, e, _ = self.put_profile(set_text('Ran Cassandra clusters ' + 'x' * 300))
        self.assertEqual(st, 422, e)
        self.assertIn('answers[', e['errors'][0]['path'])
        self.assertEqual((self.data / 'profile.json').read_text('utf-8'), disk)
        # the deny list (including a phrase added in the same save): refused, nothing written
        st, e, _ = self.put_profile(set_text('Ran 4 Cassandra clusters on FedRAMP systems.', ['fedramp']))
        self.assertEqual(st, 422, e)
        self.assertIn('Not true of me', e['errors'][0]['message'])
        self.assertEqual((self.data / 'profile.json').read_text('utf-8'), disk)
        ls, _ = self.draft_lines()
        self.assertIn({'text': ANSWER, 'cites': [aid], 'flagship': False}, ls)
        # sync_answer: an accepted edit is cleaned like a typed answer and the resume line takes the new words
        st, e, _ = self.put_profile(set_text('  Ran 4 Cassandra   clusters.\n'))
        self.assertEqual(st, 200, e)
        self.assertEqual(next(a for a in profile_mod.load()['answers'] if a['id'] == aid)['text'], 'Ran 4 Cassandra clusters.')
        ls, _ = self.draft_lines()
        self.assertIn({'text': 'Ran 4 Cassandra clusters.', 'cites': [aid], 'flagship': False}, ls)
        self.assertNotIn(ANSWER, [b['text'] for b in ls])
        # removed in the editor: the line comes off every saved resume, with the reason named
        st, e, _ = self.put_profile(lambda p: p.update(answers=[a for a in p['answers'] if a['id'] != aid]))
        self.assertEqual(st, 200, e)
        ls, d = self.draft_lines()
        self.assertNotIn([aid], [b['cites'] for b in ls])
        self.assertIn('its answer was deleted', [t['reason'] for t in d['trimmed']])

    def test_editing_an_answer_by_id_marks_it_as_the_persons_own(self):
        """Fix 3: PUT /api/answers/<id> sets source "you", so its grounding text is the person's words alone."""
        prof = profile_mod.load()
        prof['answers'] = [{'id': 'ans-old', 'question': 'Have you run Cassandra in production?', 'text': 'Yes.', 'role': 'role-1'}]
        profile_mod.save(prof)
        st, e, _ = call(self.srv, '/api/answers/ans-old', 'PUT', {'text': 'Ran 4 Cassandra clusters.', 'role': 'role-1'})
        self.assertEqual(st, 200, e)
        saved = next(a for a in profile_mod.load()['answers'] if a['id'] == 'ans-old')
        self.assertEqual((saved['source'], saved['text']), ('you', 'Ran 4 Cassandra clusters.'))
        self.assertEqual([a['id'] for a in fitq.user_answers(profile_mod.load())], ['ans-old'])


class FitYes(unittest.TestCase):
    """Fix 4: a "yes" in the fit check adds only words the person typed: no skill named from the posting."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = mock.patch.dict(os.environ, {'JOBKIT_DATA': tmp.name})
        env.start()
        self.addCleanup(env.stop)
        self.prof = json.loads((ROOT / 'fixtures' / 'robin-profile.json').read_text('utf-8'))
        profile_mod.save(self.prof)
        desc = 'Requirements\n- Experience with Rust services\n- Experience with payments reporting\n'
        self.posting = {'posting_id': 'p1', 'title': 'Engineer', 'company': 'Example Corp', 'description': desc}

    def yes(self, sentence):
        q = next(x for x in fit.view(self.prof, self.posting)['questions'] if 'Rust' in x['requirement'])
        v = fit.answer(self.prof, self.posting, q['row_id'], 'yes', sentence)
        prop = next(p for p in v['proposals'] if p['row_id'] == q['row_id'])
        self.assertNotIn('skill', prop)                      # the posting's wording is a placeholder only
        return q['row_id'], prop

    @staticmethod
    def texts(p):
        out = [s.get('name') or '' for s in p.get('skills') or []]
        out += [b.get('text') or '' for r in p.get('roles') or [] for b in r.get('bullets') or []]
        return out

    def test_after_a_yes_no_skill_exists_that_the_person_did_not_type(self):
        sentence = 'Ran a Rust service for the reporting team at Example Corp in 2022, used by 3 teams.'
        rid, prop = self.yes(sentence)
        self.assertEqual(prop['skill_hint'], 'rust')
        added, new = fit.confirm(self.prof, self.posting, rid, sentence)
        self.assertEqual(len(added), 1)                      # the sentence only: no skill
        self.assertEqual(new['skills'], self.prof['skills'])
        typed = {sentence}
        self.assertEqual(set(self.texts(new)) - set(self.texts(self.prof)), typed)
        self.assertEqual(profile_mod.load(), new)

    def test_a_skill_is_added_only_as_the_person_typed_it(self):
        sentence = 'Ran a Rust service for the reporting team at Example Corp in 2022, used by 3 teams.'
        rid, _ = self.yes(sentence)
        added, new = fit.confirm(self.prof, self.posting, rid, sentence, skill='  Rust   (async services) ')
        self.assertEqual(len(added), 2)
        self.assertEqual(set(self.texts(new)) - set(self.texts(self.prof)), {sentence, 'Rust (async services)'})

    def test_a_typed_skill_on_the_deny_list_is_refused(self):
        self.prof['deny'] = ['async services']
        profile_mod.save(self.prof)
        rid, _ = self.yes('Ran a Rust service for the reporting team at Example Corp in 2022, used by 3 teams.')
        with self.assertRaises(fit.FitError):
            fit.confirm(self.prof, self.posting, rid, skill='Rust async services')
        self.assertEqual(profile_mod.load(), self.prof)


class FillDiagnostic(unittest.TestCase):
    """Addendum: fill() records what it had and what it placed, and why it stopped: counts and reasons, never text."""

    def demo(self, name):
        robin = json.loads(next(p for p in (ROOT / 'fixtures' / name, ROOT / 'tests' / 'fixtures' / name) if p.exists()).read_text('utf-8'))
        b = robin['roles'][0]['bullets'][0]
        posting = {'posting_id': 'fixture:demo', 'company': 'Example Corp', 'title': 'Engineer',
                   'description': 'Requirements\n- Python\n- reporting'}
        d = tailor.build_draft(robin, posting, {'bullets': [{'text': b['text'], 'cites': [b['id']]}]})
        return robin, d

    def assert_no_text(self, stats, robin):
        flat = json.dumps(stats)
        words = [s['name'] for s in robin.get('skills') or []] + [x['text'] for r in robin['roles'] for x in r['bullets']]
        for w in words:
            self.assertNotIn(w, flat)
        self.assertEqual(set(stats), {'available', 'added', 'available_by_kind', 'added_by_kind', 'stop', 'measure', 'measure_note', 'max_pages'})

    def test_the_demo_profile_uses_every_candidate(self):
        robin, d = self.demo('robin-profile.json')
        f = tailor.fill(d, robin, 2)
        st = f.fill_stats
        self.assertEqual(st['stop'], 'all_used')
        self.assertEqual(st['available'], st['added'])
        self.assertEqual(st['added'], len([a for a in f.added if a['reason'] == tailor.FILL_REASON]))
        self.assertEqual(sum(st['available_by_kind'].values()), st['available'])
        self.assertEqual(st['measure'], 'estimate')
        self.assert_no_text(st, robin)
        # kept with the saved draft's metadata
        self.assertEqual(tailor.Draft.from_dict(f.to_dict()).fill_stats, st)

    def test_the_page_cap_is_named_when_it_stops_the_fill(self):
        robin, d = self.demo('robin-full.json')
        # a stand-in page counter; round 3: fill first brings each role to 3 bullets (5 here), then fills to the cap
        f = tailor.fill(d, robin, 1, pages=lambda x: 1 if len(x.added) <= 8 else 2)
        st = f.fill_stats
        self.assertEqual((st['stop'], st['added'], st['measure'], st['max_pages']), ('page_cap', 8, 'pdf', 1))
        self.assertGreater(st['available'], st['added'])
        self.assertIn(st['stop'], tailor.FILL_STOPS)
        self.assert_no_text(st, robin)
        g = tailor.fill(d, robin, 1, pages=mock.Mock(side_effect=tailor.MeasureError('no browser')))
        self.assertEqual(g.fill_stats['measure'], 'estimate')     # the fallback is named too
        h = tailor.fill(d, robin, 1, pages=lambda x: 2)              # over with the 3-bullet floor: cut by the shared order
        self.assertEqual((h.fill_stats['stop'], h.fill_stats['added']), ('over_limit_before_fill', 5))


if __name__ == '__main__':
    unittest.main()
