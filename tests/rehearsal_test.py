"""First-real-user rehearsal: resumes in realistic layouts, a LinkedIn text, a Positions.csv with quoted commas,
and messy postings ranked for two invented profiles. Fixtures: tests/fixtures/rehearsal/ (tools/make_rehearsal_fixtures.py)."""
try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import base64, json, os, tempfile, threading, unittest, urllib.request
from datetime import date

DATA = tempfile.mkdtemp()
TEST_DATA_DIR = DATA   # tests/isolation.py points the data folder here for each test
from http.server import ThreadingHTTPServer
from core import extract, match, profile as profile_mod
from server import app
from rehearsal_score import FIX, TRUTH, lost_words, score

RESUMES = [k for k in TRUTH if k.startswith('resume-')]


def rd(name):
    return (FIX / name).read_bytes()


class ExtractRehearsal(unittest.TestCase):
    def test_each_layout_in_text_and_docx(self):
        for key in RESUMES:
            for ext in ('.txt', '.docx'):
                d = extract.extract_files([(key + ext, rd(key + ext))])
                self.assertEqual(profile_mod.validate(d), [], key + ext)
                self.assertEqual(score(d, TRUTH[key]), [], key + ext)

    def test_linkedin_text_with_grouped_positions_and_wrapped_lines(self):
        d = extract.extract_files([('Profile.txt', rd('linkedin-save-to-pdf.txt'))])
        self.assertEqual(score(d, TRUTH['linkedin-save-to-pdf']), [])
        self.assertEqual(d['roles'][0]['bullets'][0]['text'].count('median build time'), 1)  # wrapped line joined
        self.assertEqual(len(d['roles'][0]['bullets']), 1)

    def test_positions_csv_quoted_commas_and_multiline_descriptions(self):
        d = extract.extract_files([('Positions.csv', rd('Positions.csv'))])
        self.assertEqual(score(d, TRUTH['Positions']), [])
        self.assertEqual(d['roles'][0]['bullets'][1]['text'],
                         'Said "no" to three risky migrations, and wrote down why.')

    def test_nothing_is_silently_dropped(self):
        def unplaced(name):
            d, u = extract.extract_files_report([(name, rd(name))])
            return ' | '.join(x['section'] + ': ' + x['text'] for x in u), d
        u, d = unplaced('resume-e-career-changer.txt')
        for t in TRUTH['resume-e-career-changer']['must_surface']:
            self.assertIn(t, u + ' | ' + json.dumps(d.get('projects')))   # listed as not placed, or read as a project
        u, d = unplaced('resume-f-two-column.docx')
        for t in TRUTH['resume-f-two-column']['must_surface']:
            self.assertIn(t, u)
        self.assertIn('Data Analyst', u + json.dumps(d.get('headlines')))  # the line under the name is listed, or kept as a headline
        self.assertNotIn('English', json.dumps(d))  # and it is not stuffed into the profile
        u, d = unplaced('linkedin-save-to-pdf.txt')
        self.assertIn('Example Cloud Practitioner', u)
        self.assertEqual(extract.extract_files_report([('resume-a-company-first.txt', rd('resume-a-company-first.txt'))])[1], [])

    @staticmethod
    def lost(text, d, u):
        heads = {'experience', 'languages', 'skills', 'education', 'contact', 'present'}  # headings and 'Present' are read, not kept
        return sorted(set(lost_words(text, d, u)) - heads)

    def report(self, name):
        return extract.extract_files_report([(name, rd(name))])

    def test_roles_are_found_without_an_experience_heading(self):
        for key in ('resume-g1-career-heading', 'resume-g2-no-headings', 'resume-g3-unknown-heading'):
            for ext in ('.txt', '.docx'):
                d, u = self.report(key + ext)
                self.assertEqual(score(d, TRUTH[key]), [], key + ext)
        d, u = self.report('resume-g3-unknown-heading.txt')
        self.assertIn('My working life', [x['text'] for x in u])  # the unknown heading is listed, not guessed

    def test_text_with_no_dates_is_listed_as_experience_not_dropped(self):
        key = 'resume-g4-no-dates'
        for ext in ('.txt', '.docx'):
            d, u = self.report(key + ext)
            self.assertEqual((d['roles'], score(d, TRUTH[key])), ([], []))
            self.assertEqual([x['section'] for x in u], ['experience?'] * 2)
            self.assertIn('Example Corp', u[0]['text'])
            self.assertIn('Sample Labs', u[1]['text'])
            self.assertEqual(d['contact']['location'], 'Springfield')

    def test_single_dates_make_roles_and_nothing_is_invented(self):
        key = 'resume-h-single-dates'
        for ext in ('.txt', '.docx'):
            d, u = self.report(key + ext)
            self.assertEqual(score(d, TRUTH[key]), [], ext)
            self.assertEqual(u, [])
        d, _ = self.report(key + '.txt')
        self.assertEqual([r['end'] for r in d['roles']], [''] * 6)           # no end was written, none is made up
        self.assertEqual(d['roles'][4]['start'], '')                         # 'Present' alone is no start date
        self.assertEqual(d['roles'][0]['bullets'][0]['text'], 'Reviewed data pipelines for clients.')
        self.assertEqual(len(d['roles'][1]['bullets']), 1)                   # not appended to the role above

    def test_a_year_in_a_sentence_is_not_a_role(self):
        t = (b'Robin Example\nrobin@example.com\n\nEXPERIENCE\nEngineer, Example Corp, 2019 - 2021\n'
             b'- Shipped the platform.\nLaunched the new platform in 2021\nand trained the support team\n')
        d = extract.extract_files([('r.txt', t)])
        self.assertEqual(len(d['roles']), 1)
        self.assertIn('Launched the new platform in 2021', d['roles'][0]['bullets'][-1]['text'])

    def test_two_column_sidebar_block_first_and_in_the_middle(self):
        for key in ('resume-k-sidebar-first', 'resume-f-two-column'):
            for ext in ('.txt', '.docx'):
                d, u = self.report(key + ext)
                self.assertEqual(score(d, TRUTH[key]), [], key + ext)
                self.assertFalse(any(x['section'] == 'two-column?' for x in u))
        d, u = self.report('resume-k-sidebar-first.txt')
        self.assertEqual(d['contact']['name'], 'Sam Sample')
        self.assertIn('Spanish', [x['text'] for x in u])

    def test_two_column_interleaved_line_by_line_is_flagged_and_loses_nothing(self):
        # Flattened text alternating left cell, right cell cannot be separated by shape alone: the extractor
        # says so, keeps every word somewhere, and still finds the dates and the skills it can.
        name = 'twocol-interleaved.txt'
        d, u = self.report(name)
        self.assertEqual(self.lost(rd(name).decode('utf-8'), d, u), [])
        self.assertTrue(any(x['section'] == 'two-column?' for x in u))
        self.assertEqual(d['contact']['email'], 'sam@example.com')
        self.assertIn('SQL', [s['name'] for s in d['skills']])
        self.assertEqual([e['school'] for e in d['education']], ['Springfield University'])
        self.assertGreaterEqual(len(score(d, TRUTH['twocol-interleaved'])), 1)  # known limit: not solved, only flagged

    def test_pdf_two_columns_written_row_by_row(self):
        try:
            import pypdf
            from pypdf import PdfReader
            import io
            pg = PdfReader(io.BytesIO(rd('pdf-two-column-rows.pdf'))).pages[0]
            pg.extract_text(extraction_mode='layout')
        except (ImportError, TypeError):
            self.skipTest('this pypdf has no layout extraction')
        d, u = self.report('pdf-two-column-rows.pdf')
        self.assertEqual(score(d, TRUTH['pdf-two-column-rows']), [])
        self.assertIn('Spanish', [x['text'] for x in u])
        self.assertEqual(self.lost(extract._page_text(pg), d, u), [])

    def test_pdf_falls_back_to_plain_text_when_layout_is_not_available(self):
        class Page:
            def extract_text(self, **kw):
                if kw:
                    raise TypeError('no layout mode here')
                return 'Robin Example\nrobin@example.com'
        self.assertEqual(extract._page_text(Page()), 'Robin Example\nrobin@example.com')

    def test_projects_and_certifications_are_listed_under_their_names(self):
        d, u = self.report('resume-e-career-changer.txt')
        got = {(x['section'], x['text']) for x in u}
        # a project is now read into `projects` (name, then what it was as its bullet), not left unplaced
        self.assertEqual([(p['name'], p['bullets'][0]['text']) for p in d['projects']][0],
                         ('Sales dashboard', 'built a dashboard in Excel and SQL to show daily sales by store.'))
        self.assertIn(('certifications', 'Example Data Analytics Certificate, 2024'), got)
        self.assertNotIn('Tableau', json.dumps(d['roles']))  # not stuffed into a role either


    def test_unknown_files_in_an_export_are_named(self):
        import io, zipfile
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w') as z:
            z.writestr('Positions.csv', rd('Positions.csv'))
            z.writestr('Certifications.csv', 'Name,Url\nExample Certificate,\n')
        d, u = extract.extract_files_report([('export.zip', buf.getvalue())])
        self.assertEqual(len(d['roles']), 3)
        self.assertEqual(u, [{'section': 'Files not used', 'text': 'Certifications.csv'}])

    def test_unsure_stays_blank(self):
        d = extract.extract_files([('r.txt', b'Robin Example\nrobin@example.com\n\nEXPERIENCE\nSome words 2019 - 2020\n- did a thing\n')])
        self.assertEqual(d['contact']['location'], '')
        r = d['roles'][0]
        # words that do not read as a job title are never stored as one; they stand as the employer for the person to fix
        self.assertEqual((r['title'], r['company']), ('', 'Some words'))

    def test_inline_heading_and_group_skills(self):
        d = extract.extract_files([('r.txt', b'Robin Example\n\nSkills: AWS (EC2, S3), Go; Python\n')])
        self.assertEqual([s['name'] for s in d['skills']], ['AWS (EC2, S3)', 'Go', 'Python'])


