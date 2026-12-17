"""Fit questions on a pick (UX R2 item F): a gap -> a question -> the person's answer -> a knowledge-base entry ->
a resume bullet citing it. Synthetic profile only (tests/fixtures/senior-profile.json, invented). The provider is
never called for any of this, and nothing is fetched.
"""
try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import json, os, socket, stat, sys, tempfile, unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))
from core import fitq, postings, profile as profile_mod, tailor
from server import app
from sources.base import Posting
from server_tailor_test import fake_argv, serve, call

PROFILE = json.loads((ROOT / 'tests' / 'fixtures' / 'senior-profile.json').read_text('utf-8'))
REPLY = json.loads((ROOT / 'tests' / 'fixtures' / 'senior-reply.json').read_text('utf-8'))
DESC = ('Requirements\n- Experience running Cassandra clusters in production\n- Kubernetes and Terraform\n- Strong Python\n\n'
        'Nice to have\n- Experience with FedRAMP compliance')
POSTING = {'posting_id': 'fixture:fq', 'id': 'fixture:fq', 'company': 'Northwind Example', 'title': 'Principal Platform Engineer',
           'location': 'Springfield', 'description': DESC, 'source': 'fixture', 'url': '', 'posted': '2026-12-01'}
ANSWER = 'Ran 4 Cassandra clusters holding 30 TB for the payments platform from 2019 to 2022, with no data loss.'


def no_network():
    """Every outbound socket connection fails the test."""
    return mock.patch.object(socket.socket, 'connect', side_effect=AssertionError('a network connection was attempted'))


