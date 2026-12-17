"""Build your knowledge base (core/kb_questions.py): questions from the person's own profile, outside any posting,
found by plain code; every answer goes through the L3 shape check; answers are evidence (L4) and print only as a bullet
or a project the person confirms. Synthetic fixtures only (tests/fixtures/kb-gaps-profile.json, senior-profile.json);
the provider is a stub, never a real model.
"""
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
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))
from core import answer_bullets as ab, answer_shape as shape, fit, kb_questions as kb, profile as profile_mod  # noqa: E402
from core import render_resume, tailor  # noqa: E402
from core.provider import Completion  # noqa: E402

GAPS = json.loads((ROOT / 'tests' / 'fixtures' / 'kb-gaps-profile.json').read_text('utf-8'))
SENIOR = json.loads((ROOT / 'tests' / 'fixtures' / 'senior-profile.json').read_text('utf-8'))
REPLY = json.loads((ROOT / 'tests' / 'fixtures' / 'senior-reply.json').read_text('utf-8'))
POSTING = {'posting_id': 'fixture:kb', 'company': 'Northwind Example', 'title': 'Principal Platform Engineer',
           'description': 'Requirements\n- Strong Python\n'}
ROLE2 = 'Kept the reporting tool up for 300 users at Sample Labs from 2018 to 2020, with tickets down by half.'
OTHER = 'Built Shift Board, a rota app for the Springfield Food Bank, used by 40 volunteers in 2022.'


class Stub:
    def __init__(self, text):
        self.text, self.prompts = text, []

    def complete(self, prompt):
        self.prompts.append(prompt)
        return Completion(self.text, False, 'stub')


