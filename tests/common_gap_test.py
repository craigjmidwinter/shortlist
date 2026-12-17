"""Local fit and import round trips using invented records."""
try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import base64
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core import answer_bullets, bullet_bank, paths, fit, fitq, kb_import, postings, profile, tailor
from server import app


def job(i, needs, title='Developer'):
    return dict(id=str(i), title=title, description='Requirements\n- ' + needs.replace('|', '\n- '))


class CommonGapTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, JOBKIT_DATA=tmp.name)
        env.start()
        self.addCleanup(env.stop)
        self.p = profile.empty_profile()
        self.p['preferences']['skip_lists']['titles'] = ['Sales']
        self.p['projects'] = [dict(id='p1', name='Demo', url='', bullets=[])]
        self.jobs = [job(1, 'Experience with Kafka|Kafka|Docker'), job(2, 'Strong Kafka knowledge|Docker'),
                     job(3, 'Kafka'), job(4, 'Docker|SQL', 'Sales')]
        profile.save(self.p)

    def test_recurring_project_citation_and_score(self):
        q = fitq.common(self.p, self.jobs, {})['question']
        self.assertEqual((q['id'], q['count']), ('kafka', 3))
        self.assertIsNone(fitq.common(self.p, self.jobs[:1], {})['question'])
        out = fitq.common(self.p, self.jobs, dict(action='yes', id=q['id'], target='p1',
                          text=' Ran Kafka streams in 2023. ', impact='Reduced delays by 20%.'))
        p = profile.load()
        b = p['answers'][0]   # an answer tied to the project: evidence, not a printed line
        self.assertEqual((b['source'], b['text'], b['project']), ('you', 'Ran Kafka streams in 2023. Reduced delays by 20%.', 'p1'))
        self.assertEqual(p['skills'], [])
        self.assertEqual({r['id'] for r in out['improved'] if r['after'] > r['before']}, {'1', '2', '3'})
        self.assertIn(b['id'], fit.rows_for(p, self.jobs[2])[0]['evidence'])
        self.assertEqual(out['saved']['id'], b['id'])
        self.assert_cited(p, b)
        self.assertEqual(fitq.common(p, self.jobs, {})['question']['id'], 'docker')

    def assert_cited(self, p, a):
        """The answer is grounded evidence that does not print; the bullet the person confirms from it prints, cited."""
        idx, vocab = tailor._item_index(p), tailor._vocab(p)
        self.assertEqual(tailor.check_line(a['text'], [a['id']], p, idx, vocab, {}, evidence_ok=True), '')
        self.assertEqual(tailor.check_line(a['text'], [a['id']], p, idx, vocab, {}), tailor.EVIDENCE_REASON)
        self.assertNotIn(a['text'], tailor.render(tailor.Draft(), p, 'classic'))
        bid, new = answer_bullets.confirm(p, a['id'], a['text'])
        b = next(x for e in new['roles'] + new.get('projects', []) for x in e['bullets'] if x['id'] == bid)
        self.assertEqual(b['answer'], a['id'])
        self.assertEqual(tailor.check_line(b['text'], [bid], new, tailor._item_index(new), tailor._vocab(new), {}), '')
        if a.get('project'):
            html = tailor.render(tailor.Draft(), new, 'classic')
            self.assertIn('data-item="%s"' % bid, html)
            self.assertIn(b['text'], html)
        else:
            self.assertIn(bid, [c[2]['id'] for c in tailor.fill_candidates(tailor.Draft(), new)])

    def test_declines_and_filtered_jobs(self):
        for action, key in [('no', 'kafka'), ('skip', 'docker')]:
            fitq.common(self.p, self.jobs, dict(action=action, id=key, text='Never save this'))
        self.assertEqual(fit._load()['_common'], {'kafka': 'no', 'docker': 'skip'})
        self.assertIsNone(fitq.common(self.p, self.jobs, {})['question'])
        self.assertEqual(fitq.questions(self.p, self.jobs[0], '1'), [])
        self.assertEqual(profile.load(), self.p)

    def test_guard_and_new_role(self):
        self.p['deny'] = ['invented award']
        for action in ['yes', 'link']:
            for text, impact in [('Invented award', ''), ('Did work.', 'Invented award'), ('x'*300, 'x'), ('', '')]:
                with self.assertRaises(fitq.QuestionError):
                    fitq.common(self.p, self.jobs, dict(action=action, id='kafka', text=text, impact=impact, target='p1'))
        self.assertEqual(fit._load(), {})
        self.assertFalse(profile.load()['projects'][0]['bullets'])
        out = fitq.common(self.p, self.jobs, dict(action='yes', id='kafka', text='Built 12 reports in 2021.',
                          target='+role', name='Developer', company='Example Corp'))
        p = profile.load()
        self.assertEqual(p['answers'][0]['role'], p['roles'][0]['id'])
        self.assertEqual(p['answers'][0]['source'], 'you')
        self.assertFalse(out['improved'])  # question text cannot supply Kafka evidence

    def test_import_bank_link(self):
        demo = ROOT / 'tests/fixtures/kb-demo'
        bank = []
        p, lost = kb_import.import_kb([(n, (demo/n).read_bytes()) for n in ('master-resume.md', 'bullet-bank.md')], bank=bank)
        p.pop('ledger')
        role = next(r for r in p['roles'] if r['company'] == 'Example Corp')
        self.assertTrue(any('paging volume' in b['text'] for b in role['bullets']))
        project = next(r for r in p['projects'] if r['name'] == 'ledgerkit')
        self.assertIn('reconciliation', project['bullets'][0]['text'])
        candidate = next(t for t in bank if 'catalogue' in t)
        self.assertFalse(any(u['section'] == 'Bullet bank' for u in lost))
        bullet_bank.save(bank)
        fitq.common(p, [], dict(action='link', candidate=bank.index(candidate), text=candidate, target=project['id']))
        self.assertNotIn(candidate, bullet_bank.read())
        p = profile.load()
        b = p['answers'][-1]
        self.assertEqual((b['source'], b['text'], b['project']), ('you', candidate, project['id']))
        self.assert_cited(p, b)

    def post(self, body, path='/api/common-gaps', status=200):
        handler = object.__new__(app.Handler)
        handler.path = path
        handler.headers = {}
        handler._gate = Mock(return_value=True)
        handler._body = Mock(return_value=json.dumps(body).encode())
        handler._json_body = Mock(return_value=body)
        handler._send = Mock()
        handler.do_POST()
        handler._gate.assert_called_once()
        code, result = handler._send.call_args.args
        self.assertEqual(code, status, result)
        return result

    def test_large_bank_pages_and_link(self):
        review = ['Review item %d.' % i for i in range(235)]
        bank = ['Built report %d.' % i for i in range(337)]
        files = [('master-resume.md', '# Resume\n## Extras\n' + '\n'.join(review)),
                 ('bullet-bank.md', '# Bullet bank\n## Theme: data\n- ' + '\n- '.join(bank))]
        draft = self.post({'files': [dict(filename=n, base64=base64.b64encode(t.encode()).decode())
                                     for n, t in files]}, '/api/onboarding/extract')
        lost = draft['unplaced']
        self.assertEqual([u['text'] for u in lost[:-1]], review[:199])
        self.assertEqual(lost[-1], dict(section='Not shown', text='36 more lines not shown'))
        self.assertNotIn('Built report', json.dumps(draft))
        path = paths.bullet_bank_path()
        # the bank is written only when the import is confirmed
        self.assertFalse(path.exists())
        self.assertEqual(draft['bank_import']['count'], len(bank))
        self.assertEqual(bullet_bank.commit(draft['bank_import']['token']), len(bank))
        self.assertEqual(path.parent, paths.data_dir())
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(json.loads(path.read_text()), bank)
        page = self.post(dict(ids=[]))['bank']
        seen = []
        while True:
            self.assertEqual(page['total'], len(bank))
            self.assertEqual(page['offset'], len(seen))
            self.assertTrue(0 < len(page['lines']) <= bullet_bank.PAGE_SIZE)
            seen.extend(page['lines'])
            if len(seen) >= len(bank):
                break
            page = self.post(dict(ids=[], action='bank', offset=len(seen)))
        self.assertEqual(seen, bank)
        self.post(dict(ids=[], action='link', candidate=336, text=seen[-1], target='+role', name='Developer'))
        self.assertEqual(json.loads(path.read_text()), bank[:-1])
        self.assertEqual(self.post(dict(ids=[], action='bank', offset=335))['lines'], bank[335:-1])
        p = profile.load()
        answer = p['answers'][-1]
        self.assertEqual((answer['source'], answer['text']), ('you', bank[-1]))
        self.assert_cited(p, answer)

    def test_rejected_candidates_stay_available(self):
        bank = ['Built reports.', 'x' * (fitq.MAX_TEXT + 1)]
        bullet_bank.save(bank)
        self.p['deny'] = ['Built reports']
        for index, text in [(0, 'Changed.'), (0, bank[0]), (1, bank[1])]:
            with self.assertRaises(fitq.QuestionError):
                fitq.common(self.p, [], dict(action='link', target='p1', text=text, candidate=index))
        self.assertEqual(bullet_bank.read(), bank)
        self.assertFalse(profile.load()['projects'][0]['bullets'])

    def test_no_browser_bank_storage(self):
        for path in (ROOT / 'web').glob('*.js'):
            self.assertNotRegex(path.read_text(), r'(?i)(?:store\.|localStorage|sessionStorage|indexedDB).*?(?:bank|candidate)')

    def test_role_link_and_unfamiliar_term(self):
        jobs = [job(1, 'Cassandra'), job(2, 'Experience with Cassandra')]
        out = fitq.common(self.p, jobs, dict(action='link', target='+role', name='Developer',
                          text='Maintained Cassandra clusters.'))
        self.assertEqual(len(out['improved']), 2)
        p = profile.load()
        a = p['answers'][0]
        self.assertEqual(fit._load(), {})
        self.assert_cited(p, a)

    def test_route_checks_gate_and_visible_ids(self):
        handler = object.__new__(app.Handler)
        handler.path = '/api/common-gaps'
        handler._gate = Mock(return_value=False)
        handler._json_body = Mock(return_value={'ids': ['1', '2']})
        handler._send = Mock()
        handler.do_POST()
        handler._json_body.assert_not_called()
        handler._gate.return_value = True
        jobs = [postings.StoredPosting(source='fixture', company='Example Corp', url='', **j) for j in self.jobs]
        with patch.object(postings, 'load_all', return_value=jobs):
            handler.do_POST()
            self.assertEqual(handler._send.call_args.args[1]['question']['count'], 2)
            with patch.object(app.picks, 'list_state', return_value={'2': app.picks.SKIPPED}):
                handler.do_POST()
                self.assertIsNone(handler._send.call_args.args[1]['question'])

    def test_new_project_and_edit_checks(self):
        fitq.common(self.p, [], dict(action='link', text='Built reports.', target='+project', name='Reports'))
        p = profile.load()
        self.assertEqual(p['projects'][-1]['name'], 'Reports')
        self.assertEqual(p['answers'][-1]['project'], p['projects'][-1]['id'])
        self.assert_cited(p, p['answers'][-1])
        p['answers'][-1]['text'] = 'x' * 301
        self.assertTrue(fitq.profile_answers(profile.load(), p)[1])

    def test_nested_sections(self):
        md = """## Experience
### Developer | Sample Labs
#### Key results
• Built reports.
## Projects
**Demo**
- Built charts.
- Added exports.
"""
        bank = []
        p, lost = kb_import.import_kb([('resume.md', md.encode())])
        self.assertEqual(p['roles'][0]['bullets'][0]['text'], 'Built reports.')
        self.assertEqual([b['text'] for b in p['projects'][0]['bullets']], ['Built charts.', 'Added exports.'])
        self.assertFalse(lost)
