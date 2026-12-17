"""Similar questions (core/similar.py, core/fitq.py): a question already answered or declined does not come back as
new. The rule is word overlap in plain code: no model, no embeddings, nothing fetched. Synthetic fixtures only
(tests/fixtures/senior-profile.json and the invented postings below).
"""
try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import copy
import json
import os
import socket
import sys
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))
from core import fit, fitq, kb_questions as kb, match, postings, profile as profile_mod, similar  # noqa: E402
from sources.base import Posting  # noqa: E402

SENIOR = json.loads((ROOT / 'tests' / 'fixtures' / 'senior-profile.json').read_text('utf-8'))

TIDAL_1 = 'Calibrating tidal turbine telemetry sensors for offshore arrays'
TIDAL_2 = 'Tidal turbine telemetry sensor calibration on offshore arrays'          # the same ask, reworded
GLACIER_1 = 'Surveying glacier crevasse fields with drone photogrammetry'
GLACIER_2 = 'Drone photogrammetry surveys of glacier crevasse fields'
LEDGER = 'Experience building ledger reconciliation systems for the finance team'
GREENHOUSE = 'Experience building greenhouse irrigation systems for the growing team'   # shares only shell words
P1 = 'Requirements\n- %s\n- %s\n- %s\n' % (TIDAL_1, GLACIER_1, LEDGER)
P2 = 'Requirements\n- %s\n- %s\n- %s\n' % (TIDAL_2, GLACIER_2, GREENHOUSE)
# the person's own words: they share no more than one word with the requirement, so only a link makes them evidence
TIDAL_ANSWER = 'Kept 40 offshore units reporting cleanly at Example Corp in 2021. Nobody had to climb out.'
LEDGER_ANSWER = 'Matched 3 million entries a month at Example Corp in 2020.'


def toks(text):
    return similar.tokens('', text)


class Tokens(unittest.TestCase):
    def test_stems(self):
        self.assertEqual(toks('technologies processes deploying migrated clusters analysis'),
                         {'technology', 'process', 'deploy', 'migrat', 'cluster', 'analysis'})
        self.assertEqual(similar.stem('runs'), 'run')        # short words keep their length limits
        self.assertEqual(similar.stem('sing'), 'sing')
        self.assertEqual(similar.stem('bed'), 'bed')

    def test_stop_and_shell_lists(self):
        self.assertEqual(toks('the and with which would'), set())                                  # stop
        self.assertEqual(toks('Proven experience with systems your team built in this role'), set())  # shell
        self.assertEqual(toks('Requirement: strong skills and knowledge'), set())

    def test_four_character_floor(self):
        self.assertEqual(toks('AWS and GCP on k8s, Go'), set())
        self.assertEqual(toks('Rust gRPC'), {'rust', 'grpc'})

    def test_the_trailing_citation_is_stripped(self):
        self.assertEqual(toks('Kubernetes operators (line 12)'), {'kubernete', 'operator'})
        self.assertEqual(toks('Kubernetes operators [3]'), toks('Kubernetes operators'))
        self.assertEqual(toks('Kubernetes operators (posting P1, line 3).'), toks('Kubernetes operators'))
        self.assertEqual(similar.strip_citation('Python (3 years) [2]'), 'Python')
        self.assertEqual(toks('Python (Django)'), {'python', 'django'})                 # not a citation: kept

    def test_question_text_plus_requirement_and_no_follow_up(self):
        row = {'requirement': TIDAL_1, 'status': 'absent'}
        self.assertEqual(similar.tokens(fitq.question_text(row), TIDAL_1), toks(TIDAL_1))

    def test_every_question_template_alone_has_no_tokens(self):
        # the app's own templates are shell: two questions never match on the words they all share
        for st in ('absent', 'plausible', 'partial'):
            self.assertEqual(similar.tokens(fitq.question_text({'requirement': '', 'status': st})), set(), st)
        for k, q in kb.QUESTIONS.items():
            self.assertEqual(similar.tokens(q % ''), set(), k)
        self.assertEqual(similar.tokens(kb.OTHER_QUESTION), set())
        self.assertEqual(similar.tokens('Have you done this? '), set())