class Data(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = mock.patch.dict(os.environ, {'JOBKIT_DATA': tmp.name})
        env.start()
        self.addCleanup(env.stop)

    def use(self, prof):
        profile_mod.save(copy.deepcopy(prof))
        return profile_mod.load()

    def act(self, **body):
        v, saved, new = kb.act(profile_mod.load(), body)
        return v, saved, new


class GapFinder(unittest.TestCase):
    def test_the_two_planted_gaps_are_found_with_stable_ids(self):
        gaps = kb.find(GAPS)
        self.assertEqual([g['id'] for g in gaps], ['role-no-outcome:role-2', 'skill-unquantified:skill-terraform'])
        self.assertEqual(gaps[0]['question'], 'At Engineer at Sample Labs, what did your work lead to: what got better, faster or cheaper?')
        self.assertEqual(gaps[1]['question'], 'Where did you use Terraform, and how much did it change: how many, how big, how much faster?')
        self.assertEqual((gaps[0]['target'], gaps[1]['target']), ('role-2', 'role-1'))   # the matched entries
        self.assertEqual([g['id'] for g in kb.find(copy.deepcopy(GAPS))], [g['id'] for g in gaps])   # stable

    def test_the_count_per_kind_on_the_fixtures(self):
        self.assertEqual(kb.counts(GAPS), {'role-no-outcome': 1, 'skill-unquantified': 1})
        self.assertEqual(kb.counts(SENIOR), {'skill-unused': 11})

    def test_each_kind_and_the_order(self):
        p = copy.deepcopy(GAPS)
        p['roles'][0]['bullets'] = p['roles'][0]['bullets'][:1]                     # the most recent role: thin
        p['roles'][1]['bullets'].append({'id': 'role-2-b3', 'text': 'Improved the release notes.', 'flagship': False})
        p['skills'].append({'id': 'skill-go', 'name': 'Go', 'category': 'Languages'})   # used nowhere
        p['projects'].append({'id': 'proj-2', 'name': 'Notes Kit', 'url': '', 'bullets': [{'id': 'proj-2-b1', 'text': 'A notes helper.'}]})
        self.assertEqual([g['id'] for g in kb.find(p)], [
            'role-thin:role-1', 'role-no-number:role-2', 'skill-unused:skill-terraform', 'skill-unused:skill-sql',
            'skill-unused:skill-go', 'project-no-outcome:proj-2'])


class Flow(Data):
    def test_answered_declined_and_undone_across_a_reload(self):
        self.use(GAPS)
        v, _s, _n = self.act(action='open')
        self.assertEqual((v['question']['id'], v['left']), ('role-no-outcome:role-2', 5))
        v, saved, new = self.act(action='answer', id='role-no-outcome:role-2', text=ROLE2, target='role-2')
        self.assertEqual((saved['state'], saved['role'], saved['gap'], saved['source']), ('complete', 'role-2', 'role-no-outcome:role-2', 'you'))
        self.assertNotIn('posting_id', saved)
        self.assertEqual(profile_mod.validate(new), [])
        self.assertEqual(v['question']['id'], 'skill-unquantified:skill-terraform')
        v, saved, _n = self.act(action='never', id='skill-unquantified:skill-terraform')
        self.assertIsNone(saved)
        self.assertIsNone(v['question'])
        self.assertEqual(v['declined'], [{'id': 'skill-unquantified:skill-terraform', 'state': 'declined', 'undo': True, 'label': 'Terraform'}])
        # a reload: everything is read again from the data folder
        v = kb.view(profile_mod.load())
        self.assertIsNone(v['question'])
        v, _s, _n = self.act(action='open')
        self.assertIsNone(v['question'])   # the answered and the declined gaps do not come back
        v, _s, _n = self.act(action='undo', id='skill-unquantified:skill-terraform')
        v = kb.view(profile_mod.load())
        self.assertEqual(v['question']['id'], 'skill-unquantified:skill-terraform')   # the undone one does
        self.act(action='never', id='skill-unquantified:skill-terraform')
        self.assertFalse(kb.view(profile_mod.load())['declined'][0]['undo'])   # once only
        with self.assertRaises(kb.KbError) as e:
            self.act(action='undo', id='skill-unquantified:skill-terraform')
        self.assertEqual(e.exception.code, 409)
        with self.assertRaises(kb.KbError):
            self.act(action='answer', id='role-no-outcome:role-2', text=ROLE2)   # an answered gap is closed

    def test_the_named_role_is_the_apps_guess_and_gets_the_one_click_yes(self):
        self.use(GAPS)
        self.act(action='open')
        gid = 'role-no-outcome:role-2'
        v, saved, _n = self.act(action='answer', id=gid, text='Kept the reporting tool up for 300 users from 2018.', target='role-2')
        self.assertIsNone(saved)   # untouched, no place named: the one follow-up
        q = v['question']
        self.assertEqual((q['missing'], q['offer']), (['where'], {'id': 'role-2', 'label': 'Engineer at Sample Labs'}))
        self.assertEqual(q['follow_up_question'], 'Was this at Engineer at Sample Labs, or somewhere else?')
        self.assertEqual(q['reason'], 'Asked because no employer or project was named.')
        v, saved, _n = self.act(action='answer', id=gid, text='', target='role-2', target_confirmed=True)
        self.assertEqual((saved['state'], saved['text']), ('complete', 'Kept the reporting tool up for 300 users from 2018.'))

    def test_at_most_two_rounds_and_both_exits(self):
        self.use(GAPS)
        self.act(action='open')
        gid = 'role-no-outcome:role-2'
        v, saved, _n = self.act(action='answer', id=gid, text='Kept the tool up.', target='role-2', target_confirmed=True)
        self.assertEqual(v['question']['missing'], ['when', 'number'])
        v, saved, _n = self.act(action='answer', id=gid, text='Since 2018.', target='role-2', target_confirmed=True)
        self.assertEqual((saved['state'], saved['text']), ('partial', 'Kept the tool up. Since 2018.'))   # never a third round
        v, saved, _n = self.act(action='enough', id='skill-unquantified:skill-terraform', text='Wrote modules.', target='role-1')
        self.assertEqual(saved['state'], 'partial')

    def test_five_in_a_sitting_and_not_now_ends_it(self):
        self.use(SENIOR)
        v, _s, _n = self.act(action='open')
        for _i in range(5):
            self.assertTrue(v['question'])
            v, _s, _n = self.act(action='never', id=v['question']['id'])
        self.assertEqual((v['question'], v['left'], v['remaining']), (None, 0, 6))
        v, _s, _n = self.act(action='open')
        self.assertEqual(v['left'], 5)
        v, _s, _n = self.act(action='not_now')
        self.assertEqual((v['open'], v['question']), (False, None))
        self.assertIsNone(kb.view(profile_mod.load())['question'])   # off until opened again: no nagging

    def test_tell_me_about_something_else(self):
        self.use(GAPS)
        v, _s, _n = self.act(action='other')
        self.assertEqual((v['question']['id'], v['question']['target']), ('other', ''))
        v, saved, new = self.act(action='answer', id='other', text=OTHER)
        self.assertEqual((saved['state'], saved['role'], saved['gap']), ('complete', '', 'other'))
        self.assertEqual(ab.target(new, saved), '')   # no entry: "Make this a project"


class EvidenceOnly(Data):
    def test_two_answers_print_nothing_and_after_a_bullet_and_a_project_exactly_two_print_cited(self):
        p = copy.deepcopy(SENIOR)
        p['roles'][1]['bullets'] = p['roles'][1]['bullets'][:1]
        self.use(p)
        self.act(action='open')
        gid = kb.view(profile_mod.load())['question']['id']
        v, a1, _n = self.act(action='answer', id=gid, text='Ran SQL reports for 300 customers at Sample Labs in 2019.', target='role-2', target_confirmed=True)
        self.act(action='other')
        v, a2, prof = self.act(action='answer', id='other', text=OTHER)
        texts = [a1['text'], a2['text']]
        d = tailor.build_draft(prof, POSTING, REPLY)
        from server import app
        printed = json.dumps(app._checked_resume(prof, POSTING, tailor.Draft.from_dict(d.to_dict())))
        self.assertEqual([t for t in texts if t in printed], [])                            # the export: 0 answer lines
        self.assertEqual([t for t in texts if t in render_resume.render_html(prof)], [])
        b1, prof = ab.confirm(prof, a1['id'], a1['text'])
        b2, prof = ab.confirm_project(prof, a2['id'], 'Shift Board', '2022', '', 'Built a rota app used by 40 volunteers.')
        reply = dict(REPLY, bullets=REPLY['bullets'] + [{'text': a1['text'], 'cites': [b1]}])
        shown = app._checked_resume(prof, POSTING, tailor.build_draft(prof, POSTING, reply))
        html = render_resume.render_html(shown)
        made = {b['id']: b['answer'] for e in prof['roles'] + prof['projects'] for b in e['bullets'] if b.get('answer')}
        on_page = [i for i in made if 'data-item="%s"' % i in html]
        self.assertEqual(sorted(on_page), sorted([b1, b2]))                                 # exactly those two
        self.assertEqual({i: made[i] for i in on_page}, {b1: a1['id'], b2: a2['id']})      # each cited to its answer
        self.assertIn('Shift Board', html)


class MakeThisAProject(Data):
    def setUp(self):
        super().setUp()
        p = copy.deepcopy(GAPS)
        p['answers'] = [{'id': 'ans-1', 'question': kb.OTHER_QUESTION, 'text': OTHER, 'role': '', 'requirement': '',
                         'source': 'you', 'added': '2026-12-01', 'state': 'complete', 'gap': 'other'}]
        self.p = self.use(p)

    def test_the_no_provider_draft_uses_only_the_answers_words(self):
        d = ab.project_draft(self.p, 'ans-1')
        self.assertEqual((d['name'], d['start'], d['end'], d['text'], d['by']), ('Shift Board', '2022', '', OTHER, 'answer'))
        for word in d['name'].split() + d['text'].split():
            self.assertIn(word, OTHER)

    def test_the_provider_bullet_goes_through_the_guard(self):
        stub = Stub('Built a rota app used by 4,040 volunteers in 2022.')
        d = ab.project_draft(self.p, 'ans-1', stub)
        self.assertEqual((d['text'], d['by']), (OTHER, 'answer'))
        self.assertIn('4,040', d['fallback'])
        self.assertEqual(d['name'], 'Shift Board')   # the provider never names the project
        ok = ab.project_draft(self.p, 'ans-1', Stub('Built a rota app used by 40 volunteers in 2022.'))
        self.assertEqual((ok['text'], ok['by']), ('Built a rota app used by 40 volunteers in 2022.', 'provider'))

    def test_confirm_lists_it_and_undo_removes_the_project_and_keeps_the_answer(self):
        bid, new = ab.confirm_project(self.p, 'ans-1', 'Shift Board', '2022', '', OTHER)
        pr = new['projects'][-1]
        self.assertEqual((pr['name'], pr['start'], pr['answer'], pr['bullets'][0]['answer']), ('Shift Board', '2022', 'ans-1', 'ans-1'))
        self.assertEqual(new['answers'][0]['project'], pr['id'])
        self.assertEqual(profile_mod.validate(new), [])
        html = render_resume.render_html(new)
        self.assertIn('Shift Board', html)
        self.assertIn('2022', html)
        self.assertEqual(ab.project_name('Ran a weekend repair cafe at Springfield Library in 2023.'), 'Springfield Library')
        self.assertEqual(ab.project_name('Taught evening classes to 20 adults.'), 'Taught evening classes to 20 adults')
        self.assertEqual([(x['bullet_id'], x['kind']) for x in ab.added(new)], [(bid, 'project')])
        after = ab.undo(new, bid)
        self.assertEqual([x['id'] for x in after['projects']], [x['id'] for x in self.p['projects']])
        self.assertEqual(after['answers'][0]['text'], OTHER)
        self.assertNotIn('project', after['answers'][0])
        self.assertEqual(profile_mod.validate(after), [])
        for bad in (('', '2022', ''), ('Shift Board', 'last year', '')):
            with self.assertRaises(ab.BulletError):
                ab.confirm_project(self.p, 'ans-1', bad[0], bad[1], bad[2], OTHER)
        self.assertEqual(profile_mod.load(), after)   # nothing created without the confirm


    def test_undo_with_nothing_else_in_it_removes_the_project(self):
        bid, new = ab.confirm_project(self.p, 'ans-1', 'Shift Board', '2022', '', OTHER)
        after, note = ab.undo_note(new, bid)
        self.assertEqual((note, [x['id'] for x in after['projects']]), ('', [x['id'] for x in self.p['projects']]))
        self.assertEqual(after['answers'][0]['text'], OTHER)

    def test_undo_keeps_a_project_the_person_added_lines_to_and_says_so(self):
        bid, new = ab.confirm_project(self.p, 'ans-1', 'Shift Board', '2022', '', OTHER)
        pid = new['projects'][-1]['id']
        new['projects'][-1]['bullets'].append({'id': pid + '-b2', 'text': 'Trained 6 volunteer leads to run the rota.'})
        profile_mod.save(new)   # the person added a line in the editor since
        after, note = ab.undo_note(profile_mod.load(), bid)
        pr = next(x for x in after['projects'] if x['id'] == pid)
        self.assertEqual([b['id'] for b in pr['bullets']], [pid + '-b2'])   # only the line L5 created went, by its id
        self.assertEqual((pr['name'], pr['start']), ('Shift Board', '2022'))
        self.assertNotIn('answer', pr)                                     # the project is the person's now
        self.assertEqual(note, 'The project Shift Board stays: you added 1 other line to it since.')
        self.assertEqual(after['answers'][0]['text'], OTHER)
        self.assertEqual(profile_mod.load(), after)
        self.assertEqual(profile_mod.validate(after), [])
        self.assertEqual(ab.added(after), [])


class NarrowGuard(Data):
    def test_a_number_only_in_another_role_is_rejected_for_the_persons_words(self):
        p = copy.deepcopy(SENIOR)
        said = 'Wrote the runbooks at Sample Labs in 2019 that 5 teams adopted.'
        p['answers'] = [{'id': 'ans-1', 'question': 'q', 'text': said, 'role': 'role-2', 'requirement': '', 'source': 'you',
                         'added': '2026-12-01', 'state': 'complete'}]
        # "38 percent" is in role-1 only; the answer is matched to role-2
        d = ab.draft(p, 'ans-1', Stub('Wrote runbooks at Sample Labs in 2019 that cut pages by 38 percent.'))
        self.assertEqual((d['text'], d['by']), (said, 'answer'))
        self.assertIn('38', d['fallback'])
        # a number the matched role itself holds ("25 critical services") is allowed
        ok = ab.draft(p, 'ans-1', Stub('Wrote runbooks for 25 critical services at Sample Labs in 2019, adopted by 5 teams.'))
        self.assertEqual(ok['by'], 'provider')
        self.assertIn('Sample Labs', ab.matched_text(p, p['answers'][0]))
        self.assertNotIn('38 percent', ab.matched_text(p, p['answers'][0]))


class Routes(unittest.TestCase):
    def test_every_new_route_needs_the_token(self):
        from server_tailor_test import serve
        import urllib.request
        import urllib.error
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        with mock.patch.dict(os.environ, {'JOBKIT_DATA': tmp.name}):
            srv = serve()
            self.addCleanup(srv.shutdown)
            for path in ('/api/kb/questions', '/api/answers/ans-1/project-draft', '/api/answers/ans-1/project'):
                req = urllib.request.Request('http://127.0.0.1:%d%s' % (srv.server_address[1], path), method='POST',
                                             data=b'{}', headers={'Content-Type': 'application/json'})
                with self.assertRaises(urllib.error.HTTPError) as cm:
                    urllib.request.urlopen(req)
                self.assertEqual(cm.exception.code, 401, path)
                cm.exception.close()

    def test_the_flow_through_the_route(self):
        from server_tailor_test import serve, call
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        with mock.patch.dict(os.environ, {'JOBKIT_DATA': tmp.name}):
            profile_mod.save(copy.deepcopy(GAPS))
            srv = serve()
            self.addCleanup(srv.shutdown)
            st, v, _ = call(srv, '/api/kb/questions', 'POST', {'action': 'view'})
            self.assertEqual((st, v['open'], v['question']), (200, False, None))   # off until opened
            st, v, _ = call(srv, '/api/kb/questions', 'POST', {'action': 'open'})
            gid = v['question']['id']
            st, v, _ = call(srv, '/api/kb/questions', 'POST', {'action': 'answer', 'id': gid, 'text': ROLE2, 'target': 'role-2'})
            self.assertEqual((st, v['make'], v['saved']['text']), (200, 'bullet', ROLE2))
            st, v, _ = call(srv, '/api/kb/questions', 'POST', {'action': 'other'})
            st, v, _ = call(srv, '/api/kb/questions', 'POST', {'action': 'answer', 'id': 'other', 'text': OTHER})
            self.assertEqual(v['make'], 'project')
            aid = v['saved']['id']
            st, d, _ = call(srv, '/api/answers/%s/project-draft' % aid, 'POST', {})
            self.assertEqual((st, d['name'], d['by']), (200, 'Shift Board', 'answer'))
            st, made, _ = call(srv, '/api/answers/%s/project' % aid, 'POST', dict(d))
            self.assertEqual(st, 200, made)
            self.assertEqual([x['kind'] for x in made['added']], ['project'])
            st, back, _ = call(srv, '/api/answer-bullets/%s/undo' % made['bullet_id'], 'POST', {})
            self.assertEqual((st, back['added']), (200, []))
            self.assertEqual(json.loads((Path(tmp.name) / 'profile.json').read_text('utf-8'))['projects'], GAPS['projects'])

    def test_undo_through_the_route_names_a_kept_project(self):
        from server_tailor_test import serve, call
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        with mock.patch.dict(os.environ, {'JOBKIT_DATA': tmp.name}):
            p = copy.deepcopy(GAPS)
            p['answers'] = [{'id': 'ans-1', 'question': kb.OTHER_QUESTION, 'text': OTHER, 'role': '', 'requirement': '',
                             'source': 'you', 'added': '2026-12-01', 'state': 'complete', 'gap': 'other'}]
            bid, new = ab.confirm_project(p, 'ans-1', 'Shift Board', '2022', '', OTHER)
            new['projects'][-1]['bullets'].append({'id': 'x-b2', 'text': 'Trained 6 volunteer leads.'})
            profile_mod.save(new)
            srv = serve()
            self.addCleanup(srv.shutdown)
            st, back, _ = call(srv, '/api/answer-bullets/%s/undo' % bid, 'POST', {})
            self.assertEqual((st, back['note']), (200, 'The project Shift Board stays: you added 1 other line to it since.'))
            self.assertEqual(profile_mod.load()['projects'][-1]['bullets'], [{'id': 'x-b2', 'text': 'Trained 6 volunteer leads.'}])

    def test_the_new_ui_text_uses_text_content_only(self):
        src = (ROOT / 'web' / 'profile.js').read_text('utf-8')
        self.assertIn("id: 'kb-build'", src)
        self.assertIn("'Make this a project'", src)
        for bad in ('innerHTML', 'outerHTML', 'insertAdjacentHTML', 'document.write'):
            self.assertNotIn(bad, src)


class ProfileCopy(unittest.TestCase):
    def test_the_screen_keeps_what_its_panels_saved(self):
        # tests/js/profile_copy.test.js: a save right after a KB answer or a confirmed bullet keeps it; a stale save is
        # refused and the screen reloads keeping the edits, or says it could not; a deliberate delete stays deleted
        import subprocess
        out = subprocess.run(['node', str(ROOT / 'tests' / 'js' / 'profile_copy.test.js')], capture_output=True, text=True, timeout=30)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn('profile copy: ok', out.stdout)


class Revision(unittest.TestCase):
    """A save from a Profile copy older than the saved profile is refused (409) and writes nothing; a fresh one saves;
    a deliberate delete in the editor stays deleted."""
    def setUp(self):
        from server_tailor_test import serve
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = mock.patch.dict(os.environ, {'JOBKIT_DATA': tmp.name})
        env.start()
        self.addCleanup(env.stop)
        self.path = Path(tmp.name) / 'profile.json'
        profile_mod.save(copy.deepcopy(GAPS))
        self.srv = serve()
        self.addCleanup(self.srv.shutdown)

    def req(self, method, path, body=None, rev=None):
        import urllib.request
        import urllib.error
        from server import app
        h = {'Content-Type': 'application/json', 'X-Jobkit-Token': app.TOKEN}
        if rev is not None:
            h['X-Profile-Revision'] = rev
        data = None if body is None else json.dumps(body).encode()
        r = urllib.request.Request('http://127.0.0.1:%d%s' % (self.srv.server_address[1], path), method=method, data=data, headers=h)
        try:
            with urllib.request.urlopen(r) as resp:
                return resp.status, json.loads(resp.read()), resp.headers
        except urllib.error.HTTPError as e:
            try:
                return e.code, json.loads(e.read()), e.headers
            finally:
                e.close()

    def load(self):
        st, prof, h = self.req('GET', '/api/profile')
        self.assertEqual(st, 200)
        self.assertEqual(h['X-Profile-Revision'], profile_mod.revision())
        return prof, h['X-Profile-Revision']

    def test_a_stale_put_is_refused_and_the_file_is_unchanged(self):
        copy_, rev = self.load()
        # another panel saves an answer after the screen loaded its copy
        self.req('POST', '/api/kb/questions', {'action': 'other'})
        st, v, _ = self.req('POST', '/api/kb/questions', {'action': 'answer', 'id': 'other', 'text': OTHER})
        self.assertEqual(st, 200, v)
        disk = self.path.read_bytes()
        copy_['summary'] = 'An edit on the older copy.'
        st, out, _ = self.req('PUT', '/api/profile', copy_, rev)
        self.assertEqual((st, out['stale']), (409, True))
        self.assertEqual(out['revision'], profile_mod.revision())
        self.assertEqual(self.path.read_bytes(), disk)                     # nothing written: the answer is kept
        self.assertEqual([a['text'] for a in profile_mod.load()['answers']], [OTHER])

    def test_a_fresh_put_saves(self):
        prof, rev = self.load()
        prof['summary'] = 'A fresh edit.'
        st, out, _ = self.req('PUT', '/api/profile', prof, rev)
        self.assertEqual(st, 200, out)
        self.assertEqual(profile_mod.load()['summary'], 'A fresh edit.')
        self.assertEqual(out['revision'], profile_mod.revision())
        self.assertNotEqual(out['revision'], rev)
        prof['summary'] = 'A second edit from the same screen.'
        self.assertEqual(self.req('PUT', '/api/profile', prof, out['revision'])[0], 200)   # the new revision works

    def test_a_put_without_the_revision_gets_428_and_writes_nothing(self):
        prof, _rev = self.load()
        disk = self.path.read_bytes()
        prof['summary'] = 'Saved from a tab on an older app.'
        st, out, _ = self.req('PUT', '/api/profile', prof)   # no X-Profile-Revision at all
        self.assertEqual((st, out['revision_required']), (428, True))
        self.assertEqual(self.path.read_bytes(), disk)

    def test_the_web_app_sends_the_revision_with_every_profile_save(self):
        # every in-repo caller of PUT /api/profile passes the header (web/profile.js: the Save and the role family)
        src = (ROOT / 'web' / 'profile.js').read_text('utf-8')
        calls = [ln for ln in src.splitlines() if "api('PUT', '/api/profile'" in ln]
        self.assertEqual(len(calls), 3)
        for ln in calls:
            self.assertRegex(ln, r"api\('PUT', '/api/profile', \w+, \w+, (revHeader|hdr)\(\)\)")
        for f in (ROOT / 'web').glob('*.js'):
            if f.name != 'profile.js':
                self.assertNotIn("'PUT', '/api/profile'", f.read_text('utf-8'), f.name)

    def test_a_deliberate_delete_in_the_editor_stays_deleted(self):
        p = profile_mod.load()
        p['answers'] = [{'id': 'ans-1', 'question': 'q', 'text': OTHER, 'role': '', 'requirement': '', 'source': 'you',
                         'added': '2026-12-01', 'state': 'complete', 'gap': 'other'}]
        bid, p = ab.confirm(p, 'ans-1', 'Built a rota app used by 40 volunteers.', 'role-1')
        prof, rev = self.load()
        self.assertIn(bid, profile_mod.all_ids(prof))
        for r in prof['roles']:
            r['bullets'] = [b for b in r['bullets'] if b['id'] != bid]   # deleted on purpose in the editor
        prof['answers'] = []
        st, out, _ = self.req('PUT', '/api/profile', prof, rev)
        self.assertEqual(st, 200, out)
        again, _rev = self.load()
        self.assertNotIn(bid, profile_mod.all_ids(again))
        self.assertEqual(again['answers'], [])


class OneLock(unittest.TestCase):
    """The server is threaded: every profile load-modify-save holds the one lock in core/profile from its load to its
    save, so two writes at once both land."""
    def setUp(self):
        from server_tailor_test import serve
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = mock.patch.dict(os.environ, {'JOBKIT_DATA': tmp.name})
        env.start()
        self.addCleanup(env.stop)
        p = copy.deepcopy(GAPS)
        p['answers'] = [{'id': 'ans-%d' % i, 'question': 'q', 'text': t, 'role': 'role-1', 'requirement': '', 'source': 'you',
                         'added': '2026-12-01', 'state': 'complete'}
                        for i, t in ((1, 'Built a rota app used by 40 volunteers in 2022.'), (2, 'Cut sign-up time by 30 percent in 2022.'))]
        profile_mod.save(p)
        self.srv = serve()
        self.addCleanup(self.srv.shutdown)

    def test_the_app_core_and_import_share_one_lock(self):
        from server import app
        from core import import_history
        self.assertIs(app.PROFILE_LOCK, profile_mod.LOCK)
        seen = []
        with mock.patch.object(import_history, '_apply', lambda f, t: seen.append(profile_mod.LOCK._is_owned()) or {}):
            import_history.apply({}, None)
        self.assertEqual(seen, [True])

    def test_two_writes_at_once_both_land(self):
        import threading
        import time
        from server_tailor_test import call
        real = profile_mod.load

        def slow_load():   # widen the window between a write's load and its save
            data = real()
            time.sleep(0.3)
            return data
        out = {}

        def confirm(aid, text):
            out[aid] = call(self.srv, '/api/answers/%s/bullet' % aid, 'POST', {'text': text, 'entry_id': 'role-1'})[0]
        with mock.patch.object(profile_mod, 'load', slow_load):
            ts = [threading.Thread(target=confirm, args=('ans-1', 'Built a rota app used by 40 volunteers.')),
                  threading.Thread(target=confirm, args=('ans-2', 'Cut sign-up time by 30 percent.'))]
            for t in ts:
                t.start()
            for t in ts:
                t.join(20)
        self.assertEqual(out, {'ans-1': 200, 'ans-2': 200})
        got = sorted(b['answer'] for r in profile_mod.load()['roles'] for b in r['bullets'] if b.get('answer'))
        self.assertEqual(got, ['ans-1', 'ans-2'])   # neither write overwrote the other

    def test_a_slow_reader_does_not_block_another_write(self):
        # the lock is let go before the reply is sent: a client that does not read its (large) reply holds up no
        # other write. The first request's reply is made far larger than the socket buffers, so writing it blocks.
        import socket
        import threading
        import time
        from server import app
        from server_tailor_test import call
        big = [{'id': 'x%d' % i, 'text': 'y' * 1000} for i in range(16000)]   # about 16 MB of reply
        with mock.patch.object(app, '_answers_list', lambda prof: big):
            slow = socket.socket()
            self.addCleanup(slow.close)
            slow.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
            port = self.srv.server_address[1]
            slow.connect(('127.0.0.1', port))
            body = json.dumps({'text': 'Built a rota app used by 40 volunteers.', 'entry_id': 'role-1'}).encode()
            slow.sendall(b'POST /api/answers/ans-1/bullet HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nContent-Type: application/json\r\n'
                         b'X-Jobkit-Token: %s\r\nContent-Length: %d\r\n\r\n%s' % (port, app.TOKEN.encode(), len(body), body))
            deadline = time.time() + 10   # the first write is saved; its reply is now being written to a reader who waits
            while time.time() < deadline and not any(b.get('answer') == 'ans-1' for r in profile_mod.load()['roles'] for b in r['bullets']):
                time.sleep(0.05)
            time.sleep(0.3)
            out = {}
            t = threading.Thread(target=lambda: out.update(st=call(self.srv, '/api/answers/ans-2/bullet', 'POST',
                                                                    {'text': 'Cut sign-up time by 30 percent.', 'entry_id': 'role-1'})[0]))
            started = time.time()
            t.start()
            t.join(8)   # measured with a timeout: far less than the server's 30-second socket timeout
            took = time.time() - started
        self.assertEqual(out.get('st'), 200, 'the second write was blocked by the first reply (%.1f s)' % took)
        got = sorted(b['answer'] for r in profile_mod.load()['roles'] for b in r['bullets'] if b.get('answer'))
        self.assertEqual(got, ['ans-1', 'ans-2'])

    def test_a_slow_sender_does_not_block_another_write(self):
        # the request body is read before the lock is taken: while one body is still trickling in, another write goes
        # through (measured with a timeout far below the server's 30-second socket timeout)
        import socket
        import threading
        import time
        from server import app
        from server_tailor_test import call
        slow = socket.socket()
        self.addCleanup(slow.close)
        port = self.srv.server_address[1]
        slow.connect(('127.0.0.1', port))
        body = json.dumps({'text': 'Built a rota app used by 40 volunteers.', 'entry_id': 'role-1'}).encode()
        slow.sendall(b'POST /api/answers/ans-1/bullet HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nContent-Type: application/json\r\n'
                     b'X-Jobkit-Token: %s\r\nContent-Length: %d\r\n\r\n%s' % (port, app.TOKEN.encode(), len(body), body[:10]))
        time.sleep(0.5)   # the first request is in its handler, waiting for the rest of its body
        out = {}
        t = threading.Thread(target=lambda: out.update(st=call(self.srv, '/api/answers/ans-2/bullet', 'POST',
                                                                {'text': 'Cut sign-up time by 30 percent.', 'entry_id': 'role-1'})[0]))
        started = time.time()
        t.start()
        t.join(8)
        took = time.time() - started
        self.assertEqual(out.get('st'), 200, 'the second write waited on a body still arriving (%.1f s)' % took)
        slow.sendall(body[10:])   # the rest arrives: the first write lands too
        slow.settimeout(10)
        head = slow.recv(64)
        self.assertTrue(head.startswith(b'HTTP/1.0 200') or head.startswith(b'HTTP/1.1 200'), head)
        got = sorted(b['answer'] for r in profile_mod.load()['roles'] for b in r['bullets'] if b.get('answer'))
        self.assertEqual(got, ['ans-1', 'ans-2'])

    def test_a_write_and_a_profile_save_at_once_never_lose_the_write(self):
        import threading
        import time
        from server_tailor_test import call
        real = profile_mod.load
        st, prof, h = call(self.srv, '/api/profile')
        rev = h['X-Profile-Revision']

        def slow_load():
            data = real()
            time.sleep(0.3)
            return data
        out = {}

        def write():
            out['bullet'] = call(self.srv, '/api/answers/ans-1/bullet', 'POST', {'text': 'Built a rota app used by 40 volunteers.', 'entry_id': 'role-1'})[0]

        def save():
            time.sleep(0.1)   # lands while the write is between its load and its save
            r = Revision.req(self, 'PUT', '/api/profile', dict(prof, summary='Saved at the same time.'), rev)
            out['put'] = r[0]
        with mock.patch.object(profile_mod, 'load', slow_load):
            ts = [threading.Thread(target=write), threading.Thread(target=save)]
            for t in ts:
                t.start()
            for t in ts:
                t.join(20)
        self.assertEqual(out, {'bullet': 200, 'put': 409})   # the save waited, then saw a newer profile: refused
        after = profile_mod.load()
        self.assertEqual([b['answer'] for r in after['roles'] for b in r['bullets'] if b.get('answer')], ['ans-1'])
        self.assertNotEqual(after['summary'], 'Saved at the same time.')


if __name__ == '__main__':
    unittest.main()
