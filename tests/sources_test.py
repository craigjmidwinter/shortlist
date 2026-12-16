try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import json, os, unittest, urllib.request
import unittest.mock
from core import appinfo
from sources import base
from sources.base import SourceOff, Posting
from sources.greenhouse import Greenhouse
from sources.lever import Lever

FIX = os.path.join(os.path.dirname(__file__), 'fixtures', 'sources')


class FakeOpener:
    def __init__(self, name):
        self.body = open(os.path.join(FIX, name + '.json'), 'rb').read()
        self.reqs = []

    def __call__(self, req, timeout=None):
        self.reqs.append(req)
        body = self.body

        class R:
            def read(s, n=-1): return body
            def __enter__(s): return s
            def __exit__(s, *a): return False
        return R()


def boom(*a, **k):
    raise AssertionError('network used')


class SourcesTest(unittest.TestCase):
    def setUp(self):
        base._last_call.clear()
        self._orig = urllib.request.urlopen
        urllib.request.urlopen = boom

    def tearDown(self):
        urllib.request.urlopen = self._orig

    def make(self, cls, name, enabled=True):
        op = FakeOpener(name)
        s = cls({'enabled': enabled, 'boards': ['examplecorp']}, opener=op, sleep=lambda x: self.slept.append(x),
                clock=lambda: 100.0)
        return s, op

    slept = None

    def test_greenhouse_maps_and_drops_unknown(self):
        self.slept = []
        s, op = self.make(Greenhouse, 'greenhouse')
        ps = list(s.list_postings())
        self.assertEqual(len(ps), 2)
        self.assertEqual(ps[0], Posting('greenhouse', '1001', 'examplecorp', 'Backend Engineer',
                         'https://boards.example.com/examplecorp/jobs/1001', 'Remote', 'Build services in Python.',
                         '2026-01-05T10:00:00-05:00'))
        self.assertFalse(hasattr(ps[0], 'internal_job_id'))
        self.assertEqual([p.id for p in s.list_postings('berlin')], ['1002'])

    def test_lever_maps(self):
        self.slept = []
        s, op = self.make(Lever, 'lever')
        ps = list(s.list_postings())
        self.assertEqual([p.title for p in ps], ['Data Engineer', 'Recruiter'])
        self.assertEqual(ps[0].location, 'Remote')
        self.assertTrue(ps[0].posted_at.startswith('2026-01-0'))

    def test_disabled_makes_no_call(self):
        for cls, name in ((Greenhouse, 'greenhouse'), (Lever, 'lever')):
            self.slept = []
            s, op = self.make(cls, name, enabled=False)
            with self.assertRaisesRegex(SourceOff, 'source is off'):
                list(s.list_postings())
            self.assertEqual(op.reqs, [])
        self.assertFalse(Greenhouse({}).enabled)

    def test_default_config_off(self):
        with unittest.mock.patch.dict(os.environ, {'JOBKIT_DATA': os.path.join(FIX, 'nonexistent')}):   # restored after
            self.assertFalse(Lever().enabled)

    def test_get_only_user_agent_and_rate_limit(self):
        self.slept = []
        s, op = self.make(Greenhouse, 'greenhouse')
        list(s.list_postings())
        list(s.list_postings())
        r = op.reqs[0]
        self.assertEqual(r.get_method(), 'GET')
        self.assertIsNone(r.data)
        self.assertEqual(r.get_header('User-agent'), appinfo.user_agent())
        self.assertIsNone(r.get_header('Cookie'))
        self.assertIsNone(r.get_header('Authorization'))
        self.assertEqual(self.slept, [s.terms().rate_limit])

    def test_terms_unverified(self):
        for c in (Greenhouse, Lever):
            t = c({}).terms()
            self.assertEqual(t.date_checked, 'unverified')
            self.assertTrue(t.url.startswith('https://'))