class Floors(unittest.TestCase):
    def test_both_floors(self):
        self.assertTrue(similar.passes(3, 0.30))
        self.assertFalse(similar.passes(2, 0.50))
        self.assertFalse(similar.passes(3, 0.29))

    def test_on_token_sets(self):
        small = {'a%03d' % i for i in range(10)}
        self.assertEqual(similar.overlap(small, set(list(sorted(small))[:3]) | {'zz%d' % i for i in range(20)}), (3, 0.3))
        self.assertTrue(similar.similar(small, set(list(sorted(small))[:3]) | {'zz%d' % i for i in range(20)}))
        self.assertFalse(similar.similar({'aaaa', 'bbbb', 'cccc', 'dddd'}, {'aaaa', 'bbbb', 'eeee', 'ffff'}))   # 2 at 0.50
        eleven = small | {'a999'}
        self.assertFalse(similar.similar(eleven, set(list(sorted(small))[:3]) | {'zz%d' % i for i in range(20)}))  # 3 at 0.27

    def test_overlap_coefficient_not_jaccard(self):
        # a question quoting a long posting line still matches a short one asking the same thing
        long_ = toks('Design streaming pipelines that score payment fraud signals for card issuers across seven '
                     'European markets, with replay tooling and audit trails')
        short = toks('Payment fraud scoring pipelines on streaming data')
        n, c = similar.overlap(long_, short)
        self.assertTrue(similar.similar(long_, short))
        self.assertLess(n / len(long_ | short), similar.SIMILAR_AT)   # Jaccard would miss it


class Calibration(unittest.TestCase):
    def test_invented_pairs_at_036_and_033_match(self):
        a = toks('Payment fraud pipelines on streaming ledgers with quarterly audits, merchant onboarding and chargeback disputes')
        b = toks('Streaming payment fraud pipelines for grocery loyalty coupons, kiosk firmware, parcel lockers, vending '
                 'telemetry and freezer alarms')
        self.assertEqual((similar.overlap(a, b)[0], round(similar.overlap(a, b)[1], 2)), (4, 0.36))
        self.assertTrue(similar.similar(a, b))
        a = toks('Robot fleet route planning for warehouse aisles, battery swaps and conveyor jams')
        b = toks('Warehouse robot fleets for garden centres: greenhouse misting, seed trays, compost bins, pallet labels '
                 'and frost alerts')
        self.assertEqual((similar.overlap(a, b)[0], round(similar.overlap(a, b)[1], 2)), (3, 0.33))
        self.assertTrue(similar.similar(a, b))

    def test_a_pair_sharing_only_shell_words_does_not(self):
        self.assertFalse(similar.similar(toks(LEDGER), toks(GREENHOUSE)))
        self.assertEqual(toks(LEDGER) & toks(GREENHOUSE), set())


