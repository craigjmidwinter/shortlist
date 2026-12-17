"""The follow-up on a thin answer (LAP L3): the shape check (core/answer_shape.py, plain code, no model) and its use in
all three question loops: the Fit check (core/fit.py), the questions on a pick and Common gaps (core/fitq.py).
Synthetic profiles and postings only; no provider is called and nothing is fetched."""
try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import copy
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / 'tests')]
from core import answer_shape as shape, fit, fitq, profile as profile_mod  # noqa: E402

ROBIN = json.loads((ROOT / 'fixtures' / 'robin-profile.json').read_text('utf-8'))
SENIOR = json.loads((ROOT / 'tests' / 'fixtures' / 'senior-profile.json').read_text('utf-8'))
COMPANY = ROBIN['roles'][0]['company']

FULL = 'Ran a payments queue at %s in 2021 for 40 merchants.' % COMPANY
NO_WHERE = 'Ran a payments queue in 2021 for 40 merchants.'
NO_WHEN = 'Ran a payments queue at %s for 40 merchants.' % COMPANY
NO_NUMBER = 'Ran a payments queue at %s in 2021.' % COMPANY


class Shape(unittest.TestCase):
    def test_each_missing_dimension_alone(self):
        self.assertEqual(shape.missing(FULL, ROBIN), [])
        self.assertEqual(shape.missing(NO_WHERE, ROBIN), ['where'])
        self.assertEqual(shape.missing(NO_WHEN, ROBIN), ['when'])
        self.assertEqual(shape.missing(NO_NUMBER, ROBIN), ['number'])
        self.assertEqual(shape.missing('Ran a payments queue.', ROBIN), ['where', 'when', 'number'])

    def test_what_counts_for_each_dimension(self):
        for where in ('at Northwind Example as lead engineer', 'for Contoso', 'with the Fabrikam team',
                      'on my %s work' % COMPANY):
            self.assertTrue(shape.has_where(where, ROBIN), where)
        for nowhere in ('in 2021', 'in March', 'for the reporting team', 'with two people'):
            self.assertFalse(shape.has_where(nowhere, ROBIN), nowhere)
        self.assertTrue(shape.has_where('Ran a queue.', ROBIN, place='role-1'))   # chosen in the form
        for when in ('in 2019', 'from 2019 to 2021', 'since 2020', 'I do this now', 'currently', 'two years ago',
                     'this year', "back in '19"):
            self.assertTrue(shape.has_when(when), when)
        for never in ('for 3 years', 'often', 'at Contoso'):
            self.assertFalse(shape.has_when(never), never)
        for num in ('40 merchants', '30%', '$2 million', 'two teams', 'a dozen services', 'cut it by half', '3 hours'):
            self.assertTrue(shape.has_number(num), num)
        for none in ('in 2021', 'many teams', 'at Contoso'):
            self.assertFalse(shape.has_number(none), none)

    def test_the_follow_up_names_only_what_is_missing(self):
        self.assertEqual(shape.follow_up([]), '')
        self.assertEqual(shape.follow_up(['where', 'when']), 'Which employer or project was that at, and roughly when?')
        self.assertEqual(shape.follow_up(['when']), 'Roughly which year?')
        self.assertEqual(shape.follow_up(['where']), 'Which employer or project was that at?')
        self.assertEqual(shape.follow_up(['number']),
                         'Is there a number you can put on it: how many, how big, how much faster?')
        both = shape.follow_up(['when', 'number'])
        self.assertTrue(both.startswith('Roughly which year?') and 'how many' in both)
        self.assertNotIn('employer', both)

    def test_the_reason_text(self):
        self.assertEqual(shape.reason(['when']), 'Asked because no timeframe was named.')
        self.assertEqual(shape.reason(['where']), 'Asked because no employer or project was named.')
        self.assertEqual(shape.reason(['number']), 'Asked because no number was given.')
        self.assertEqual(shape.reason(['where', 'when', 'number']), 'Asked because no employer or project was named, '
                         'no timeframe was named and no number was given.')
        self.assertEqual(shape.reason([]), '')

    def test_the_cap_of_two_rounds_and_both_exits(self):
        self.assertEqual(shape.settle(1, []), (shape.COMPLETE, False))
        self.assertEqual(shape.settle(1, ['when']), (shape.FOLLOWING_UP, True))
        self.assertEqual(shape.settle(2, ['when']), (shape.PARTIAL, False))   # never a third round
        self.assertEqual(shape.settle(2, []), (shape.COMPLETE, False))
        for round_ in (1, 2):
            self.assertEqual(shape.settle(round_, ['when'], shape.NEVER), (shape.DECLINED, False))
            self.assertEqual(shape.settle(round_, [], shape.ENOUGH), (shape.PARTIAL, False))
        self.assertEqual(shape.STATES, ('open', 'following up', 'complete', 'partial', 'declined'))

    def test_the_would_add_line(self):
        role = ROBIN['roles'][0]
        self.assertEqual(shape.would_add(ROBIN, 'Experience with Kubernetes', role['id']),
                         "Would add: a bullet under your %s role for 'Kubernetes'." % role['company'])
        self.assertEqual(shape.would_add(ROBIN, 'Strong Python skills', ''),
                         "Would add: a line in your knowledge base for 'Python'.")
        p = dict(ROBIN, projects=[{'id': 'p1', 'name': 'Demo', 'url': '', 'bullets': []}])
        self.assertIn('your Demo project', shape.would_add(p, 'Experience with Kubernetes', 'p1'))

    def test_the_words_are_only_joined_never_changed(self):
        self.assertEqual(shape.merge(' Ran a queue. ', 'In 2021.'), 'Ran a queue. In 2021.')
        self.assertEqual(shape.merge('Ran a queue.', ''), 'Ran a queue.')


