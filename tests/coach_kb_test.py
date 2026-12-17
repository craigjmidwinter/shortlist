"""Interview practice feeds the knowledge base (core/coach_kb.py): "Save to my knowledge base" keeps only the person's
own words (a practice answer or a debrief note), after the deny list, a similar-answer offer and the shape check, as
an answer with source "coach" that is evidence and prints only as a bullet the person confirms. No model in the save
path; the coach's provider is a stub. Synthetic fixtures only (Robin Example, Example Corp, Sample Labs).
"""
try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import copy
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))
from core import answer_bullets as ab, coach, coach_kb, fit, interviews, match, modules, profile as profile_mod  # noqa: E402
from core import render_resume, tailor  # noqa: E402
from tests.coach_test import Base, FakeProvider, SeqProvider  # noqa: E402

SENIOR = json.loads((ROOT / 'tests' / 'fixtures' / 'senior-profile.json').read_text('utf-8'))
REPLY = json.loads((ROOT / 'tests' / 'fixtures' / 'senior-reply.json').read_text('utf-8'))
POSTING = {'posting_id': 'fixture:coach', 'company': 'Northwind Example', 'title': 'Principal Platform Engineer',
           'description': 'Requirements\n- Strong Python\n'}
SAID = 'Built a token bucket limiter for 40 API keys at Sample Labs in 2021.'
THIN = 'Built a rate limiter with a shared store.'
FOLLOW = {'follow_up': 'How do you share the counters across gateways?'}


class Data(Base):
    def setUp(self):
        super().setUp()
        self.turn_on()
        profile_mod.save(copy.deepcopy(SENIOR))
        self.sid = coach.new_session(self.pid, {}, FakeProvider())['id']

    def practise(self, answer, qid='q1'):
        run = coach.start_practice(self.sid, {'qid': qid})
        coach.practice_answer(self.sid, run['id'], {'answer': answer}, SeqProvider(FOLLOW))
        return run['id']

    def act(self, **body):
        return coach_kb.act(profile_mod.load(), self.sid, body)

    def save(self, run_id, turn=0, **kw):
        return self.act(**dict({'action': 'save', 'kind': 'practice', 'run_id': run_id, 'turn': turn}, **kw))


