"""Answers are evidence, not resume copy (core/answer_bullets.py). An answer counts toward the fit at once and never
prints by itself; "Make this a bullet" drafts one bullet (the answer's own words, or a provider's wording that passes
the fact guard), and only the bullet the person confirms prints, citing the answer, ranked like any other bullet.
Synthetic profile only (tests/fixtures/senior-profile.json, invented); the provider is a stub, never a real model.
"""
try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))
from core import answer_bullets as ab, fit, match, profile as profile_mod, render_cover, render_resume, tailor  # noqa: E402
from core.provider import Completion, ProviderError  # noqa: E402

SENIOR = json.loads((ROOT / 'tests' / 'fixtures' / 'senior-profile.json').read_text('utf-8'))
REPLY = json.loads((ROOT / 'tests' / 'fixtures' / 'senior-reply.json').read_text('utf-8'))
ROBIN = json.loads((ROOT / 'fixtures' / 'robin-profile.json').read_text('utf-8'))
POSTING = {'posting_id': 'fixture:ab', 'company': 'Northwind Example', 'title': 'Principal Platform Engineer',
           'description': 'Requirements\n- Experience running Cassandra clusters\n- Strong Python\n'}
ANSWERS = [
    ('ans-1', 'role-1', 'Ran the on-call rota for 9 engineers at Example Corp in 2021, paging volume down by half.'),
    ('ans-2', 'role-2', 'Wrote the Cassandra runbook at Sample Labs in 2019 that 5 teams adopted.'),
    ('ans-3', 'role-3', 'Mentored 3 interns at Initech Example in 2016 through their first production release.'),
]


def with_answers(prof=None, n=3):
    p = copy.deepcopy(prof or SENIOR)
    p['answers'] = [{'id': i, 'question': 'Have you done this?', 'text': t, 'role': r, 'requirement': 'x', 'source': 'you',
                     'added': '2026-12-01', 'state': 'complete'} for i, r, t in ANSWERS[:n]]
    return p


def old_draft(prof):
    """A draft as it was saved before answers became evidence: each answer placed word for word under its job and
    cited by its id (the old add_answer), plus a summary and a cover sentence resting on an answer."""
    d = tailor.build_draft(prof, POSTING, REPLY)
    for aid, rid, text in ANSWERS:
        role = next(r for r in d.roles if r['role_id'] == rid)
        role['bullets'].insert(0, {'text': text, 'cites': [aid], 'flagship': False})
    d.summary = {'text': ANSWERS[0][2], 'cites': ['ans-1']}
    d.cover = [{'text': 'I ran on-call for 9 engineers. I like platforms.', 'cites': ['ans-1', 'role-1'],
                'sentences': [{'text': 'I ran on-call for 9 engineers.', 'cites': ['ans-1']},
                              {'text': 'I like platforms.', 'cites': ['role-1']}]}]
    return d


def printed(html, texts):
    return [t for t in texts if t in html]


class Stub:
    """The provider, stubbed: returns `text`, or raises."""
    def __init__(self, text='', fail=False):
        self.text, self.fail, self.prompts = text, fail, []

    def complete(self, prompt):
        self.prompts.append(prompt)
        if self.fail:
            raise ProviderError('offline')
        return Completion(self.text, False, 'stub')