class Data(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = mock.patch.dict(os.environ, {'JOBKIT_DATA': tmp.name})
        env.start()
        self.addCleanup(env.stop)


class FitCheckLoop(Data):
    POSTING = {'posting_id': 'p1', 'title': 'Engineer', 'company': 'Q Co',
               'description': 'Requirements\n- Experience with payments reporting\n- Experience with Rust services\n'}

    def setUp(self):
        super().setUp()
        self.prof = copy.deepcopy(ROBIN)

    def first(self):
        return fit.view(self.prof, self.POSTING)['questions'][0]

    def test_a_complete_answer_gets_no_follow_up(self):
        q = self.first()
        self.assertTrue(q['would_add'].startswith('Would add: '))
        self.assertEqual(q['exits'], {'never': 'I have never done that', 'enough': "That's all I have"})
        v = fit.answer(self.prof, self.POSTING, q['row_id'], 'yes', FULL)
        row = next(r for r in v['rows'] if r['id'] == q['row_id'])
        self.assertEqual((row['answer']['state'], row['answer']['evidence']), ('complete', FULL))
        self.assertNotIn(q['row_id'], [x['row_id'] for x in v['questions']])

    def test_one_missing_dimension_asks_only_for_it_and_the_follow_up_completes_it(self):
        q = self.first()
        v = fit.answer(self.prof, self.POSTING, q['row_id'], 'yes', NO_WHEN)
        f = next(x for x in v['questions'] if x['row_id'] == q['row_id'])
        self.assertEqual((f['state'], f['follow_up_question'], f['reason']),
                         ('following up', 'Roughly which year?', 'Asked because no timeframe was named.'))
        v = fit.answer(self.prof, self.POSTING, q['row_id'], 'yes', 'In 2021.')
        row = next(r for r in v['rows'] if r['id'] == q['row_id'])
        self.assertEqual((row['answer']['state'], row['answer']['evidence']), ('complete', NO_WHEN + ' In 2021.'))

    def test_both_exits_on_the_question_and_on_the_follow_up(self):
        q = self.first()
        v = fit.answer(self.prof, self.POSTING, q['row_id'], 'no')
        self.assertEqual(next(r for r in v['rows'] if r['id'] == q['row_id'])['answer']['state'], 'declined')
        q2 = v['questions'][0]
        fit.answer(self.prof, self.POSTING, q2['row_id'], 'yes', NO_NUMBER)
        v = fit.answer(self.prof, self.POSTING, q2['row_id'], 'enough')   # on the follow-up: keeps what was written
        row = next(r for r in v['rows'] if r['id'] == q2['row_id'])
        self.assertEqual((row['answer']['state'], row['answer']['evidence']), ('partial', NO_NUMBER))
        self.assertEqual(v['questions'], [])
        for rid in (q['row_id'], q2['row_id']):   # neither comes back
            with self.assertRaises(fit.FitError):
                fit.answer(self.prof, self.POSTING, rid, 'yes', FULL)
        self.assertEqual(fit.view(self.prof, self.POSTING)['questions'], [])

    def test_decline_is_listed_and_undo_reopens_it_once(self):
        q = self.first()
        v = fit.answer(self.prof, self.POSTING, q['row_id'], 'no')
        row = next(r for r in v['rows'] if r['id'] == q['row_id'])
        self.assertEqual((row['answer']['state'], row['answer']['undo']), ('declined', True))
        v = fit.undo(self.prof, self.POSTING, q['row_id'])
        self.assertIn(q['row_id'], [x['row_id'] for x in v['questions']])   # asked again, fresh
        self.assertIsNone(next(r for r in v['rows'] if r['id'] == q['row_id'])['answer'])
        v = fit.answer(self.prof, self.POSTING, q['row_id'], 'no')
        self.assertFalse(next(r for r in v['rows'] if r['id'] == q['row_id'])['answer']['undo'])   # once only
        with self.assertRaises(fit.FitError):
            fit.undo(self.prof, self.POSTING, q['row_id'])


class PickLoop(Data):
    DESC = 'Requirements\n- Experience running Cassandra clusters in production\n\nNice to have\n- Experience with FedRAMP compliance'
    POSTING = {'posting_id': 'fixture:a', 'id': 'fixture:a', 'company': 'Northwind Example', 'title': 'Engineer',
               'location': 'Springfield', 'description': DESC, 'source': 'fixture', 'url': '', 'posted': '2026-12-01'}
    PID = 'fixture:a'

    def setUp(self):
        super().setUp()
        profile_mod.save(SENIOR)

    def q(self, prof=SENIOR, word='Cassandra'):
        return next(x for x in fitq.questions(prof, self.POSTING, self.PID) if word in x['requirement'])

    def test_a_complete_answer_is_saved_at_once(self):
        q = self.q()
        self.assertIn('Would add: ', q['would_add'])
        entry, new = fitq.save_answer(SENIOR, self.POSTING, self.PID, q['row_id'], 'Ran 4 clusters in 2022.', 'role-1',
                                      role_confirmed=True)
        self.assertEqual((entry['state'], entry['text']), ('complete', 'Ran 4 clusters in 2022.'))
        self.assertEqual(profile_mod.validate(new), [])

    def test_a_preselected_job_left_untouched_is_not_where_and_the_follow_up_offers_it(self):
        q = self.q()
        self.assertEqual(q['role'], 'role-1')   # the app's guess
        entry, _ = fitq.save_answer(SENIOR, self.POSTING, self.PID, q['row_id'], 'Ran 4 clusters in 2022.', 'role-1')
        self.assertIsNone(entry)   # untouched, and the answer names no place: the follow-up fires
        f = self.q()
        label = shape.label(SENIOR, 'role-1')
        self.assertEqual((f['missing'], f['offer']), (['where'], {'id': 'role-1', 'label': label}))
        self.assertEqual(f['follow_up_question'], 'Was this at %s, or somewhere else?' % label)
        self.assertEqual(f['reason'], 'Asked because no employer or project was named.')
        # one click on "Yes, at <role>": confirmed, so complete, with the words as they were
        entry, new = fitq.save_answer(SENIOR, self.POSTING, self.PID, q['row_id'], '', 'role-1', role_confirmed=True)
        self.assertEqual((entry['state'], entry['text'], entry['role']), ('complete', 'Ran 4 clusters in 2022.', 'role-1'))

    def test_a_named_place_or_a_changed_selector_needs_no_follow_up(self):
        q = self.q()
        company = SENIOR['roles'][0]['company']
        entry, _ = fitq.save_answer(SENIOR, self.POSTING, self.PID, q['row_id'],
                                    'Ran 4 clusters at %s in 2022.' % company, 'role-1')   # the answer names it
        self.assertEqual(entry['state'], 'complete')
        other = next(r['id'] for r in SENIOR['roles'] if r['id'] != 'role-1')
        f = self.q(prof=profile_mod.load(), word='FedRAMP')
        entry, _ = fitq.save_answer(profile_mod.load(), self.POSTING, self.PID, f['row_id'], 'Led 2 audits in 2020.', other)
        self.assertEqual(entry['state'], 'complete')   # the selector was changed from the app's guess
        self.assertEqual(shape.place('role-1', 'role-1'), '')
        self.assertEqual(shape.place('role-1', 'role-1', True), 'role-1')
        self.assertEqual(shape.place('role-2', 'role-1'), 'role-2')

    def test_a_thin_answer_waits_for_one_follow_up_then_is_saved_with_it(self):
        q = self.q()
        entry, same = fitq.save_answer(SENIOR, self.POSTING, self.PID, q['row_id'], 'Ran some clusters.', 'role-1',
                                       role_confirmed=True)
        self.assertIsNone(entry)
        self.assertEqual(profile_mod.load(), SENIOR)   # nothing in the profile yet
        f = self.q()
        self.assertEqual((f['state'], f['missing'], f['so_far']), ('following up', ['when', 'number'], 'Ran some clusters.'))
        self.assertEqual(f['reason'], 'Asked because no timeframe was named and no number was given.')
        self.assertNotIn('employer', f['follow_up_question'])   # the job was confirmed in the form
        entry, new = fitq.save_answer(SENIOR, self.POSTING, self.PID, q['row_id'], 'Since 2020.', 'role-1',
                                      role_confirmed=True)
        self.assertEqual((entry['state'], entry['text']), ('partial', 'Ran some clusters. Since 2020.'))   # the cap
        self.assertNotIn(q['row_id'], [x['row_id'] for x in fitq.questions(new, self.POSTING, self.PID)])

    def test_both_exits(self):
        q = self.q()
        fitq.skip(SENIOR, self.POSTING, self.PID, q['row_id'], 'never')
        self.assertEqual(fitq.declined(SENIOR, self.POSTING, self.PID),
                         [{'row_id': q['row_id'], 'requirement': q['requirement'], 'state': 'declined', 'undo': True}])
        self.assertNotIn(q['row_id'], [x['row_id'] for x in fitq.questions(SENIOR, self.POSTING, self.PID)])
        f = self.q(word='FedRAMP')
        entry, _ = fitq.save_answer(SENIOR, self.POSTING, self.PID, f['row_id'], 'Helped with an audit.', '')
        self.assertIsNone(entry)   # following up
        entry, new = fitq.save_answer(SENIOR, self.POSTING, self.PID, f['row_id'], '', '', 'enough')
        self.assertEqual((entry['state'], entry['text']), ('partial', 'Helped with an audit.'))
        self.assertEqual(fitq.questions(new, self.POSTING, self.PID), [])
        with self.assertRaises(fitq.QuestionError):
            fitq.skip(SENIOR, self.POSTING, self.PID, f['row_id'], 'maybe')

    def test_decline_is_listed_and_undo_reopens_it_once(self):
        q = self.q()
        fitq.skip(SENIOR, self.POSTING, self.PID, q['row_id'], 'never')
        self.assertEqual([d['state'] for d in fitq.declined(SENIOR, self.POSTING, self.PID)], ['declined'])
        fitq.undo(SENIOR, self.POSTING, self.PID, q['row_id'])
        self.assertEqual(fitq.declined(SENIOR, self.POSTING, self.PID), [])
        self.assertIn(q['row_id'], [x['row_id'] for x in fitq.questions(SENIOR, self.POSTING, self.PID)])   # asked again
        fitq.skip(SENIOR, self.POSTING, self.PID, q['row_id'], 'never')
        self.assertFalse(fitq.declined(SENIOR, self.POSTING, self.PID)[0]['undo'])   # once only
        with self.assertRaises(fitq.QuestionError):
            fitq.undo(SENIOR, self.POSTING, self.PID, q['row_id'])


def job(i, needs):
    return dict(id=str(i), title='Developer', description='Requirements\n- ' + needs.replace('|', '\n- '))


class CommonGapsLoop(Data):
    def setUp(self):
        super().setUp()
        self.p = profile_mod.empty_profile()
        self.p['projects'] = [dict(id='p1', name='Demo', url='', bullets=[])]
        self.jobs = [job(1, 'Kafka|Docker'), job(2, 'Kafka|Docker'), job(3, 'Kafka')]
        profile_mod.save(self.p)

    def ask(self, **kw):
        return fitq.common(self.p, self.jobs, dict(kw, id='kafka', target='p1'))

    def test_the_question_says_what_it_would_add(self):
        q = fitq.common(self.p, self.jobs, {})['question']
        self.assertEqual((q['id'], q['state'], q['follow_up']), ('kafka', 'open', False))
        self.assertEqual(q['would_add'], "Would add: a line in your knowledge base for 'Kafka'.")

    def test_complete_answers_need_no_follow_up(self):
        out = self.ask(action='yes', text='Ran Kafka streams in 2023 for 6 services.')
        self.assertNotIn('follow_up', out)
        saved = profile_mod.load()['answers'][0]   # an answer, tied to the project: evidence, not a printed line
        self.assertEqual((saved['text'], saved['project'], saved['role']), ('Ran Kafka streams in 2023 for 6 services.', 'p1', ''))
        self.assertEqual(profile_mod.load()['projects'][0]['bullets'], [])
        self.assertEqual(fit._load()['_common_state'], {'kafka': 'complete'})

    def test_a_thin_answer_gets_one_follow_up_then_is_saved_with_it(self):
        out = self.ask(action='yes', text='Ran Kafka streams.')
        self.assertEqual(out['follow_up']['missing'], ['when', 'number'])
        self.assertEqual(out['follow_up']['reason'], 'Asked because no timeframe was named and no number was given.')
        self.assertEqual(profile_mod.load(), self.p)   # nothing saved yet
        again = fitq.common(self.p, self.jobs, {})['question']
        self.assertEqual((again['id'], again['state'], again['so_far']), ('kafka', 'following up', 'Ran Kafka streams.'))
        out = self.ask(action='yes', text='In 2022.')
        self.assertNotIn('follow_up', out)
        self.assertEqual(profile_mod.load()['answers'][0]['text'], 'Ran Kafka streams. In 2022.')
        self.assertEqual(fit._load()['_common_state'], {'kafka': 'partial'})   # the number never came: the cap
        self.assertEqual(fitq.common(profile_mod.load(), self.jobs, {})['question']['id'], 'docker')

    def test_a_preselected_target_left_untouched_is_not_where(self):
        p = dict(self.p, roles=[dict(id='role-1', title='Engineer', company='Example Corp', location='', start='2020',
                                     end='', bullets=[])])
        profile_mod.save(p)
        q = fitq.common(p, self.jobs, {})['question']
        self.assertEqual(q['target'], 'role-1')   # preselected: the app's guess
        out = fitq.common(p, self.jobs, dict(action='yes', id='kafka', target='role-1', text='Ran 6 streams in 2023.'))
        self.assertEqual(out['follow_up']['missing'], ['where'])   # untouched and no place named: the follow-up fires
        self.assertEqual(out['follow_up']['follow_up_question'], 'Was this at Engineer at Example Corp, or somewhere else?')
        self.assertEqual(out['follow_up']['offer'], {'id': 'role-1', 'label': 'Engineer at Example Corp'})
        out = fitq.common(p, self.jobs, dict(action='yes', id='kafka', target='role-1', target_confirmed=True, text=''))
        self.assertNotIn('follow_up', out)   # one click on yes: complete
        saved = profile_mod.load()['answers'][0]
        self.assertEqual((saved['text'], saved['role'], saved['state']), ('Ran 6 streams in 2023.', 'role-1', 'complete'))
        out = fitq.common(saved and profile_mod.load(), self.jobs,
                          dict(action='yes', id='docker', target='role-1', text='Packaged 9 services at Example Corp in 2022.'))
        self.assertNotIn('follow_up', out)   # the answer names the place

    def test_a_changed_target_counts_as_where(self):
        p = dict(self.p, roles=[dict(id='role-1', title='Engineer', company='Example Corp', location='', start='2020',
                                     end='', bullets=[]),
                                dict(id='role-2', title='Analyst', company='Sample Labs', location='', start='2016',
                                     end='2019', bullets=[])])
        profile_mod.save(p)
        q = fitq.common(p, self.jobs, {})['question']
        self.assertEqual(q['target'], 'role-1')   # the app's guess
        # the person changed the selector to another job: that is where, though the words name no place
        out = fitq.common(p, self.jobs, dict(action='yes', id='kafka', target='role-2', text='Ran 6 streams in 2018.'))
        self.assertNotIn('follow_up', out)
        saved = profile_mod.load()['answers'][0]
        self.assertEqual((saved['text'], saved['role'], saved['state']), ('Ran 6 streams in 2018.', 'role-2', 'complete'))
        self.assertEqual(shape.place('role-2', q['target']), 'role-2')

    def test_decline_is_listed_and_undo_reopens_it_once(self):
        fitq.common(self.p, self.jobs, dict(action='no', id='kafka'))
        view = fitq.common(self.p, self.jobs, {})
        self.assertEqual(view['declined'], [{'id': 'kafka', 'requirement': 'Kafka', 'state': 'declined', 'undo': True}])
        self.assertEqual(view['question']['id'], 'docker')
        out = fitq.common(self.p, self.jobs, dict(action='undo', id='kafka'))
        self.assertEqual(out['declined'], [])
        self.assertEqual(fitq.common(self.p, self.jobs, {})['question']['id'], 'kafka')   # asked again
        fitq.common(self.p, self.jobs, dict(action='no', id='kafka'))
        self.assertFalse(fitq.common(self.p, self.jobs, {})['declined'][0]['undo'])   # once only
        with self.assertRaises(fitq.QuestionError):
            fitq.common(self.p, self.jobs, dict(action='undo', id='kafka'))

    def test_both_exits(self):
        fitq.common(self.p, self.jobs, dict(action='no', id='kafka'))   # "I have never done that"
        self.assertEqual(fit._load()['_common_state'], {'kafka': 'declined'})
        q = fitq.common(self.p, self.jobs, {})['question']
        self.assertEqual(q['id'], 'docker')
        fitq.common(self.p, self.jobs, dict(action='yes', id='docker', target='p1', text='Packaged services.'))
        fitq.common(self.p, self.jobs, dict(action='enough', id='docker', target='p1', text=''))
        self.assertEqual(profile_mod.load()['answers'][0]['text'], 'Packaged services.')
        self.assertEqual(fit._load()['_common_state'], {'kafka': 'declined', 'docker': 'partial'})
        self.assertIsNone(fitq.common(profile_mod.load(), self.jobs, {})['question'])


if __name__ == '__main__':
    unittest.main()
