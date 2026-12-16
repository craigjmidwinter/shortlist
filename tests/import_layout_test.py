"""The resume reader on layouts it used to get wrong. Every fixture is invented (Robin Example); only the layout
is taken from real resumes: "Company | dates" then the title, a tagline under the name, a pipe-separated contact
line, an entry with a web address in place of dates, a prose body, "Program, City" above "School | dates"."""
try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import sys, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from core import extract, profile

HEAD = "Robin Example\nrobin@example.com | +1 555 0100 | Springfield\n\nEXPERIENCE\n"
TAIL = "\n\nEDUCATION\nSpringfield State University, BSc Computer Science, 2013 - 2017\n"
WANT = [('Example Corp', 'Senior Software Engineer'), ('Sample Labs', 'Software Engineer'), ('Demo Systems', 'Platform Engineer'),
        ('Placeholder Inc', 'Support Technician')]
BULLETS = ['Cut nightly build time from 40 minutes to 12.', 'Built an internal reporting tool.', 'Ran the build servers.', 'Answered the help desk line.']
DATES = ['Mar 2021 - Present', 'Jun 2017 - Feb 2021', 'Jan 2015 - May 2017', 'Feb 2013 - Dec 2014']


def layout(fmt):
    return HEAD + '\n'.join(fmt.format(company=c, title=t, dates=d, bullet=b) for (c, t), d, b in zip(WANT, DATES, BULLETS)) + TAIL


def roles(text):
    return extract._parse_text(text)[0]['roles']


class CompanyAndTitle(unittest.TestCase):
    LAYOUTS = {
        'title / company / dates': '{title}\n{company}\n{dates}\n- {bullet}',
        'company / dates / title': '{company}\n{dates}\n{title}\n- {bullet}',
        'company | dates, then title': '{company} | {dates}\n{title}\n- {bullet}',
    }

    def test_each_layout_maps_company_and_title(self):
        for name, fmt in self.LAYOUTS.items():
            got = roles(layout(fmt))
            self.assertEqual([(r['company'], r['title']) for r in got], WANT, name)
            self.assertEqual([[b['text'] for b in r['bullets']] for r in got], [[b] for b in BULLETS], name)

    def test_no_role_has_an_empty_company_and_no_bullet_starts_with_a_job_title(self):
        for name, fmt in self.LAYOUTS.items():
            for r in roles(layout(fmt)):
                self.assertTrue(r['company'], name)
                for b in r['bullets']:
                    self.assertFalse(any(b['text'].startswith(t) for _c, t in WANT), (name, b['text']))

    def test_a_company_heading_is_never_stored_as_a_title(self):
        companies = {c for c, _t in WANT}
        for name, fmt in self.LAYOUTS.items():
            for r in roles(layout(fmt)):
                self.assertNotIn(r['title'], companies, name)
        # a company with no title line under it: the title stays empty instead of taking the employer's name
        got = roles(HEAD + 'Example Corp\nMar 2021 - Present\n- Cut nightly build time.' + TAIL)
        self.assertEqual((got[0]['company'], got[0]['title']), ('Example Corp', ''))
        got = roles(HEAD + 'Example Corp | Mar 2021 - Present\n- Cut nightly build time.' + TAIL)
        self.assertEqual((got[0]['company'], got[0]['title']), ('Example Corp', ''))

    def test_the_title_test_is_shared_and_refuses_organisations(self):
        for t in ('Senior Software Engineer', 'Engineering Manager', 'Partner', 'Chief of Staff', 'Co-founder'):
            self.assertTrue(profile.looks_like_title(t), t)
        for c in ('Example Corp', 'Sample Labs', 'Demo Systems', 'Placeholder Inc', 'Northwind Example', 'Springfield State University'):
            self.assertFalse(profile.looks_like_title(c), c)

    def test_linkedin_layout_never_takes_the_line_above_the_dates_as_a_title_when_it_is_an_employer(self):
        text = ("Contact\nrobin@example.com\nwww.example.com/in/robin (LinkedIn)\nTop Skills\nPython\n"
                "Robin Example\nEngineer\nSpringfield\nExperience\n"
                "Example Corp\nMar 2021 - Present\nSenior Software Engineer\nCut nightly build time from 40 minutes to 12.\n"
                "Education\nSpringfield State University\n")
        got = roles(text)
        self.assertEqual((got[0]['company'], got[0]['title']), ('Example Corp', 'Senior Software Engineer'))