class ShellSuperset(unittest.TestCase):
    """The shell list holds the generic job-posting words, among them the job-search panel's shell words listed below. The pairs
    below are invented for this test; none comes from the panel."""
    def test_the_generic_posting_words_are_shell(self):
        for w in ('engineer', 'engineering', 'business', 'entry', 'cover', 'clause', 'first', 'position', 'opportunity',
                  'responsibilities', 'qualifications', 'applicant', 'senior', 'junior', 'level', 'job'):
            self.assertIn(w, similar.SHELL, w)
            self.assertEqual(toks(w), set(), w)

    # the job-search panel's 53 shell words, kept here so the list cannot drift (generic English words only); every
    # one must yield no token in Shortlist
    PANEL_SHELL = ('engineer engineering business entry cover clause first actually fifth fourth give given include '
                   'involve involved item line name people person platform resume roughly said second section sixth '
                   'someone thing third title yourself '
                   'experience team role built system requirement work '
                   'build bullet company covered including named need organization position posting responsibility '
                   'responsible say tell').split()
    # other generic posting words, not the panel's, that must say nothing either
    GENERIC = ('ability demonstrated familiarity knowledge plus preferred proven relevant skills solid strong '
               'understanding using years').split()

    def test_generic_posting_words_yield_no_token(self):
        self.assertEqual(len(self.GENERIC), 14)
        self.assertEqual([w for w in self.GENERIC if toks(w) or toks(w.capitalize() + ' ' + w.upper())], [])
        self.assertEqual(set(self.GENERIC) & set(self.PANEL_SHELL), set())

    def test_every_panel_shell_word_yields_no_token(self):
        self.assertEqual(len(self.PANEL_SHELL), 53)
        self.assertEqual(len(set(self.PANEL_SHELL)), 53)
        self.assertEqual([w for w in self.PANEL_SHELL if toks(w) or similar.tokens(w)], [])
        self.assertEqual([w for w in self.PANEL_SHELL if toks(w.capitalize() + ' ' + w.upper())], [])

    def test_these_25_generic_words_are_shell(self):
        words = ('actually fifth fourth give given include involve involved item line name people person platform resume '
                 'roughly said second section sixth someone thing third title yourself').split()
        self.assertEqual(len(words), 25)
        for w in words:
            self.assertIn(w, similar.SHELL, w)
            self.assertEqual(toks(w), set(), w)
        for w in ('gives', 'giving', 'includes', 'involving', 'items', 'lines', 'names', 'platforms', 'sections', 'titles'):
            self.assertEqual(toks(w), set(), w)   # their other forms say nothing either

    def test_invented_pairs_at_036_033_and_029(self):
        def score(a, b):
            n, c = similar.overlap(toks(a), toks(b))
            return n, round(c, 2), similar.similar(toks(a), toks(b))
        self.assertEqual(score('First engineer for business entry: oven dough, flour inventory, bakery couriers, croissant '
                               'lamination, butter blocks and sourdough',
                               'Senior engineering job: oven dough and flour inventory for a candle workshop, soap moulds, '
                               'wax melting, wick trimming and scent blending'), (4, 0.36, True))
        self.assertEqual(score('Cover clause review for marina berth bookings, tide tables and dinghy rentals with harbour fees',
                               'Business position on marina berths and tide gauges for lighthouse tours, ferry tickets, seal '
                               'watching, kayak hire and fishing permits'), (3, 0.33, True))
        self.assertEqual(score('Entry level engineer for orchard irrigation: apple grading, cider pressing, pear storage, frost '
                               'fans, beehive leasing, cherry netting and plum drying',
                               'Orchard irrigation with apple and cider work, plus quince jelly, walnut shelling, hazel '
                               'coppicing, damson gin, medlar curing, sloe picking and fig wasps'), (4, 0.29, False))

    def test_a_pair_sharing_only_the_new_shell_words_does_not_match(self):
        a, b = toks('First engineer for business entry with a cover clause'), toks('Senior engineering position, first job, entry level business role')
        self.assertEqual((a, b), (set(), set()))
        self.assertFalse(similar.similar(toks('First engineer for business entry: ledger reconciliation'),
                                         toks('First engineering business entry: greenhouse irrigation')))


