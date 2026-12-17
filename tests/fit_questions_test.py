"""Fit questions on a pick (UX R2 item F): a gap -> a question -> the person's answer -> a knowledge-base entry
(evidence, never printed by itself) -> "Make this a bullet" -> a confirmed resume bullet citing it. Synthetic profile only (tests/fixtures/senior-profile.json, invented). The provider is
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
from core import answer_bullets, fitq, postings, profile as profile_mod, tailor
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


def placed(d, aid, role='role-1', text=ANSWER):
    """A draft as saved before answers became evidence: the answer placed under its job word for word, cited."""
    d = tailor.Draft.from_dict(d.to_dict())
    next(r for r in d.roles if r['role_id'] == role)['bullets'].insert(0, {'text': text, 'cites': [aid], 'flagship': False})
    return d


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
            self.assertEqual(saved['roles'], PROFILE['roles'])
            # the answer is evidence: it never prints by itself, even on a draft that carried it from before
            d = tailor.build_draft(new, POSTING, REPLY)
            self.assertNotIn(ANSWER, tailor.render(placed(d, entry['id']), new, 'classic'))
            # "Make this a bullet": the answer's own words under its job; once confirmed it prints, cited
            prop = answer_bullets.draft(new, entry['id'])
            self.assertEqual((prop['text'], prop['target'], prop['by']), (ANSWER, 'role-1', 'answer'))
            bid, new = answer_bullets.confirm(new, entry['id'], prop['text'])
            r = dict(REPLY, bullets=REPLY['bullets'] + [{'text': ANSWER, 'cites': [bid]}])
            d = tailor.build_draft(new, POSTING, r)
            role1 = next(x for x in d.roles if x['role_id'] == 'role-1')['bullets']
            line = next(b for b in role1 if b['cites'] == [bid])
            self.assertEqual(line['text'], ANSWER)
            html = tailor.render(d, new, 'classic')
            self.assertIn('data-item="%s"' % bid, html)
            self.assertIn(ANSWER, html)
            self.assertNotIn(ANSWER, [x['text'] for x in tailor.report(d, new)['reworded']])   # the person's own wording
            # answered: not asked again
            self.assertNotIn(q['row_id'], [x['row_id'] for x in fitq.questions(new, POSTING, 'fixture:fq')])

    def test_later_tailoring_sees_the_bullet_never_the_answer(self):
        q = self.gap()
        entry, new = fitq.save_answer(PROFILE, POSTING, 'fixture:fq', q['row_id'], ANSWER, 'role-1', role_confirmed=True)
        self.assertNotIn(ANSWER, tailor.build_prompt(new, POSTING))
        # a model line citing the answer is refused: an answer is evidence only
        r = dict(REPLY, bullets=REPLY['bullets'] + [{'text': ANSWER, 'cites': [entry['id']]}])
        d = tailor.build_draft(new, POSTING, r)
        self.assertEqual([x['reason'] for x in d.rejected], [tailor.EVIDENCE_REASON])
        self.assertNotIn(entry['id'], [c[2]['id'] for c in tailor.fill_candidates(d, new)])
        # once confirmed, the bullet is offered like any other bullet of its job
        bid, new = answer_bullets.confirm(new, entry['id'], ANSWER)
        self.assertIn('[%s] BULLET: %s' % (bid, ANSWER), tailor.build_prompt(new, POSTING))
        d = tailor.build_draft(new, POSTING, REPLY)
        self.assertIn(bid, [c[2]['id'] for c in tailor.fill_candidates(d, new) if c[0] == 'bullet' and c[1] == 'role-1'])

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
        self.assertNotIn(entry['id'], [c[2]['id'] for c in tailor.fill_candidates(d, new) if c[0] == 'bullet'])
        self.assertEqual(answer_bullets.draft(new, entry['id'])['target'], '')
        with self.assertRaises(answer_bullets.BulletError):   # a bullet needs a job or project, chosen by the person
            answer_bullets.confirm(new, entry['id'], 'Led one FedRAMP Moderate audit.')

    def test_edit_and_delete_reach_the_drafts(self):
        q = self.gap()
        entry, new = fitq.save_answer(PROFILE, POSTING, 'fixture:fq', q['row_id'], ANSWER, 'role-1', role_confirmed=True)
        d = placed(tailor.build_draft(new, POSTING, REPLY), entry['id'])   # a draft saved before answers became evidence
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
        # the answer is evidence: the draft is not changed, and "Make this a bullet" is offered
        self.assertNotIn('draft', out)
        self.assertEqual((out['bullet']['text'], out['bullet']['target'], out['bullet']['by']), (ANSWER, 'role-1', 'answer'))
        st, d, _ = call(self.srv, '/api/drafts/%s' % self.pid)
        self.assertNotIn([aid], [b['cites'] for r in d['roles'] for b in r['bullets']])
        self.assertFalse(self.marker.exists())                     # no provider call
        st, v, _ = call(self.srv, '/api/answer-bullets')
        self.assertEqual((st, v['notice'], [w['id'] for w in v['waiting']]), (200, '1 answer can become bullets', [aid]))
        # confirm, see it in What was added and the answers list, undo it: the answer stays
        st, made, _ = call(self.srv, '/api/answers/%s/bullet' % aid, 'POST', {'text': ANSWER})
        self.assertEqual(st, 200, made)
        bid = made['bullet_id']
        self.assertEqual(([x['bullet_id'] for x in made['added']], made['notice']), ([bid], ''))
        self.assertEqual(next(a for a in made['answers'] if a['id'] == aid)['bullet_id'], bid)
        self.assertEqual(json.loads((self.data / 'profile.json').read_text('utf-8'))['roles'][0]['bullets'][-1]['answer'], aid)
        st, back, _ = call(self.srv, '/api/answer-bullets/%s/undo' % bid, 'POST', {})
        self.assertEqual((st, back['added'], [w['id'] for w in back['waiting']]), (200, [], [aid]))
        self.assertEqual(call(self.srv, '/api/answer-bullets/%s/undo' % bid, 'POST', {})[0], 404)
        self.assertFalse(self.marker.exists())
        # saved only in the data folder, private like the rest of it
        prof = self.data / 'profile.json'
        self.assertEqual(json.loads(prof.read_text('utf-8'))['answers'][-1]['text'], ANSWER)
        self.assertEqual(stat.S_IMODE(prof.stat().st_mode) & 0o077, 0)
        # edit and delete: the answer changes; the resume never carried it
        st, e, _ = call(self.srv, '/api/answers/%s' % aid, 'PUT', {'text': 'Ran 4 Cassandra clusters.', 'role': 'role-1', 'posting_id': self.pid})
        self.assertEqual(st, 200, e)
        st, d, _ = call(self.srv, '/api/drafts/%s' % self.pid)
        self.assertNotIn('Ran 4 Cassandra clusters.', [b['text'] for r in d['roles'] for b in r['bullets']])
        st, e, _ = call(self.srv, '/api/answers/%s/delete' % aid, 'POST', {})
        self.assertEqual((st, e['answers']), (200, []))
        st, d, _ = call(self.srv, '/api/drafts/%s' % self.pid)
        self.assertNotIn([aid], [b['cites'] for r in d['roles'] for b in r['bullets']])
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
                             ('PUT', '/api/answers/ans-1'), ('POST', '/api/answers/ans-1/delete'),
                             ('GET', '/api/answer-bullets'), ('POST', '/api/answers/ans-1/bullet-draft'),
                             ('POST', '/api/answers/ans-1/bullet'), ('POST', '/api/answer-bullets/role-1-b1/undo')):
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