class Data(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = mock.patch.dict(os.environ, {'JOBKIT_DATA': tmp.name})
        env.start()
        self.addCleanup(env.stop)
        self.texts = [t for _i, _r, t in ANSWERS]


class AnswersNeverPrintAlone(Data):
    def test_an_answer_alone_is_in_no_rendered_resume_cover_or_export(self):
        p = with_answers()
        profile_mod.save(p)
        d = old_draft(p)
        self.assertEqual(printed(tailor.render(d, p), self.texts), [])          # the tailored resume
        from server import app
        shown = app._checked_resume(p, POSTING, tailor.Draft.from_dict(d.to_dict()))   # what export renders
        self.assertEqual(printed(json.dumps(shown), self.texts), [])
        self.assertEqual(printed(render_resume.render_html(p), self.texts), [])  # the whole-profile export
        cover = render_cover.render_cover_html(tailor.without_evidence(d, p), p, POSTING, render_cover.templates()[0])
        self.assertNotIn('9 engineers', cover)
        self.assertIn('I like platforms.', cover)
        gone = tailor.without_evidence(d, p)
        self.assertEqual(sum(1 for t in gone.trimmed if t['reason'] == tailor.EVIDENCE_REASON), 5)   # 3 bullets, summary, a sentence

    def test_an_answer_is_never_offered_tailored_or_filled(self):
        p = with_answers()
        self.assertEqual(printed(tailor.build_prompt(p, POSTING), self.texts), [])
        reply = dict(REPLY, bullets=REPLY['bullets'] + [{'text': ANSWERS[1][2], 'cites': ['ans-2']}])
        d = tailor.build_draft(p, POSTING, reply)
        self.assertIn({'section': 'resume', 'text': ANSWERS[1][2], 'reason': tailor.EVIDENCE_REASON}, d.rejected)
        cands = tailor.fill_candidates(tailor.Draft(posting_id='x'), p)
        self.assertFalse({'ans-1', 'ans-2', 'ans-3'} & {item['id'] for _k, _r, item in cands})

    def test_an_answer_still_counts_toward_the_fit_at_once(self):
        p = with_answers(n=2)
        self.assertIn('ans-2', [i for i, _k, _t, _p in match._items(p)])


class MakeThisABullet(Data):
    def test_with_no_model_the_draft_is_the_answer_trimmed_under_its_role(self):
        p = with_answers()
        d = ab.draft(p, 'ans-2')
        self.assertEqual((d['text'], d['target'], d['by'], d['fallback']), (ANSWERS[1][2], 'role-2', 'answer', ''))
        long = 'Ran the migration at Example Corp in 2020. ' * 8
        self.assertTrue(ab.trim(long).endswith('2020.'))
        self.assertLessEqual(len(ab.trim(long)), ab.ONE_BULLET)

    def test_a_provider_draft_that_adds_an_unbacked_number_is_rejected_for_the_no_model_draft(self):
        p = with_answers()
        stub = Stub('Ran on-call for 9,431 engineers at Example Corp in 2021.')
        d = ab.draft(p, 'ans-1', stub)
        self.assertEqual((d['text'], d['by']), (ANSWERS[0][2], 'answer'))
        self.assertIn('9,431', d['fallback'])
        self.assertIn(ANSWERS[0][2], stub.prompts[0])   # only the answer is sent
        ok = ab.draft(p, 'ans-1', Stub('- Ran the on-call rota for 9 engineers at Example Corp in 2021.'))
        self.assertEqual((ok['text'], ok['by']), ('Ran the on-call rota for 9 engineers at Example Corp in 2021.', 'provider'))
        down = ab.draft(p, 'ans-1', Stub(fail=True))
        self.assertEqual((down['text'], down['by']), (ANSWERS[0][2], 'answer'))
        self.assertIn('offline', down['fallback'])

    def test_a_chatty_reply_line_is_never_the_draft(self):
        p = with_answers()
        good = 'Ran the on-call rota for 9 engineers at Example Corp in 2021.'
        for reply in ('Sure! Here is a tighter bullet:\n\n- ' + good,
                      "Here's the bullet\n" + good,
                      'Here is one bullet, past tense, 30 words at most:\n' + good,
                      'Rewritten as a resume bullet:\n\n* ' + good + '\n'):
            d = ab.draft(p, 'ans-1', Stub(reply))
            self.assertEqual((d['text'], d['by'], d['fallback']), (good, 'provider', ''), reply)
        # the line after the chatter still goes through the fact guard and falls back as before
        d = ab.draft(p, 'ans-1', Stub('Sure, here you go:\nRan on-call for 9,431 engineers at Example Corp in 2021.'))
        self.assertEqual((d['text'], d['by']), (ANSWERS[0][2], 'answer'))
        self.assertIn('9,431', d['fallback'])
        # chatter alone is no bullet: the no-model draft
        d = ab.draft(p, 'ans-1', Stub('Sure!\nHere is the bullet:'))
        self.assertEqual((d['text'], d['by'], d['fallback']), (ANSWERS[0][2], 'answer', 'the provider gave no bullet'))
        self.assertEqual(ab.reply_bullet('Shipped 2 releases: alpha and beta.'), 'Shipped 2 releases: alpha and beta.')

    def test_a_confirmed_answer_bullet_prints_cited_under_its_role(self):
        p = with_answers()
        profile_mod.save(p)
        bid, new = ab.confirm(p, 'ans-2', 'Wrote the Cassandra runbook that 5 teams adopted.')
        role = next(r for r in new['roles'] if r['id'] == 'role-2')
        b = role['bullets'][-1]
        self.assertEqual((b['id'], b['text'], b['answer'], b['flagship']), (bid, 'Wrote the Cassandra runbook that 5 teams adopted.', 'ans-2', False))
        self.assertEqual(profile_mod.validate(new), [])
        self.assertEqual(profile_mod.load(), new)
        reply = dict(REPLY, bullets=REPLY['bullets'] + [{'text': b['text'], 'cites': [bid]}])
        d = tailor.build_draft(new, POSTING, reply)
        line = next(x for r in d.roles if r['role_id'] == 'role-2' for x in r['bullets'] if x['cites'] == [bid])
        self.assertEqual(line['text'], b['text'])
        html = tailor.render(d, new)
        self.assertIn('data-item="%s">%s<' % (bid, b['text']), html)
        self.assertEqual(printed(html, self.texts), [])   # the answers themselves still do not print
        self.assertIn(('bullet', 'role-2', b), tailor.fill_candidates(tailor.Draft(posting_id='x'), new))
        with self.assertRaises(ab.BulletError):
            ab.confirm(new, 'ans-2', 'Again.')            # one bullet per answer
        with self.assertRaises(ab.BulletError):
            ab.confirm(new, 'ans-3', 'Mentored 3 interns at Globex Example.', 'role-9')
        self.assertEqual([x['answer_id'] for x in ab.added(new)], ['ans-2'])
        self.assertEqual([x['id'] for x in ab.waiting(new)], ['ans-1', 'ans-3'])

    def test_undo_removes_the_bullet_and_keeps_the_answer(self):
        p = with_answers()
        profile_mod.save(p)
        bid, new = ab.confirm(p, 'ans-1', ANSWERS[0][2])
        after = ab.undo(new, bid)
        self.assertNotIn(bid, profile_mod.all_ids(after))
        self.assertEqual(after['answers'], p['answers'])
        self.assertEqual(after['roles'], p['roles'])
        self.assertEqual(ab.added(after), [])
        with self.assertRaises(ab.BulletError) as e:
            ab.undo(after, bid)
        self.assertEqual(e.exception.code, 404)
        with self.assertRaises(ab.BulletError) as e:
            ab.undo(after, 'role-1-b1')   # a bullet the person wrote is not undone here
        self.assertEqual(e.exception.code, 409)

    def test_the_fit_check_confirm_uses_the_same_path(self):
        p = copy.deepcopy(ROBIN)
        profile_mod.save(p)
        posting = {'posting_id': 'p1', 'title': 'Engineer', 'company': 'Q Co',
                   'description': 'Requirements\n- Experience with payments reporting\n- Experience with Rust services\n'}
        q = fit.view(p, posting)['questions'][0]
        role = p['roles'][0]
        said = 'Built payments reports at %s in 2022, used by 3 teams.' % role['company']
        v = fit.answer(p, posting, q['row_id'], 'yes', said)
        self.assertEqual([x['row_id'] for x in v['proposals']], [q['row_id']])
        rid = v['proposals'][0]['role_id']
        added, new = fit.confirm(p, posting, q['row_id'])
        a = new['answers'][-1]
        self.assertEqual((a['text'], a['source'], a['role']), (said, 'you', rid))   # kept as evidence
        bid = added[0]
        b = next(x for r in new['roles'] for x in r['bullets'] if x['id'] == bid)
        self.assertEqual((b['answer'], b['text']), (a['id'], said))
        self.assertEqual([x['bullet_id'] for x in ab.added(new)], [bid])
        self.assertEqual(profile_mod.validate(new), [])


class BeforeL4(Data):
    def test_an_install_with_answers_placed_before_shows_the_notice_and_prints_none(self):
        p = with_answers(n=2)
        # a project line Common gaps wrote before: the person's words, never confirmed as a bullet
        p['projects'][0]['bullets'].append({'id': 'ans-9', 'text': 'Kept the lag dashboard green for 8 months in 2023.', 'source': 'you'})
        profile_mod.save(p)
        self.assertEqual(ab.notice(p), '3 answers can become bullets')
        self.assertEqual(ab.view(p)['notice'], '3 answers can become bullets')
        texts = self.texts[:2] + ['Kept the lag dashboard green for 8 months in 2023.']
        d = old_draft(with_answers())
        self.assertEqual(printed(tailor.render(d, p), texts), [])
        self.assertEqual(printed(render_resume.render_html(p), texts), [])
        self.assertEqual(profile_mod.load(), p)   # nothing deleted or converted without the person
        # on confirm, the old project line becomes the answer it was, and the bullet cites it
        bid, new = ab.confirm(p, 'ans-9', 'Kept the lag dashboard green for 8 months.')
        self.assertEqual([b['id'] for b in new['projects'][0]['bullets']], ['proj-1-b1', 'proj-1-b2', bid])
        self.assertEqual(new['answers'][-1]['id'], 'ans-9')
        self.assertEqual(new['answers'][-1]['project'], 'proj-1')
        self.assertIn('Kept the lag dashboard green for 8 months.', render_resume.render_html(new))
        self.assertEqual(profile_mod.validate(new), [])
        self.assertEqual(ab.notice(new), '2 answers can become bullets')


class Notice(unittest.TestCase):
    def test_the_notice_link_opens_the_answers_list(self):
        # tests/js/answers_notice.test.js: the link is a route the hash router knows, and it lands on the list
        out = subprocess.run(['node', str(ROOT / 'tests' / 'js' / 'answers_notice.test.js')], capture_output=True,
                             text=True, timeout=20)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn('answers notice: ok', out.stdout)


class NoBoost(Data):
    def test_fill_gives_answer_bullets_no_rank_boost(self):
        p = with_answers()
        _bid, new = ab.confirm(p, 'ans-3', 'Mentored interns through a release.')
        plain = copy.deepcopy(new)
        for r in plain['roles']:
            for b in r['bullets']:
                b.pop('answer', None)
                b.pop('added', None)
        empty = tailor.Draft(posting_id='x')

        def order(prof):
            return [item['id'] for _k, _r, item in tailor.fill_candidates(empty, prof)]
        self.assertEqual(order(new), order(plain))
        self.assertIn(_bid, order(new))


if __name__ == '__main__':
    unittest.main()