class Postings(unittest.TestCase):
    """Fixture postings P1 and P2, with one requirement reworded, and one declined, between them."""
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = mock.patch.dict(os.environ, {'JOBKIT_DATA': tmp.name})
        env.start()
        self.addCleanup(env.stop)
        profile_mod.save(copy.deepcopy(SENIOR))
        self.p1 = self.store('a1', 'Marine Telemetry Engineer', P1)
        self.p2 = self.store('a2', 'Offshore Data Engineer', P2)

    def store(self, ext, title, desc):
        sp, _ = postings.add(Posting('paste', ext, 'Example Corp', title, '', 'Springfield', desc, '2026-12-01'), 'paste')
        return dict(asdict(sp), posting_id=sp.id)

    def prof(self):
        return profile_mod.load()

    def row(self, posting, req):
        return next(r for r in fit.rows_for(self.prof(), posting) if r['requirement'] == req)

    def answer(self, posting, req, text):
        entry, _new = fitq.save_answer(self.prof(), posting, posting['id'], self.row(posting, req)['id'], text, 'role-1',
                                       role_confirmed=True)
        self.assertIsNotNone(entry)
        return entry

    def asked(self, posting):
        return [q['requirement'] for q in fitq.questions(self.prof(), posting, posting['id'])]

    def test_the_fixture_requirements_are_all_gaps_at_first(self):
        self.assertEqual(sorted(self.asked(self.p1)), sorted([TIDAL_1, GLACIER_1, LEDGER]))
        self.assertEqual(sorted(self.asked(self.p2)), sorted([TIDAL_2, GLACIER_2, GREENHOUSE]))

    def test_answered_on_p1_shows_as_answered_before_on_p2_and_use_links_it(self):
        entry = self.answer(self.p1, TIDAL_1, TIDAL_ANSWER)
        v = fitq.view(self.prof(), self.p2, self.p2['id'])
        self.assertNotIn(TIDAL_2, [q['requirement'] for q in v['questions']])           # not asked as new
        self.assertEqual([x['requirement'] for x in v['answered_before']], [TIDAL_2])
        m = v['answered_before'][0]['matches']
        self.assertEqual([(x['label'], x['answer_id'], x['answer']) for x in m],
                         [('Marine Telemetry Engineer at Example Corp', entry['id'], 'Kept 40 offshore units reporting cleanly at Example Corp in 2021.')])
        self.assertEqual(v['skipped'], {'answered_before': 1, 'declined_before': 0})       # shown, never silent
        before = self.row(self.p2, TIDAL_2)
        self.assertIn(before['status'], fitq.GAPS)
        n_answers = len(self.prof()['answers'])
        # "Use that answer": it counts toward P2's fit, with no second answer stored
        fitq.use_answer(self.prof(), self.p2, self.p2['id'], v['answered_before'][0]['row_id'], entry['id'])
        after = self.row(self.p2, TIDAL_2)
        self.assertEqual((after['status'], after['evidence'], after['via']), ('evidenced', [entry['id']], 'your answer, linked'))
        p = self.prof()
        self.assertEqual(len(p['answers']), n_answers)
        self.assertEqual(next(a for a in p['answers'] if a['id'] == entry['id'])['links'], [match.link_key(TIDAL_2)])
        self.assertEqual(profile_mod.validate(p), [])
        cov = fit.coverage(fit.rows_for(p, self.p2))
        self.assertGreater(cov['percent'], fit.coverage(fit.rows_for(SENIOR, self.p2))['percent'])
        self.assertEqual(fitq.view(p, self.p2, self.p2['id'])['answered_before'], [])

    def test_answer_anyway_asks_it_as_usual(self):
        self.answer(self.p1, TIDAL_1, TIDAL_ANSWER)
        rid = self.row(self.p2, TIDAL_2)['id']
        fitq.answer_anyway(self.prof(), self.p2, self.p2['id'], rid)
        self.assertIn(TIDAL_2, self.asked(self.p2))
        self.assertEqual(fitq.view(self.prof(), self.p2, self.p2['id'])['answered_before'], [])
        with self.assertRaises(fitq.QuestionError):   # not answered before any more: nothing to choose
            fitq.answer_anyway(self.prof(), self.p2, self.p2['id'], rid)

    def test_a_match_decides_nothing_by_itself(self):
        entry = self.answer(self.p1, TIDAL_1, TIDAL_ANSWER)
        n = len(self.prof()['answers'])
        fitq.view(self.prof(), self.p2, self.p2['id'])
        p = self.prof()
        self.assertEqual(len(p['answers']), n)
        self.assertFalse(any(a.get('links') for a in p['answers']))
        self.assertIn(self.row(self.p2, TIDAL_2)['status'], fitq.GAPS)
        self.assertEqual(fit._entry(fit._load(), self.p2['id']).get('declined', []), [])
        with self.assertRaises(fitq.QuestionError):   # only an answer shown as similar can be used
            fitq.use_answer(self.prof(), self.p2, self.p2['id'], self.row(self.p2, GREENHOUSE)['id'], entry['id'])

    def test_declined_on_p1_is_in_p2s_declined_list_and_undo_brings_it_back_once(self):
        fitq.skip(self.prof(), self.p1, self.p1['id'], self.row(self.p1, GLACIER_1)['id'], 'never')
        v = fitq.view(self.prof(), self.p2, self.p2['id'])
        self.assertNotIn(GLACIER_2, [q['requirement'] for q in v['questions']])
        d = [x for x in v['declined'] if x.get('similar')]
        self.assertEqual([(x['requirement'], x['declined_on'], x['undo']) for x in d],
                         [(GLACIER_2, 'Marine Telemetry Engineer at Example Corp', True)])
        self.assertEqual(v['skipped'], {'answered_before': 0, 'declined_before': 1})
        self.assertEqual(fitq.declined(self.prof(), self.p2, self.p2['id']), v['declined'])
        rid = d[0]['row_id']
        fitq.undo(self.prof(), self.p2, self.p2['id'], rid)
        self.assertIn(GLACIER_2, self.asked(self.p2))                     # brought back here
        self.assertNotIn(GLACIER_1, self.asked(self.p1))                  # still declined on P1
        with self.assertRaises(fitq.QuestionError):
            fitq.undo(self.prof(), self.p2, self.p2['id'], rid)           # once
        # declined again here: it stays declined, with no second undo
        fitq.skip(self.prof(), self.p2, self.p2['id'], rid, 'never')
        again = fitq.declined(self.prof(), self.p2, self.p2['id'])
        self.assertEqual([(x['row_id'], x['undo'], x.get('similar')) for x in again], [(rid, False, None)])

    def test_kb_and_common_gaps_count_as_before(self):
        # a knowledge-base answer (core/kb_questions.py) whose question names the same thing, in other words
        p = self.prof()
        p['answers'] = list(p.get('answers') or []) + [
            {'id': 'ans-kb', 'question': kb.QUESTIONS['skill-unused'] % 'tidal turbine telemetry sensors',
             'text': 'Kept 40 units reporting at Example Corp in 2021.', 'requirement': 'tidal turbine telemetry sensors',
             'role': '', 'source': 'you', 'added': '2026-12-01', 'state': 'complete', 'gap': 'skill-unused:skill-x'}]
        profile_mod.save(p)
        v = fitq.view(self.prof(), self.p2, self.p2['id'])
        self.assertEqual([(x['requirement'], [(m['label'], m['answer_id']) for m in x['matches']]) for x in v['answered_before']],
                         [(TIDAL_2, [(similar.KB_LABEL, 'ans-kb')])])
        # a Common gaps decision declined with "I have never done that"
        st = fit._load()
        st['_common'] = {'drone glacier': 'no'}
        st['_common_req'] = {'drone glacier': 'Glacier crevasse field surveys by drone'}
        fit._save(st)
        v = fitq.view(self.prof(), self.p2, self.p2['id'])
        d = [x for x in v['declined'] if x.get('similar')]
        self.assertEqual([(x['requirement'], x['declined_on']) for x in d], [(GLACIER_2, similar.COMMON_LABEL)])

    def test_no_false_merge_on_shell_words(self):
        self.answer(self.p1, LEDGER, LEDGER_ANSWER)
        self.assertIn(GREENHOUSE, self.asked(self.p2))
        self.assertEqual(fitq.view(self.prof(), self.p2, self.p2['id'])['answered_before'], [])

    def test_report_counts(self):
        # on the fixture postings, after one answer, one decline and one answer on P1: questions asked on P2 before
        # (every open gap, as L5 asked them) and after (with the rule), and the matches per kind
        self.answer(self.p1, TIDAL_1, TIDAL_ANSWER)
        fitq.skip(self.prof(), self.p1, self.p1['id'], self.row(self.p1, GLACIER_1)['id'], 'never')
        self.answer(self.p1, LEDGER, LEDGER_ANSWER)
        st = fit._load()
        ask, answered, declined_ = fitq._triage(self.prof(), self.p2, self.p2['id'], st)
        report = {'asked_before': len(ask) + len(answered) + len(declined_), 'asked_after': len(ask),
                  'answered_before': len(answered), 'declined_before': len(declined_)}
        self.assertEqual(report, {'asked_before': 3, 'asked_after': 1, 'answered_before': 1, 'declined_before': 1})