class Header(unittest.TestCase):
    TEXT = ("Robin Example\nEngineering leader for platform and reliability teams\n"
            "robin@example.com | +1 555 0100 | Springfield, Canada | example.com/in/robin\n\n"
            "EXPERIENCE\nExample Corp | Mar 2021 - Present\nSenior Software Engineer\n- Cut nightly build time.\n")

    def test_the_line_under_the_name_goes_to_headlines_never_to_location(self):
        d, _u = extract._parse_text(self.TEXT)
        self.assertEqual([h['text'] for h in d['headlines']], ['Engineering leader for platform and reliability teams'])
        self.assertEqual(d['contact']['location'], 'Springfield, Canada')

    def test_a_pipe_separated_contact_line_is_split(self):
        c = extract._parse_text(self.TEXT)[0]['contact']
        self.assertEqual((c['name'], c['email'], c['phone'], c['links']), ('Robin Example', 'robin@example.com', '+1 555 0100', ['example.com/in/robin']))

    def test_a_place_under_the_name_is_still_a_place(self):
        d, _u = extract._parse_text("Robin Example\nSpringfield, Canada\nrobin@example.com\n\nEXPERIENCE\nExample Corp | 2021 - Present\nEngineer\n- Built things.\n")
        self.assertEqual((d['contact']['location'], d.get('headlines')), ('Springfield, Canada', None))

    def test_ids_and_validity(self):
        out, _un = extract.extract_files_report([('resume.txt', self.TEXT.encode('utf-8'))])
        self.assertEqual(profile.validate(out), [])
        self.assertEqual(out['headlines'][0]['id'], 'headline-1')


class Entries(unittest.TestCase):
    def test_a_web_address_header_opens_its_own_entry_and_keeps_its_bullets(self):
        got = roles(HEAD + "Example Corp | Mar 2021 - Present\nSenior Software Engineer\n- Cut nightly build time.\n- Led a team of four.\n"
                    "Buildcache | buildcache.example.com\nFounder\n- Wrote a cache server.\n- Ran it for two teams.\n"
                    "Sample Labs | Jun 2017 - Feb 2021\nSoftware Engineer\n- Built a tool." + TAIL)
        self.assertEqual([(r['company'], r['title'], len(r['bullets'])) for r in got],
                         [('Example Corp', 'Senior Software Engineer', 2), ('Buildcache', 'Founder', 2), ('Sample Labs', 'Software Engineer', 1)])
        self.assertEqual((got[1].get('url'), got[1]['start']), ('buildcache.example.com', ''))
        self.assertNotIn('url', got[0])

    def test_a_prose_line_under_a_title_is_the_first_bullet(self):
        got = roles(HEAD + "Sample Labs | Jun 2017 - Feb 2021\nSoftware Engineer\nBuilt an internal reporting tool used by 60 staff each week.\n"
                    "Demo Systems | Jan 2015 - May 2017\nPlatform Engineer\n- Ran build servers." + TAIL)
        self.assertEqual([(r['company'], r['title']) for r in got], [('Sample Labs', 'Software Engineer'), ('Demo Systems', 'Platform Engineer')])
        self.assertEqual([b['text'] for b in got[0]['bullets']], ['Built an internal reporting tool used by 60 staff each week.'])

    def test_an_empty_linkedin_position_joins_the_resume_role_even_when_dates_differ(self):
        resume = extract._parse_text(HEAD + "Example Corp | Mar 2021 - Present\nSenior Software Engineer\n- Cut nightly build time.\n- Led a team of four." + TAIL)[0]
        linked = profile.empty_profile()
        linked['roles'] = [{'id': '', 'company': 'Example Corp', 'title': 'Senior Software Engineer', 'start': '2021-04', 'end': '', 'location': 'Springfield', 'bullets': []},
                           {'id': '', 'company': 'Northwind Example', 'title': 'Intern', 'start': '2012-06', 'end': '2012-09', 'location': '', 'bullets': []}]
        for a, b in ((resume, linked), (linked, resume)):
            out = extract.merge(a, b)
            ex = [r for r in out['roles'] if r['company'] == 'Example Corp']
            self.assertEqual(len(ex), 1)
            self.assertEqual(len(ex[0]['bullets']), 2)
            self.assertEqual(ex[0]['location'], 'Springfield')
            self.assertEqual(len([r for r in out['roles'] if r['company'] == 'Northwind Example']), 1)

    def test_a_different_title_at_the_same_company_stays_its_own_entry(self):
        a = profile.empty_profile()
        a['roles'] = [{'id': '', 'company': 'Example Corp', 'title': 'Senior Software Engineer', 'start': '2021-03', 'end': '', 'location': '', 'bullets': [{'id': '', 'text': 'x', 'flagship': False}]}]
        b = profile.empty_profile()
        b['roles'] = [{'id': '', 'company': 'Example Corp', 'title': 'Office Volunteer', 'start': '2010-01', 'end': '2010-06', 'location': '', 'bullets': []}]
        self.assertEqual(len(extract.merge(a, b)['roles']), 2)