class Save(Data):
    def test_a_practice_answer_with_a_number_and_a_place_becomes_a_coach_answer(self):
        run = self.practise(SAID)
        reply, entry, prof = self.save(run, target='role-2', target_confirmed=True)
        self.assertNotIn('similar', reply)
        self.assertEqual({k: entry[k] for k in ('text', 'source', 'role', 'state', 'coach_session', 'coach_question', 'coach_from')},
                         {'text': SAID, 'source': 'coach', 'role': 'role-2', 'state': 'complete', 'coach_session': self.sid,
                          'coach_question': 'q1', 'coach_from': 'practice'})
        self.assertEqual(entry['question'], 'How would you design a rate limiter for a public API?')
        self.assertNotIn('posting_id', entry)
        saved = profile_mod.load()
        self.assertIn(entry, saved['answers'])
        self.assertEqual(profile_mod.validate(saved), [])
        self.assertIn(entry['id'], [i for i, kind, _t, _p in match._items(saved) if kind == 'answer'])   # evidence
        self.assertIn(entry['id'], [a['id'] for a in ab.waiting(saved)])                              # can become a bullet
        # the export prints 0 lines from it until a bullet is confirmed; then exactly 1, cited
        from server import app
        printed = json.dumps(app._checked_resume(prof, POSTING, tailor.build_draft(prof, POSTING, REPLY)))
        self.assertNotIn(SAID, printed)
        self.assertNotIn(SAID, render_resume.render_html(prof))
        bid, prof = ab.confirm(prof, entry['id'], SAID)
        reply_ = dict(REPLY, bullets=REPLY['bullets'] + [{'text': SAID, 'cites': [bid]}])
        html = render_resume.render_html(app._checked_resume(prof, POSTING, tailor.build_draft(prof, POSTING, reply_)))
        made = [b for e in prof['roles'] for b in e['bullets'] if b.get('answer')]
        self.assertEqual([(b['id'], b['answer']) for b in made], [(bid, entry['id'])])
        self.assertEqual(html.count('data-item="%s"' % bid), 1)
        self.assertEqual(html.count(SAID), 1)
        # undo, as for any answer: the bullet goes, the answer stays
        prof = ab.undo(prof, bid)
        self.assertIn(entry['id'], [a['id'] for a in prof['answers']])
        st = coach_kb.status(prof, self.sid)
        self.assertEqual(st['items'], {'practice:%s:%s:0' % (self.sid, run): {'answer_id': entry['id']}})
        with self.assertRaises(coach_kb.CoachKbError) as c:
            self.save(run)
        self.assertEqual(c.exception.code, 409)

    def test_the_words_come_from_the_session_never_from_the_request(self):
        run = self.practise(SAID)
        _r, entry, _p = self.save(run, target='role-2', target_confirmed=True, text='Led 900 engineers at Example Corp in 2020.')
        self.assertEqual(entry['text'], SAID)

    def test_the_coachs_own_answer_and_questions_cannot_be_saved(self):
        run = self.practise(SAID)
        for body in ({'kind': 'study', 'qid': 'q1'}, {'kind': 'generated', 'qid': 'q1'}, {'kind': 'feedback', 'run_id': run},
                     {'kind': 'practice', 'run_id': run, 'turn': 1},        # the follow-up question the coach asked
                     {'kind': 'practice', 'run_id': run, 'turn': '0'}, {'kind': 'practice', 'run_id': run, 'turn': 9}):
            with self.assertRaises(coach_kb.CoachKbError) as c:
                self.act(action='save', **body)
            self.assertEqual(c.exception.code, 422, body)
        self.assertEqual(profile_mod.load().get('answers') or [], [])

    def test_a_thin_answer_gets_the_one_follow_up_and_thats_all_i_have_saves_it_as_it_is(self):
        run = self.practise(THIN)
        reply, entry, _p = self.save(run)
        self.assertIsNone(entry)
        f = reply['follow_up']
        self.assertEqual((f['follow_up'], sorted(f['missing'])), (True, ['number', 'when', 'where']))
        self.assertTrue(f['reason'])
        self.assertEqual(profile_mod.load().get('answers') or [], [])
        st = coach_kb.status(profile_mod.load(), self.sid)
        self.assertEqual(list(st['pending']), ['practice:%s:%s:0' % (self.sid, run)])
        reply, entry, _p = self.save(run, action='enough')
        self.assertEqual((entry['text'], entry['state']), (THIN, 'partial'))

    def test_the_follow_up_adds_the_persons_words_and_never_asks_a_third_time(self):
        run = self.practise(THIN)
        self.save(run)
        reply, entry, _p = self.save(run, text='At Sample Labs in 2021.')
        self.assertEqual(entry['text'], THIN + ' At Sample Labs in 2021.')
        self.assertEqual(entry['state'], 'partial')          # still no number after the one follow-up

    def test_i_have_never_done_that_saves_nothing(self):
        run = self.practise(THIN)
        self.save(run)
        reply, entry, _p = self.save(run, action='never')
        self.assertIsNone(entry)
        self.assertEqual(profile_mod.load().get('answers') or [], [])
        self.assertEqual(coach_kb.status(profile_mod.load(), self.sid)['pending'], {})

    def test_a_similar_answer_is_offered_and_link_to_that_one_stores_no_second_answer(self):
        p = profile_mod.load()
        p['answers'] = [{'id': 'ans-1', 'question': 'q', 'text': 'Ran a token bucket limiter at Sample Labs for 3 years.',
                         'role': 'role-2', 'requirement': '', 'source': 'you', 'added': '2026-12-01', 'state': 'complete'}]
        profile_mod.save(p)
        run = self.practise(SAID)
        reply, entry, _p = self.save(run, target='role-2', target_confirmed=True)
        self.assertIsNone(entry)
        self.assertEqual([(m['answer_id'], m['answer']) for m in reply['similar']],
                         [('ans-1', 'Ran a token bucket limiter at Sample Labs for 3 years.')])
        reply, entry, _p = self.save(run, action='link', answer_id='ans-1')
        self.assertEqual((reply['linked'], entry), ('ans-1', None))
        self.assertEqual([a['id'] for a in profile_mod.load()['answers']], ['ans-1'])
        self.assertEqual(coach_kb.status(profile_mod.load(), self.sid)['items'],
                         {'practice:%s:%s:0' % (self.sid, run): {'answer_id': 'ans-1', 'linked': True}})

    def test_save_as_new_goes_on_past_the_offer(self):
        p = profile_mod.load()
        p['answers'] = [{'id': 'ans-1', 'question': 'q', 'text': 'Ran a token bucket limiter at Sample Labs for 3 years.',
                         'role': 'role-2', 'requirement': '', 'source': 'you', 'added': '2026-12-01', 'state': 'complete'}]
        profile_mod.save(p)
        run = self.practise(SAID)
        _r, entry, _p = self.save(run, action='new', target='role-2', target_confirmed=True)
        self.assertEqual([a['id'] for a in profile_mod.load()['answers']], ['ans-1', entry['id']])
        with self.assertRaises(coach_kb.CoachKbError):   # only an answer that was offered can be linked
            run2 = self.practise('Painted 12 murals in Springfield in 2018.', 'q2')
            self.save(run2, action='link', answer_id='ans-1')

    def test_a_deny_list_match_is_refused(self):
        p = profile_mod.load()
        p['deny'] = ['token bucket']
        profile_mod.save(p)
        run = self.practise(SAID)
        with self.assertRaises(coach_kb.CoachKbError) as c:
            self.save(run, target='role-2', target_confirmed=True)
        self.assertEqual(str(c.exception), 'That answer matches a phrase on your "Not true of me" list: token bucket.')
        self.assertEqual(profile_mod.load().get('answers') or [], [])

    def test_deleting_the_session_keeps_the_answer_and_blanks_the_label(self):
        from server import app
        run = self.practise(SAID)
        _r, entry, _p = self.save(run, target='role-2', target_confirmed=True)
        row = next(a for a in app._answers_list(profile_mod.load()) if a['id'] == entry['id'])
        self.assertEqual((row['from_label'], row['session_label']), ('from interview practice', 'Platform Engineer at Example Corp'))
        coach.delete_session(self.sid)
        self.assertIn(entry, profile_mod.load()['answers'])
        row = next(a for a in app._answers_list(profile_mod.load()) if a['id'] == entry['id'])
        self.assertEqual((row['from_label'], row['session_label']), ('from interview practice', ''))
        self.assertEqual(coach_kb.answer_label(entry), 'from interview practice')

    def test_nothing_is_saved_without_the_click(self):
        run = coach.start_practice(self.sid, {'qid': 'q1'})
        coach.practice_answer(self.sid, run['id'], {'answer': SAID}, SeqProvider(FOLLOW))
        coach.finish_practice(self.sid, run['id'], SeqProvider({'feedback': 'You named the bucket.', 'debrief': 'Name the store.',
                                                               'concepts': []}))
        self.assertEqual(profile_mod.load().get('answers') or [], [])
        self.assertEqual(fit._load().get('_coach_kb') or {}, {})

    def test_a_debrief_note_can_be_saved(self):
        rid = interviews.add_round(self.pid, {'kind': 'technical', 'scheduled_on': '2026-12-01',
                                              'debrief': 'Walked them through the 40-key limiter I built at Sample Labs in 2021.'})['round']['id']
        sid = coach.new_session(self.pid, {'round_id': rid}, FakeProvider())['id']
        st = coach_kb.status(profile_mod.load(), sid)
        self.assertEqual(st['debrief']['key'], 'debrief:%s:%s' % (sid, rid))
        reply, entry, _p = coach_kb.act(profile_mod.load(), sid, {'action': 'save', 'kind': 'debrief', 'qid': 'q1',
                                                                  'target': 'role-2', 'target_confirmed': True})
        self.assertEqual((entry['coach_from'], entry['coach_session'], entry['source']), ('debrief', sid, 'coach'))
        self.assertTrue(entry['question'].startswith('Debrief note for the technical round'))
        with self.assertRaises(coach_kb.CoachKbError) as c:   # a session with no round has no debrief note
            coach_kb.act(profile_mod.load(), self.sid, {'action': 'save', 'kind': 'debrief', 'qid': 'q1'})
        self.assertEqual(c.exception.code, 404)

    def test_the_module_off_refuses(self):
        run = self.practise(SAID)
        modules.disable(coach.MODULE)
        with self.assertRaises(modules.ModuleOff):
            self.save(run)