class ExtractRoute(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = 'http://127.0.0.1:%d' % cls.srv.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def post(self, path, body):
        req = urllib.request.Request(self.base + path, data=json.dumps(body).encode(), method='POST',
                                     headers={'Content-Type': 'application/json', 'X-Jobkit-Token': app.TOKEN})
        try:
            r = urllib.request.urlopen(req)
            return r.status, json.load(r)
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_route_lists_unplaced_but_it_is_not_profile_schema(self):
        f = {'filename': 'e.txt', 'base64': base64.b64encode(rd('resume-e-career-changer.txt')).decode()}
        code, d = self.post('/api/onboarding/extract', {'files': [f]})
        self.assertEqual(code, 200)
        self.assertTrue(any('Certificate' in u['text'] for u in d['unplaced']))
        self.assertEqual(d['projects'][0]['name'], 'Sales dashboard')
        self.assertTrue(profile_mod.validate(d))          # with the extra key the draft is not a profile ...
        prof = {k: v for k, v in d.items() if k != 'unplaced'}
        self.assertEqual(profile_mod.validate(prof), [])  # ... and without it, it is
        f = {'filename': 'a.txt', 'base64': base64.b64encode(rd('resume-a-company-first.txt')).decode()}
        code, d = self.post('/api/onboarding/extract', {'files': [f]})
        self.assertNotIn('unplaced', d)


# ---- ranking ---------------------------------------------------------------------------------------

def load_postings():
    from tools import make_rehearsal_fixtures as M
    out = []
    for key, (company, title, _t) in M.POSTINGS.items():
        out.append({'posting_id': key[:2], 'company': company, 'title': title,
                    'description': (FIX / 'postings' / (key + '.txt')).read_text(encoding='utf-8')})
    return out


def load_profile(name):
    p = json.loads((FIX / (name + '.json')).read_text())
    assert profile_mod.validate(p) == []
    return p


class RankRehearsal(unittest.TestCase):
    def ranked(self, name):
        return {r.posting['title']: r for r in match.rank(load_profile(name), load_postings())}

    def titles(self, name):
        return [r.posting['title'] for r in match.rank(load_profile(name), load_postings())]

    def test_backend_order(self):
        t = self.titles('profile-backend')
        self.assertEqual(t[0], 'Senior Backend Engineer')
        self.assertIn(t[-1], ('Junior Frontend Developer', 'Business Intelligence Analyst'))
        self.assertLess(t.index('Java Developer'), t.index('Junior Frontend Developer'))

    def test_analyst_order(self):
        t = self.titles('profile-analyst')
        self.assertEqual(t[:2], ['Data Analyst', 'Business Intelligence Analyst'])
        self.assertIn(t[-1], ('Junior Frontend Developer', 'Senior Backend Engineer'))

    def test_dash_and_dot_bullets_are_requirements(self):
        r = self.ranked('profile-analyst')
        self.assertEqual(len(r['Data Analyst'].matched) + len(r['Data Analyst'].missing), 4)
        r = self.ranked('profile-backend')
        self.assertEqual(len(r['Junior Frontend Developer'].missing), 3)
        self.assertEqual([n['requirement'] for n in r['Junior Frontend Developer'].nice_to_have], ['Experience with Figma'])

    def test_responsibilities_and_benefits_are_not_requirements(self):
        r = self.ranked('profile-backend')
        every = [m['requirement'] for m in r['Senior Backend Engineer'].matched] + r['Senior Backend Engineer'].missing
        for bad in ('Free lunch', 'salary', 'on-call rotation', 'Design and run'):
            self.assertFalse(any(bad in x for x in every), bad)
        r = self.ranked('profile-analyst')
        self.assertFalse(any('Health cover' in x or 'dashboards for lab' in x for x in r['Data Analyst'].missing))

    def test_prose_posting_gets_requirements_and_each_tool_counts_alone(self):
        r = self.ranked('profile-analyst')['Java Developer']
        self.assertEqual([m['requirement'] for m in r.matched], ['a good grasp of SQL'])
        self.assertTrue(any('Java' in x for x in r.missing))
        self.assertFalse(any('go' in m['via'].split() for m in r.matched))  # 'as you go' is not the Go language
        self.assertLess(r.score, self.ranked('profile-analyst')['Data Analyst'].score)

    def test_years_are_checked_against_roles_that_mention_the_topic(self):
        # a retail manager's ten years are not years of data analysis, and a backend engineer's roles are not data engineering
        r = self.ranked('profile-analyst')
        self.assertTrue(any('analysing data' in m for m in r['Data Analyst'].missing))
        self.assertTrue(any('analysing data' in m for m in r['Business Intelligence Analyst'].missing))
        r = self.ranked('profile-backend')
        self.assertTrue(any('15+ years' in m for m in r['Staff Data Engineer'].missing))
        ok = [m for m in r['Senior Backend Engineer'].matched if m['requirement'].startswith('5+ years')]
        self.assertEqual(len(ok), 1)
        self.assertIn('years in roles that mention it', ok[0]['via'])

    def test_years_shortfall_is_not_a_match(self):
        prof = load_profile('profile-backend')
        prof['roles'][0]['start'] = '2025-06'   # only about a year of Python and Go behind the roles
        p = {'posting_id': 'x', 'company': 'Example Corp', 'title': 'Engineer',
             'description': 'Requirements:\n- 5+ years of Python\n'}
        r = match.rank(prof, [p])[0]
        self.assertEqual((r.matched, r.missing), ([], ['5+ years of Python']))
        p['description'] = 'Requirements:\n- 6+ years of Kafka\n'   # Kafka sits in one role of about 4.6 years
        self.assertEqual(match.rank(prof, [p])[0].matched, [])

    def test_every_match_cites_profile_ids_and_nice_is_not_scored(self):
        prof = load_profile('profile-backend')
        known = set(profile_mod.all_ids(prof))
        for r in match.rank(prof, load_postings()):
            for m in r.matched:
                self.assertTrue(m['ids'] and set(m['ids']) <= known)
        r = self.ranked('profile-backend')['Senior Backend Engineer']
        self.assertEqual(r.reasons[0], 'matches 3 of 3 stated requirements (+6)')  # 'Excellent communication skills' is listed as soft
        self.assertEqual(r.soft, ['Excellent communication skills'])

    def test_ml_axis_is_off_unless_asked_for(self):
        for name in ('profile-backend', 'profile-analyst'):
            for r in match.rank(load_profile(name), load_postings()):
                self.assertFalse(any('ML infra' in x for x in r.reasons), r.posting['title'])
        prof = load_profile('profile-backend')
        prof['preferences']['scoring_axes'] = [{'id': 'ml-fit', 'label': 'ML infra fit', 'weight': 1.0}]
        p = {'posting_id': 'x', 'company': 'Example Corp', 'title': 'ML Platform Engineer',
             'description': 'Build model serving and ML platform tooling on Kubernetes.'}
        self.assertTrue(any('ML infra' in x for x in match.rank(prof, [p])[0].reasons))

    def test_ambiguous_tool_names(self):
        prof = load_profile('profile-backend')
        p = {'posting_id': 'x', 'company': 'Example Corp', 'title': 'Engineer',
             'description': 'Requirements:\n- Ability to go the extra mile\n- Go services in production\n'}
        r = match.rank(prof, [p])[0]
        self.assertEqual([m['requirement'] for m in r.matched], ['Go services in production'])

    def test_no_requirements_says_so(self):
        p = {'posting_id': 'x', 'company': 'Example Corp', 'title': 'Engineer', 'description': 'Come and work with us.'}
        self.assertEqual(match.rank(load_profile('profile-backend'), [p])[0].reasons[0],
                         'no requirement list found in the posting text')


if __name__ == '__main__':
    unittest.main()