class Routes(unittest.TestCase):
    def setUp(self):
        from server_tailor_test import serve
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = mock.patch.dict(os.environ, {'JOBKIT_DATA': tmp.name})
        env.start()
        self.addCleanup(env.stop)
        profile_mod.save(copy.deepcopy(SENIOR))
        self.ids = []
        for ext, title, desc in (('a1', 'Marine Telemetry Engineer', P1), ('a2', 'Offshore Data Engineer', P2)):
            sp, _ = postings.add(Posting('paste', ext, 'Example Corp', title, '', 'Springfield', desc, '2026-12-01'), 'paste')
            self.ids.append(sp.id)
        self.srv = serve()
        self.addCleanup(self.srv.shutdown)

    def test_answered_before_use_anyway_and_declined_through_the_routes(self):
        from server_tailor_test import call
        p1, p2 = ['/api/postings/%s/questions' % i for i in self.ids]
        st, v, _ = call(self.srv, p1)
        rid = {q['requirement']: q['row_id'] for q in v['questions']}
        st, v, _ = call(self.srv, p1, 'POST', {'row_id': rid[TIDAL_1], 'text': TIDAL_ANSWER, 'role': 'role-1', 'role_confirmed': True})
        self.assertEqual(st, 200, v)
        aid = v['saved']['id']
        self.assertEqual(call(self.srv, p1 + '/skip', 'POST', {'row_id': rid[GLACIER_1], 'exit': 'never'})[0], 200)
        st, v, _ = call(self.srv, p2)
        self.assertEqual((st, v['skipped']), (200, {'answered_before': 1, 'declined_before': 1}))
        x = v['answered_before'][0]
        self.assertEqual((x['requirement'], x['matches'][0]['answer_id']), (TIDAL_2, aid))
        self.assertEqual([d['declined_on'] for d in v['declined'] if d.get('similar')], ['Marine Telemetry Engineer at Example Corp'])
        st, out, _ = call(self.srv, p2 + '/use', 'POST', {'row_id': x['row_id'], 'answer_id': aid})
        self.assertEqual((st, out['linked'], out['answered_before']), (200, aid, []))
        self.assertEqual(len([a for a in profile_mod.load()['answers'] if a['source'] == 'you']), 1)
        st, out, _ = call(self.srv, p2 + '/use', 'POST', {'row_id': x['row_id'], 'answer_id': aid})
        self.assertEqual(st, 409)
        dec = next(d for d in v['declined'] if d.get('similar'))
        st, out, _ = call(self.srv, p2 + '/undo', 'POST', {'row_id': dec['row_id']})
        self.assertEqual(st, 200)
        self.assertIn(GLACIER_2, [q['requirement'] for q in out['questions']])
        self.assertEqual(call(self.srv, p2 + '/anyway', 'POST', {'row_id': dec['row_id']})[0], 409)

    def test_the_ui_shows_the_counts_and_the_choices_with_text_content(self):
        js = (ROOT / 'web' / 'pick.js').read_text('utf-8')
        for s in ("'Use that answer'", "'Answer anyway'", "'You answered something similar for '", "' \\u2014 Declined on '",
                  "' skipped: answered before'", "' skipped: declined before'", "base + '/use'", "base + '/anyway'"):
            self.assertIn(s, js)
        start = js.index('function answeredBefore')
        self.assertNotIn('innerHTML', js[start:js.index('function declinedList')])


if __name__ == '__main__':
    unittest.main()