class Core(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = mock.patch.dict(os.environ, {'JOBKIT_DATA': self.tmp.name})
        env.start()
        self.addCleanup(env.stop)
        profile_mod.save(PROFILE)

    def gap(self):
        q = fitq.questions(PROFILE, POSTING, 'fixture:fq')
        self.assertTrue(q)
        return next(x for x in q if 'Cassandra' in x['requirement'])

    def test_gap_question_answer_entry_bullet(self):
        with no_network():
            q = self.gap()
            self.assertIn('Cassandra', q['question'])
            self.assertEqual(q['role'], 'role-1')                     # a default only; the person chooses
            entry, new = fitq.save_answer(PROFILE, POSTING, 'fixture:fq', q['row_id'], '  ' + ANSWER + '\n', 'role-1', role_confirmed=True)
            # a first-class, user-attributed knowledge-base entry, saved in the data folder's profile.json
            self.assertEqual(entry['text'], ANSWER)
            self.assertEqual((entry['source'], entry['role'], entry['requirement']), ('you', 'role-1', q['requirement']))
            saved = profile_mod.load()
            self.assertIn(entry, saved['answers'])
            self.assertEqual(profile_mod.validate(saved), [])
            # nothing else changed: no skill, no bullet, no number the person did not type
            rest = dict(saved, answers=[])
            self.assertEqual(rest, dict(PROFILE, answers=[]))
            # the resume: the answer is placed under its job, word for word, cited by its id
            d = tailor.add_answer(tailor.build_draft(new, POSTING, REPLY), new, entry['id'])
            role1 = next(r for r in d.roles if r['role_id'] == 'role-1')['bullets']
            line = next(b for b in role1 if b['cites'] == [entry['id']])
            self.assertEqual(line['text'], ANSWER)
            idx, vocab = tailor._item_index(new), tailor._vocab(new)
            self.assertEqual(tailor.check_line(line['text'], line['cites'], new, idx, vocab, POSTING), '')
            html = tailor.render(d, new, 'classic')
            self.assertIn('data-item="%s"' % entry['id'], html)
            self.assertIn(ANSWER, html)
            self.assertNotIn(ANSWER, [x['text'] for x in tailor.report(d, new)['reworded']])   # the person's own wording
            # answered: not asked again
            self.assertNotIn(q['row_id'], [x['row_id'] for x in fitq.questions(new, POSTING, 'fixture:fq')])

    def test_the_answer_is_reused_by_later_tailoring(self):
        q = self.gap()
        entry, new = fitq.save_answer(PROFILE, POSTING, 'fixture:fq', q['row_id'], ANSWER, 'role-1', role_confirmed=True)
        self.assertIn('[%s] BULLET (in your own words, from a fit question): %s' % (entry['id'], ANSWER),
                      tailor.build_prompt(new, POSTING))
        # a model line may cite it and is anchored under its job
        r = dict(REPLY, bullets=REPLY['bullets'] + [{'text': ANSWER, 'cites': [entry['id']]}])
        d = tailor.build_draft(new, POSTING, r)
        self.assertEqual(d.rejected, [])
        self.assertIn([entry['id']], [b['cites'] for b in next(x for x in d.roles if x['role_id'] == 'role-1')['bullets']])
        # and fill() offers it first among that job's own unused items
        d = tailor.build_draft(new, POSTING, REPLY)
        bullets = [c for c in tailor.fill_candidates(d, new) if c[0] == 'bullet' and c[1] == 'role-1']
        self.assertEqual(bullets[0][2]['id'], entry['id'])

    def test_skip_and_refusals_write_nothing_and_invent_nothing(self):
        before = (Path(self.tmp.name) / 'profile.json').read_bytes()
        q = self.gap()
        for text, role, why in (('', 'role-1', 'Type your answer'), ('   ', '', 'Type your answer'),
                                ('x' * 301, '', 'under 300'), (ANSWER, 'role-99', 'not in your profile')):
            with self.assertRaises(fitq.QuestionError) as cm:
                fitq.save_answer(PROFILE, POSTING, 'fixture:fq', q['row_id'], text, role)
            self.assertIn(why, str(cm.exception))
        p = dict(PROFILE, deny=['Cassandra clusters'])
        with self.assertRaises(fitq.QuestionError):
            fitq.save_answer(p, POSTING, 'fixture:fq', q['row_id'], ANSWER, 'role-1', role_confirmed=True)
        with self.assertRaises(fitq.QuestionError):
            fitq.save_answer(PROFILE, POSTING, 'fixture:fq', 'r0000000000', ANSWER, '')
        fitq.skip(PROFILE, POSTING, 'fixture:fq', q['row_id'])
        self.assertNotIn(q['row_id'], [x['row_id'] for x in fitq.questions(PROFILE, POSTING, 'fixture:fq')])
        self.assertEqual((Path(self.tmp.name) / 'profile.json').read_bytes(), before)   # skipping never writes the profile

    def test_an_answer_with_no_job_stays_off_the_resume(self):
        q = next(x for x in fitq.questions(PROFILE, POSTING, 'fixture:fq') if 'FedRAMP' in x['requirement'])
        self.assertEqual(q['role'], '')
        entry, new = fitq.save_answer(PROFILE, POSTING, 'fixture:fq', q['row_id'], 'Led one FedRAMP Moderate audit at Example Corp in 2021.', '')
        d = tailor.build_draft(new, POSTING, REPLY)
        self.assertEqual(tailor.add_answer(d, new, entry['id']).to_dict(), d.to_dict())
        self.assertNotIn(entry['id'], [c[2]['id'] for c in tailor.fill_candidates(d, new) if c[0] == 'bullet'])

    def test_edit_and_delete_reach_the_drafts(self):
        q = self.gap()
        entry, new = fitq.save_answer(PROFILE, POSTING, 'fixture:fq', q['row_id'], ANSWER, 'role-1', role_confirmed=True)
        d = tailor.add_answer(tailor.build_draft(new, POSTING, REPLY), new, entry['id'])
        e, changed = tailor.sync_answer(d, entry['id'], 'Ran 4 Cassandra clusters.')
        self.assertTrue(changed)
        self.assertIn('Ran 4 Cassandra clusters.', [b['text'] for r in e.roles for b in r['bullets']])
        g, changed = tailor.sync_answer(d, entry['id'], None)
        self.assertTrue(changed)
        self.assertNotIn([entry['id']], [b['cites'] for r in g.roles for b in r['bullets']])
        self.assertEqual(g.trimmed[-1], {'text': ANSWER, 'reason': 'its answer was deleted'})
        old, a, newer = fitq.edit_answer(new, entry['id'], 'Ran 4 Cassandra clusters.', 'role-2')
        self.assertEqual((old, a['text'], a['role']), (ANSWER, 'Ran 4 Cassandra clusters.', 'role-2'))
        # a deleted job does not block saving the profile; the answer just leaves the resume
        orphan = dict(newer, roles=[r for r in newer['roles'] if r['id'] != 'role-2'])
        self.assertEqual(profile_mod.validate(orphan), [])
        self.assertEqual(tailor._item_index(orphan)[entry['id']]['role'], None)
        gone = fitq.delete_answer(newer, entry['id'])
        self.assertEqual(gone['answers'], [])
        self.assertEqual(profile_mod.load()['answers'], [])


@unittest.skipIf(os.name != 'posix', 'file modes are POSIX')
class Routes(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        self.marker = self.data / 'provider-was-called'
        env = mock.patch.dict(os.environ, {'JOBKIT_DATA': tmp.name, 'JOBKIT_EXTRA_PROGRAMS': sys.executable})
        env.start()
        self.addCleanup(env.stop)
        (self.data / 'profile.json').write_text(json.dumps(PROFILE), 'utf-8')
        self.pid = postings.add(Posting('fixture', 'fq1', POSTING['company'], POSTING['title'], '', 'Springfield', DESC,
                                        '2026-12-01'), 'paste')[0].id
        self.srv = serve()
        self.addCleanup(self.srv.shutdown)
        self.assertEqual(call(self.srv, '/api/provider', 'PUT', {'argv': fake_argv(REPLY)})[0], 200)
        st, self.draft, _ = call(self.srv, '/api/postings/%s/tailor' % self.pid, 'POST', {})
        self.assertEqual(st, 200, self.draft)
        # from here on, any provider call leaves a marker
        path = self.data / 'marking_cli.py'
        path.write_text('import sys; sys.stdin.read(); open(%r, "w").write("x"); print(%r)\n' % (str(self.marker), json.dumps(REPLY)), 'utf-8')
        self.assertEqual(call(self.srv, '/api/provider', 'PUT', {'argv': [sys.executable, str(path)]})[0], 200)

    def base(self):
        return '/api/postings/%s/questions' % self.pid

    def test_gap_to_resume_bullet_through_the_routes(self):
        st, v, _ = call(self.srv, self.base())
        self.assertEqual(st, 200, v)
        q = next(x for x in v['questions'] if 'Cassandra' in x['requirement'])
        st, out, _ = call(self.srv, self.base(), 'POST', {'row_id': q['row_id'], 'text': ANSWER, 'role': 'role-1', 'role_confirmed': True})
        self.assertEqual(st, 200, out)
        aid = out['saved']['id']
        self.assertIn(aid, [a['id'] for a in out['answers']])
        # the draft is re-made at once, locally: the answer is a resume bullet citing it
        lines = [b for r in out['draft']['roles'] for b in r['bullets']]
        self.assertIn({'text': ANSWER, 'cites': [aid], 'flagship': False}, lines)
        st, d, _ = call(self.srv, '/api/drafts/%s' % self.pid)
        self.assertIn([aid], [b['cites'] for r in d['roles'] for b in r['bullets']])
        self.assertFalse(self.marker.exists())                     # no provider call
        # saved only in the data folder, private like the rest of it
        prof = self.data / 'profile.json'
        self.assertEqual(json.loads(prof.read_text('utf-8'))['answers'][-1]['text'], ANSWER)
        self.assertEqual(stat.S_IMODE(prof.stat().st_mode) & 0o077, 0)
        # edit: the words change on the resume too; delete: the line goes, and the reason is named
        st, e, _ = call(self.srv, '/api/answers/%s' % aid, 'PUT', {'text': 'Ran 4 Cassandra clusters.', 'role': 'role-1', 'posting_id': self.pid})
        self.assertEqual(st, 200, e)
        st, d, _ = call(self.srv, '/api/drafts/%s' % self.pid)
        self.assertIn('Ran 4 Cassandra clusters.', [b['text'] for r in d['roles'] for b in r['bullets']])
        st, e, _ = call(self.srv, '/api/answers/%s/delete' % aid, 'POST', {})
        self.assertEqual((st, e['answers']), (200, []))
        st, d, _ = call(self.srv, '/api/drafts/%s' % self.pid)
        self.assertNotIn([aid], [b['cites'] for r in d['roles'] for b in r['bullets']])
        self.assertIn('its answer was deleted', [t['reason'] for t in d['trimmed']])
        self.assertFalse(self.marker.exists())

    def test_skip_and_bad_input(self):
        st, v, _ = call(self.srv, self.base())
        q = v['questions'][0]
        self.assertEqual(call(self.srv, self.base(), 'POST', {'row_id': q['row_id'], 'text': ''})[0], 422)
        self.assertEqual(call(self.srv, self.base(), 'POST', {'text': ANSWER})[0], 422)
        self.assertEqual(call(self.srv, '/api/answers/ans-404', 'PUT', {'text': 'x'})[0], 404)
        st, v2, _ = call(self.srv, self.base() + '/skip', 'POST', {'row_id': q['row_id']})
        self.assertEqual(st, 200)
        self.assertNotIn(q['row_id'], [x['row_id'] for x in v2['questions']])
        self.assertEqual(json.loads((self.data / 'profile.json').read_text('utf-8')).get('answers'), [])

    def test_every_new_route_needs_the_token(self):
        import urllib.request, urllib.error
        for method, path in (('GET', self.base()), ('POST', self.base()), ('POST', self.base() + '/skip'),
                             ('PUT', '/api/answers/ans-1'), ('POST', '/api/answers/ans-1/delete')):
            req = urllib.request.Request('http://127.0.0.1:%d%s' % (self.srv.server_address[1], path), method=method,
                                         data=b'{}' if method != 'GET' else None, headers={'Content-Type': 'application/json'})
            with self.assertRaises(urllib.error.HTTPError) as cm:
                urllib.request.urlopen(req)
            self.assertEqual(cm.exception.code, 401, (method, path))
            cm.exception.close()


class Page(unittest.TestCase):
    def test_the_panel_builds_text_with_textContent_only(self):
        src = (ROOT / 'web' / 'pick.js').read_text('utf-8')
        self.assertIn("id: 'fit-questions'", src)
        for bad in ('innerHTML', 'outerHTML', 'insertAdjacentHTML', 'document.write'):
            self.assertNotIn(bad, src)


if __name__ == '__main__':
    unittest.main()