class Sections(unittest.TestCase):
    TEXT = (HEAD + "Example Corp | Mar 2021 - Present\nSenior Software Engineer\n- Cut nightly build time.\n"
            "Sample Labs | Jun 2017 - Feb 2021\nSoftware Engineer\n- Built a tool.\n"
            "Demo Systems | Jan 2015 - May 2017\nPlatform Engineer\n- Ran build servers.\n\n"
            "INDEPENDENT PROJECTS\nBuildcache | buildcache.example.com\n- Wrote a cache server for build artefacts.\n"
            "Paperweight\n- A small tool that files scanned letters.\n\n"
            "EDUCATION\nDiploma in Network Engineering, Springfield\nSpringfield Technical College | 2010 - 2012 (incomplete)\n\n"
            "SKILLS\nLanguages: Python, SQL\n\nTARGETING NOTES\nPrefers platform teams of five to ten.\n\nStanding answers:\nNotice period is four weeks.\n")

    def setUp(self):
        self.d, self.u = extract._parse_text(self.TEXT)

    def test_three_roles_and_two_projects(self):
        self.assertEqual([r['company'] for r in self.d['roles']], ['Example Corp', 'Sample Labs', 'Demo Systems'])
        self.assertEqual([(p['name'], p['url'], len(p['bullets'])) for p in self.d['projects']],
                         [('Buildcache', 'buildcache.example.com', 1), ('Paperweight', '', 1)])

    def test_each_heading_wording_for_projects(self):
        for h in ('Projects', 'Independent projects', 'Open source', 'SIDE PROJECTS'):
            d, _u = extract._parse_text(HEAD + "Example Corp | 2021 - Present\nEngineer\n- Built things.\n\n" + h + "\nBuildcache\n- Wrote a cache server.\n")
            self.assertEqual(([p['name'] for p in d.get('projects', [])], len(d['roles'])), (['Buildcache'], 1), h)

    def test_education_is_one_record_with_school_program_place_and_status(self):
        self.assertEqual(self.d['education'], [{'id': '', 'school': 'Springfield Technical College', 'degree': 'Diploma in Network Engineering',
                                                'start': '2010', 'end': '2012', 'location': 'Springfield', 'status': 'incomplete'}])

    def test_the_old_one_line_education_form_still_reads(self):
        d, _u = extract._parse_text(HEAD + "Example Corp | 2021 - Present\nEngineer\n- Built things." + TAIL)
        self.assertEqual([(e['school'], e['degree'], e['start'], e['end']) for e in d['education']], [('Springfield State University', 'BSc Computer Science', '2013', '2017')])
        self.assertNotIn('status', d['education'][0])

    def test_what_could_not_be_placed_is_listed_by_its_heading(self):
        got = {(u['section'].lower(), u['text']) for u in self.u}
        self.assertIn(('targeting notes', 'Prefers platform teams of five to ten.'), got)
        self.assertIn(('standing answers', 'Notice period is four weeks.'), got)
        self.assertEqual([s['name'] for s in self.d['skills']], ['Python', 'SQL'])  # the notes did not leak into skills

    def test_the_whole_draft_is_a_valid_profile(self):
        out, un = extract.extract_files_report([('resume.txt', self.TEXT.encode('utf-8'))])
        self.assertEqual(profile.validate(out), [])
        self.assertEqual((out['projects'][0]['id'], out['projects'][0]['bullets'][0]['id']), ('project-1', 'project-1-b1'))
        self.assertTrue(any(u['text'].startswith('Prefers platform teams') for u in un))


if __name__ == '__main__':
    unittest.main()