class Routes(Data):
    def setUp(self):
        super().setUp()
        from server_tailor_test import serve
        self.srv = serve()
        self.addCleanup(self.srv.shutdown)

    def test_save_through_the_route_after_the_token_gate(self):
        from server_tailor_test import call
        from tests.track_api_test import call as call_base
        run = self.practise(SAID)
        url = '/api/coach/sessions/%s/kb' % self.sid
        base = 'http://127.0.0.1:%d' % self.srv.server_address[1]
        st, _b = call_base(base, url, 'POST', {'action': 'save', 'kind': 'practice', 'run_id': run, 'turn': 0}, token=False)
        self.assertIn(st, (401, 403))
        st, out, _ = call(self.srv, url, 'POST', {'action': 'save', 'kind': 'study', 'qid': 'q1'})   # the coach's own answer
        self.assertEqual(st, 422)
        st, out, _ = call(self.srv, url, 'POST', {'action': 'save', 'kind': 'practice', 'run_id': run, 'turn': 0,
                                                  'target': 'role-2', 'target_confirmed': True})
        self.assertEqual((st, out['saved']['source']), (200, 'coach'))
        st, page, _ = call(self.srv, '/api/coach/sessions/%s/practice/q1' % self.sid)
        self.assertEqual(page['practice']['kb']['items'], {'practice:%s:%s:0' % (self.sid, run): {'answer_id': out['saved']['id']}})

    def test_the_ui_keeps_the_button_off_the_coachs_text_and_uses_text_content(self):
        js = (ROOT / 'web' / 'coach.js').read_text('utf-8')
        start, end = js.index('function kbBox'), js.index('function runSummary')
        self.assertNotIn('innerHTML', js[start:end])
        self.assertIn("'Save to my knowledge base'", js[start:end])
        self.assertEqual(js.count('kbBox('), 3)   # the box itself, a practice answer, the debrief note: nothing else
        self.assertIn("if (t.answer && pg && pg.kb) kids.push(kbBox(pg, { kind: 'practice'", js)
        self.assertIn("kbBox(pg, { kind: 'debrief', qid: q.id }, deb.key)", js)


if __name__ == '__main__':
    unittest.main()