class PostingTextTest(SourcesTest):
    """Recorded replies with fictional companies. A posting body reaches the store as plain text, and the company
    is the name the reply gives, not the board's address."""

    def greenhouse(self):
        self.slept = []
        s, _op = self.make(Greenhouse, 'greenhouse_escaped')
        return list(s.list_postings())

    def test_greenhouse_escaped_html_becomes_text_with_its_lists_kept(self):
        from core import match, tailor
        p = self.greenhouse()[0]
        for left in ('&lt;', '&gt;', '&amp;', '&quot;', '&nbsp;', '<', '>', '\xa0', 'href', 'span', 'strong', 'style='):
            self.assertNotIn(left, p.description, left)
        self.assertIn('You say "no" to risky migrations and write down why', p.description)
        self.assertIn('Requirements\n\n- 5+ years of experience with Python\n- Experience with SQL and PostgreSQL', p.description)
        required, nice = match.extract_requirements(p.description)
        self.assertEqual(required, ['5+ years of experience with Python', 'Experience with SQL and PostgreSQL',
                                    'Experience running automated testing in CI', 'You say "no" to risky migrations and write down why'])
        self.assertEqual(nice, ['Experience with Kubernetes'])
        stems = tailor.ask_stems(p.title + ' ' + p.description)
        for junk in ('nbsp', 'quot', 'href', 'span', 'strong'):
            self.assertNotIn(junk, stems)

    def test_the_raw_reply_would_have_been_one_blob(self):
        from core import match
        raw = json.loads(open(os.path.join(FIX, 'greenhouse_escaped.json'), encoding='utf-8').read())['jobs'][0]['content']
        self.assertIn('&lt;li&gt;', raw)
        self.assertLessEqual(len(match.extract_requirements(raw)[0]), 1)   # what the scorer saw before: at most one "requirement"

    def test_greenhouse_company_is_the_name_in_the_reply_and_the_token_only_without_one(self):
        self.assertEqual({p.company for p in self.greenhouse()}, {'Northwind Example'})
        self.slept = []
        s, _op = self.make(Greenhouse, 'greenhouse')
        self.assertEqual({p.company for p in s.list_postings()}, {'examplecorp'})   # that recorded reply has no name
        from sources.greenhouse import company_of
        self.assertEqual([company_of({'company_name': '  '}, 'tok'), company_of({'company_name': 7}, 'tok'), company_of({}, 'tok')], ['tok'] * 3)

    def test_plain_text_is_left_as_it_is(self):
        from sources.greenhouse import to_text
        for plain in ('Build services in Python.', 'a < b and c > d', 'Requirements\n- Python\n- SQL', ''):
            self.assertEqual(to_text(plain), plain)
        self.assertEqual(to_text(None), '')
        self.assertEqual(to_text('&lt;script&gt;alert(1)&lt;/script&gt;&lt;p&gt;Hello&amp;nbsp;there&lt;/p&gt;'), 'Hello there')

    def test_lever_and_ashby_already_give_plain_text(self):
        from sources.ashby import Ashby
        for cls, name in ((Lever, 'lever'), (Ashby, 'ashby')):
            self.slept = []
            s, _op = self.make(cls, name)
            ps = list(s.list_postings())
            self.assertTrue(ps, name)
            for p in ps:
                self.assertNotRegex(p.description, r'<[a-zA-Z/]|&[a-z]+;|&#', name)
                self.assertTrue(p.description.strip(), name)

    def test_lever_and_ashby_fall_back_to_the_html_body_as_text(self):
        from sources import lever, ashby
        self.assertEqual(lever.body_of({'description': '<div>Pipelines in <b>Python</b>.</div><ul><li>SQL</li></ul>'}), 'Pipelines in Python.\n\n- SQL')
        self.assertEqual(lever.body_of({'descriptionPlain': 'Plain wins.', 'description': '<p>Not this</p>'}), 'Plain wins.')
        self.assertEqual(ashby.body_of({'descriptionHtml': '<p>Run the platform.</p>'}), 'Run the platform.')
        self.assertEqual(lever.company_of({'company': 'Northwind Example'}, 'northwindexample'), 'Northwind Example')
        self.assertEqual(lever.company_of({}, 'northwindexample'), 'northwindexample')

    def test_a_cover_note_addresses_the_company_by_name(self):
        from core import render_cover, tailor
        p = self.greenhouse()[0]
        prof = json.loads(open(os.path.join(FIX, '..', '..', '..', 'fixtures', 'robin-profile.json'), encoding='utf-8').read())
        d = tailor.Draft(cover=[{'text': 'I build reliable services in Python.', 'cites': ['skill-python']}])
        doc = render_cover.render_cover_html(d, prof, {'company': p.company, 'title': p.title})
        self.assertIn('Hiring team, Northwind Example', doc)
        self.assertNotIn('northwindexample', doc)

if __name__ == '__main__':
    unittest.main()
