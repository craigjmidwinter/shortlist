#!/usr/bin/env python3
"""Write the invented rehearsal fixtures into tests/fixtures/rehearsal/ (standard library only).

Six resumes in different layouts (text and DOCX), a LinkedIn 'Save to PDF' style text, a Positions.csv with
quoted commas and multi-line descriptions, and truth.json describing what was written, so tests can score the
extractor. Everything is invented. Usage: python tools/make_rehearsal_fixtures.py [output-dir]
"""
import io
import json
import sys
import zipfile
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / 'tests' / 'fixtures' / 'rehearsal'
DASH, EM = '\u2013', '\u2014'


def R(title, company, start, end, bullets, location=''):
    return {'title': title, 'company': company, 'start': start, 'end': end, 'bullets': bullets, 'location': location}


# ---- (a) company-first single line -------------------------------------------------------------------
A = {
    'lines': [
        'Robin Example',
        'Springfield | robin@example.com | +1 555 0100 | profile.example.com/in/robin-example',
        '',
        'EXPERIENCE',
        f'Example Corp {EM} Senior Engineer (2019{DASH}Present)',
        '- Built the deploy pipeline used by twelve teams.',
        '- Cut build times by forty percent.',
        f'Sample Labs {EM} Engineer (2014{DASH}2019)',
        '- Wrote the lab scheduling service.',
        '- Moved nightly jobs to a queue.',
        '',
        'EDUCATION',
        f'BSc Computer Science {EM} Springfield University (2010{DASH}2014)',
        '',
        'Skills: Python, Go, PostgreSQL, Docker',
    ],
    'truth': {
        'name': 'Robin Example', 'email': 'robin@example.com', 'phone': '+1 555 0100', 'location': 'Springfield',
        'roles': [R('Senior Engineer', 'Example Corp', '2019', '', 2), R('Engineer', 'Sample Labs', '2014', '2019', 2)],
        'skills': ['Python', 'Go', 'PostgreSQL', 'Docker'], 'education': ['Springfield University'],
    },
}

# ---- (b) title / company / dates on three lines ------------------------------------------------------
B = {
    'lines': [
        'Jordan Placeholder',
        'jordan@example.com',
        '+1 555 0100',
        'Springfield',
        '',
        'PROFESSIONAL EXPERIENCE',
        '',
        'Staff Software Engineer',
        'Globex Example, Springfield',
        f'March 2019 {DASH} Present',
        '- Led the move from a monolith to services.',
        '- Mentored six engineers.',
        '',
        'Software Engineer II',
        'Initech Example',
        f'June 2015 {DASH} February 2019',
        '- Owned the billing export.',
        '',
        'EDUCATION',
        'Springfield Institute of Technology',
        f'BS Computer Engineering, 2011 {DASH} 2015',
        '',
        'SKILLS',
        'Java, Kotlin, PostgreSQL, Kafka, AWS',
    ],
    'truth': {
        'name': 'Jordan Placeholder', 'email': 'jordan@example.com', 'phone': '+1 555 0100', 'location': 'Springfield',
        'roles': [R('Staff Software Engineer', 'Globex Example', 'March 2019', '', 2),
                  R('Software Engineer II', 'Initech Example', 'June 2015', 'February 2019', 1)],
        'skills': ['Java', 'Kotlin', 'PostgreSQL', 'Kafka', 'AWS'], 'education': ['Springfield Institute of Technology'],
    },
}

# ---- (c) dates on the right with tabs ----------------------------------------------------------------
C = {
    'lines': [
        'Sam Sample',
        'Springfield  |  sam@example.com  |  +1 555 0100',
        '',
        'Experience',
        f'Lead Analyst\tJan 2018 {DASH} Present',
        'Acme Co\tSpringfield',
        '- Rebuilt the weekly sales report in SQL.',
        '- Trained four analysts on the new report.',
        f'Analyst, Globex Example\tMar 2014 {DASH} Dec 2017',
        '- Cleaned the customer table and removed duplicates.',
        '',
        'Education',
        'BA Economics\tSpringfield University\t2010 - 2014',
        '',
        'Skills',
        'SQL, Excel, Tableau, R',
    ],
    'truth': {
        'name': 'Sam Sample', 'email': 'sam@example.com', 'phone': '+1 555 0100', 'location': 'Springfield',
        'roles': [R('Lead Analyst', 'Acme Co', 'Jan 2018', '', 2), R('Analyst', 'Globex Example', 'Mar 2014', 'Dec 2017', 1)],
        'skills': ['SQL', 'Excel', 'Tableau', 'R'], 'education': ['Springfield University'],
    },
}

# ---- (d) skills-heavy, grouped skills, long summary --------------------------------------------------
D = {
    'lines': [
        'Robin Example',
        'robin@example.com | +1 555 0100 | Springfield',
        '',
        'Professional Summary',
        'Backend engineer with more than ten years of experience building and running services that',
        'handle steady traffic. I like small, well-tested systems and clear runbooks. Most of my work',
        'has been in Python and Go on AWS, with PostgreSQL and Kafka underneath. I have led small',
        'teams, mentored junior engineers, and carried the pager for services that matter. I enjoy',
        'turning vague requests into a short written plan before any code is written.',
        '',
        'TECHNICAL SKILLS',
        'Languages: Python, Go, SQL, Bash',
        'Cloud & DevOps: AWS (EC2, S3, Lambda), Docker, Kubernetes, Terraform',
        'Data: PostgreSQL, Redis, Kafka',
        'Practices',
        'Code review, Mentoring, On-call, Incident response',
        '',
        'WORK EXPERIENCE',
        'Senior Backend Engineer | Initech Example | Springfield | 2017 - Present',
        '- Cut p95 latency of the orders API by half.',
        'Backend Engineer | Sample Labs | 2012 - 2017',
        '- Built the audit log service.',
        '',
        'EDUCATION',
        'BSc Computer Science, Springfield University, 2012',
    ],
    'truth': {
        'name': 'Robin Example', 'email': 'robin@example.com', 'phone': '+1 555 0100', 'location': 'Springfield',
        'roles': [R('Senior Backend Engineer', 'Initech Example', '2017', '', 1), R('Backend Engineer', 'Sample Labs', '2012', '2017', 1)],
        'skills': ['Python', 'Go', 'SQL', 'Bash', 'AWS (EC2, S3, Lambda)', 'Docker', 'Kubernetes', 'Terraform', 'PostgreSQL',
                   'Redis', 'Kafka', 'Code review', 'Mentoring', 'On-call', 'Incident response'],
        'education': ['Springfield University'], 'summary_starts': 'Backend engineer with more than ten years',
        'summary_ends': 'before any code is written.',
    },
}

# ---- (e) career changer: short, projects section -----------------------------------------------------
E = {
    'lines': [
        'Sam Sample',
        f'sam@example.com \u2022 +1 555 0100 \u2022 Springfield, IL',
        '',
        'OBJECTIVE',
        'Retail operations manager moving into data analysis.',
        '',
        'RELEVANT EXPERIENCE',
        f'Store Operations Manager {EM} Acme Co (Jan 2016 {DASH} Aug 2024)',
        '- Tracked weekly stock levels in spreadsheets for a nine person team.',
        '- Cut shrinkage by a fifth after finding the cause in the data.',
        '',
        'PROJECTS',
        'Sales dashboard: built a dashboard in Excel and SQL to show daily sales by store.',
        'Open data volunteering tracker: cleaned a public data set and charted it in Tableau.',
        '',
        'CERTIFICATIONS',
        'Example Data Analytics Certificate, 2024',
        '',
        'EDUCATION',
        f'Springfield Community College {EM} AS Business Administration, 2012',
        '',
        'SKILLS',
        'Excel, SQL, Tableau, Inventory planning',
    ],
    'truth': {
        'name': 'Sam Sample', 'email': 'sam@example.com', 'phone': '+1 555 0100', 'location': 'Springfield, IL',
        'roles': [R('Store Operations Manager', 'Acme Co', 'Jan 2016', 'Aug 2024', 2)],
        'skills': ['Excel', 'SQL', 'Tableau', 'Inventory planning'], 'education': ['Springfield Community College'],
        'must_surface': ['Sales dashboard', 'Open data volunteering tracker', 'Example Data Analytics Certificate'],
    },
}

# ---- (f) two-column flattened, sidebar text interleaved ----------------------------------------------
F = {
    'lines': [
        'Sam Sample',
        'Data Analyst',
        'CONTACT',
        'sam@example.com',
        '+1 555 0100',
        'Springfield',
        'SKILLS',
        'SQL',
        'Excel',
        'Tableau',
        'EXPERIENCE',
        'Data Analyst',
        'Globex Example',
        f'2020 {DASH} Present',
        '- Built churn reports for the sales team.',
        'LANGUAGES',
        'English',
        'Spanish',
        '- Automated the monthly close checks.',
        'Junior Analyst',
        'Acme Co',
        f'2017 {DASH} 2020',
        '- Maintained the product price list.',
        'EDUCATION',
        'Springfield University',
        'BA Economics, 2017',
    ],
    'truth': {
        'name': 'Sam Sample', 'email': 'sam@example.com', 'phone': '+1 555 0100', 'location': 'Springfield',
        'roles': [R('Data Analyst', 'Globex Example', '2020', '', 2), R('Junior Analyst', 'Acme Co', '2017', '2020', 1)],
        'skills': ['SQL', 'Excel', 'Tableau'], 'education': ['Springfield University'],
        'must_surface': ['English', 'Spanish'],
    },
}


# ---- (g) roles without an Experience heading ---------------------------------------------------------
G1 = {  # heading the extractor does not list as Experience by name: 'Career'
    'lines': [
        'Robin Example',
        'Springfield | robin@example.com | +1 555 0100',
        '',
        'Career',
        f'Senior Engineer, Example Corp, 2019 {DASH} Present',
        '- Built the deploy pipeline.',
        '- Cut build times.',
        f'Engineer, Sample Labs, 2014 {DASH} 2019',
        '- Wrote the scheduler.',
        '',
        'Education',
        'BSc Computer Science, Springfield University, 2014',
    ],
    'truth': {
        'name': 'Robin Example', 'email': 'robin@example.com', 'phone': '+1 555 0100', 'location': 'Springfield',
        'roles': [R('Senior Engineer', 'Example Corp', '2019', '', 2), R('Engineer', 'Sample Labs', '2014', '2019', 1)],
        'education': ['Springfield University'],
    },
}
G2 = {  # no headings at all: just the dated entries
    'lines': [
        'Jordan Placeholder',
        'jordan@example.com | +1 555 0100 | Springfield',
        '',
        'Staff Engineer',
        'Globex Example',
        f'March 2019 {DASH} Present',
        '- Led the move to services.',
        '- Mentored six engineers.',
        '',
        'Engineer',
        'Initech Example',
        f'June 2015 {DASH} February 2019',
        '- Owned the billing export.',
    ],
    'truth': {
        'name': 'Jordan Placeholder', 'email': 'jordan@example.com', 'phone': '+1 555 0100', 'location': 'Springfield',
        'roles': [R('Staff Engineer', 'Globex Example', 'March 2019', '', 2),
                  R('Engineer', 'Initech Example', 'June 2015', 'February 2019', 1)],
    },
}
G3 = {  # an unknown heading: the roles are found by their dates, the heading text is listed
    'lines': [
        'Sam Sample',
        'sam@example.com',
        '+1 555 0100',
        'Springfield',
        '',
        'My working life',
        f'Data Analyst {EM} Globex Example (2020 {DASH} Present)',
        '- Built churn reports.',
        f'Junior Analyst {EM} Acme Co (2017 {DASH} 2020)',
        '- Maintained the price list.',
    ],
    'truth': {
        'name': 'Sam Sample', 'email': 'sam@example.com', 'phone': '+1 555 0100', 'location': 'Springfield',
        'roles': [R('Data Analyst', 'Globex Example', '2020', '', 1), R('Junior Analyst', 'Acme Co', '2017', '2020', 1)],
        'must_surface': ['My working life'],
    },
}
G4 = {  # no headings and no dates: nothing can be placed, so the text is listed as experience?
    'lines': [
        'Robin Example',
        'robin@example.com',
        '+1 555 0100',
        'Springfield',
        '',
        'I worked at Example Corp as an engineer and built the deploy pipeline.',
        'Before that I wrote scheduling software at Sample Labs.',
    ],
    'truth': {
        'name': 'Robin Example', 'email': 'robin@example.com', 'phone': '+1 555 0100', 'location': 'Springfield',
        'roles': [], 'must_surface': ['Example Corp', 'Sample Labs'], 'unplaced_section': 'experience?',
    },
}

# ---- (h) one date, not a range -----------------------------------------------------------------------
H = {
    'lines': [
        'Robin Example',
        'Springfield | robin@example.com | +1 555 0100',
        '',
        'EXPERIENCE',
        f'Consultant {EM} Globex Example, since 2021',
        '- Reviewed data pipelines for clients.',
        'Analyst, Acme Co, 2019',
        '- Maintained the price list.',
        'Intern, Initech Example (Summer 2018)',
        '- Wrote test scripts.',
        'Developer, Sample Labs, Mar 2015',
        '- Built the lab booking page.',
        'Support Lead, Example Corp, Present',
        '- Ran the help desk rota.',
        'Technician',
        'Globex Example',
        '2012',
        '- Repaired lab equipment.',
    ],
    'truth': {
        'name': 'Robin Example', 'email': 'robin@example.com', 'phone': '+1 555 0100', 'location': 'Springfield',
        'roles': [R('Consultant', 'Globex Example', '2021', '', 1), R('Analyst', 'Acme Co', '2019', '', 1),
                  R('Intern', 'Initech Example', 'Summer 2018', '', 1), R('Developer', 'Sample Labs', 'Mar 2015', '', 1),
                  R('Support Lead', 'Example Corp', '', '', 1), R('Technician', 'Globex Example', '2012', '', 1)],
    },
}

# ---- (k) two-column flattened, sidebar block first, name after it ------------------------------------
K = {
    'lines': [
        'CONTACT', 'sam@example.com', '+1 555 0100', 'Springfield',
        'SKILLS', 'SQL', 'Excel', 'Tableau',
        'LANGUAGES', 'English', 'Spanish',
        'Sam Sample', 'Data Analyst',
        'EXPERIENCE',
        'Data Analyst', 'Globex Example', f'2020 {DASH} Present',
        '- Built churn reports for the sales team.',
        '- Automated the monthly close checks.',
        'Junior Analyst', 'Acme Co', f'2017 {DASH} 2020',
        '- Maintained the product price list.',
        'EDUCATION', 'Springfield University', 'BA Economics, 2017',
    ],
    'truth': {
        'name': 'Sam Sample', 'email': 'sam@example.com', 'phone': '+1 555 0100', 'location': 'Springfield',
        'roles': [R('Data Analyst', 'Globex Example', '2020', '', 2), R('Junior Analyst', 'Acme Co', '2017', '2020', 1)],
        'skills': ['SQL', 'Excel', 'Tableau'], 'education': ['Springfield University'],
        'must_surface': ['English', 'Spanish'],
    },
}

# ---- (i) two-column flattened line by line: left, right, left, right ----------------------------------
LEFT = ['CONTACT', 'sam@example.com', '+1 555 0100', 'Springfield', 'SKILLS', 'SQL', 'Excel', 'Tableau',
        'LANGUAGES', 'English', 'Spanish']
RIGHT = ['EXPERIENCE', 'Data Analyst', 'Globex Example', f'2020 {DASH} Present',
         '- Built churn reports for the sales team.', '- Automated the monthly close checks.',
         'Junior Analyst', 'Acme Co', f'2017 {DASH} 2020', '- Maintained the product price list.',
         'EDUCATION', 'Springfield University', 'BA Economics, 2017']
INTERLEAVED = [x for pair in zip(LEFT + [''] * (len(RIGHT) - len(LEFT)), RIGHT) for x in pair if x]
TWOCOL_TRUTH = {
    'name': '', 'email': 'sam@example.com', 'phone': '+1 555 0100', 'location': 'Springfield',
    'roles': [R('Data Analyst', 'Globex Example', '2020', '', 2), R('Junior Analyst', 'Acme Co', '2017', '2020', 1)],
    'skills': ['SQL', 'Excel', 'Tableau'], 'education': ['Springfield University'],
    'must_surface': ['English', 'Spanish'],
}
HARD = {'twocol-interleaved': {'lines': INTERLEAVED, 'truth': {k: v for k, v in TWOCOL_TRUTH.items() if k != 'name'}}}

# ---- (l) a real PDF, two columns written row by row (how a word processor lays it out) ----------------
PDF_LEFT = ['Sam Sample', 'Data Analyst', 'CONTACT', 'sam@example.com', '+1 555 0100', 'Springfield',
            'SKILLS', 'SQL', 'Excel', 'Tableau', 'LANGUAGES', 'English', 'Spanish']
PDF_RIGHT = ['', '', 'EXPERIENCE', 'Data Analyst', 'Globex Example', f'2020 {DASH} Present',
             '- Built churn reports for the sales team.', '- Automated the monthly close checks.',
             'Junior Analyst', 'Acme Co', f'2017 {DASH} 2020', '- Maintained the product price list.',
             '', 'EDUCATION', 'Springfield University', 'BA Economics, 2017']
PDF_TRUTH = {
    'name': 'Sam Sample', 'email': 'sam@example.com', 'phone': '+1 555 0100', 'location': 'Springfield',
    'roles': [R('Data Analyst', 'Globex Example', '2020', '', 2), R('Junior Analyst', 'Acme Co', '2017', '2020', 1)],
    'skills': ['SQL', 'Excel', 'Tableau'], 'education': ['Springfield University'],
    'must_surface': ['English', 'Spanish'],
}


def make_pdf_columns(left, right):
    """A one-page PDF with two text columns, each row written left cell then right cell (Helvetica, absolute positions)."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import make_fixtures
    esc = make_fixtures._pdf_escape
    parts = ['BT', '/F1 11 Tf']
    y = 780
    for i in range(max(len(left), len(right))):
        for x, col in ((56, left), (320, right)):
            if i < len(col) and col[i]:
                parts.append('1 0 0 1 %d %d Tm (%s) Tj' % (x, y, esc(col[i])))
        y -= 16
    parts.append('ET')
    stream = '\n'.join(parts).encode('cp1252', 'replace')
    objs = [
        b'<< /Type /Catalog /Pages 2 0 R >>',
        b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
        b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 842] /Contents 4 0 R '
        b'/Resources << /Font << /F1 5 0 R >> >> >>',
        b'<< /Length %d >>\nstream\n' % len(stream) + stream + b'\nendstream',
        b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>',
    ]
    out = bytearray(b'%PDF-1.4\n')
    offsets = []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += b'%d 0 obj\n' % i + o + b'\nendobj\n'
    xref = len(out)
    out += b'xref\n0 %d\n0000000000 65535 f \n' % (len(objs) + 1)
    for off in offsets:
        out += b'%010d 00000 n \n' % off
    out += b'trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n' % (len(objs) + 1, xref)
    return bytes(out)


RESUMES = {'a-company-first': A, 'b-three-lines': B, 'c-tabs': C, 'd-skills-heavy': D, 'e-career-changer': E,
           'f-two-column': F, 'g1-career-heading': G1, 'g2-no-headings': G2, 'g3-unknown-heading': G3,
           'g4-no-dates': G4, 'h-single-dates': H, 'k-sidebar-first': K}

# ---- LinkedIn 'Save to PDF' style text ---------------------------------------------------------------
LINKEDIN = [
    'Contact',
    'robin@example.com',
    'profile.example.com/in/robin-',
    'example (LinkedIn)',
    'Top Skills',
    'Python',
    'Distributed Systems',
    'Mentoring',
    'Languages',
    'English (Native or Bilingual)',
    'Certifications',
    'Example Cloud Practitioner',
    'Robin Example',
    'Senior Platform Engineer at Example Corp',
    'Springfield',
    'Summary',
    'Platform engineer who builds reliable internal tools and likes',
    'deleting code more than writing it.',
    'Experience',
    'Example Corp',
    '5 years 2 months',
    'Senior Platform Engineer',
    'October 2021 - Present (5 years 2 months)',
    'Springfield',
    'Built the deploy pipeline used by twelve teams and cut the',
    'median build time by forty percent.',
    'Page 1 of 2',
    'Platform Engineer',
    'January 2020 - September 2021 (1 year 9 months)',
    'Springfield',
    'Ran the build servers.',
    'Sample Labs',
    'Engineer',
    'June 2015 - December 2019 (4 years 7 months)',
    'Springfield',
    'Wrote the lab scheduling service.',
    'Education',
    'Springfield University',
    'Bachelor of Science, Computer Science \u00b7 (2011 - 2015)',
    'Page 2 of 2',
]
LINKEDIN_TRUTH = {
    'name': 'Robin Example', 'email': 'robin@example.com', 'location': 'Springfield',
    'roles': [R('Senior Platform Engineer', 'Example Corp', 'October 2021', '', 1),
              R('Platform Engineer', 'Example Corp', 'January 2020', 'September 2021', 1),
              R('Engineer', 'Sample Labs', 'June 2015', 'December 2019', 1)],
    'skills': ['Python', 'Distributed Systems', 'Mentoring'], 'education': ['Springfield University'],
}

POSITIONS_CSV = (
    'Company Name,Title,Description,Location,Started On,Finished On\n'
    '"Example Corp","Senior Engineer, Platform","- Built the deploy pipeline, used by twelve teams.\n'
    '- Said ""no"" to three risky migrations,\nand wrote down why.",Springfield,Jan 2020,\n'
    '"Sample Labs, Inc.",Engineer,"Wrote the lab scheduling service.\nRan the on-call rota.",Springfield,Jun 2015,Dec 2019\n'
    'Initech Example,Intern,,"Springfield, IL",Jun 2014,Aug 2014\n'
)
POSITIONS_TRUTH = {
    'roles': [R('Senior Engineer, Platform', 'Example Corp', 'Jan 2020', '', 2),
              R('Engineer', 'Sample Labs, Inc.', 'Jun 2015', 'Dec 2019', 2),
              R('Intern', 'Initech Example', 'Jun 2014', 'Aug 2014', 0)],
}


# ---- postings (messy, as pasted from a job page) and two profiles ------------------------------------

POSTINGS = {
    'p1-backend-example-corp': (
        'Example Corp', 'Senior Backend Engineer',
        """Senior Backend Engineer

About us
Example Corp is a fast-growing, mission-driven company on a journey to change how people pay their bills. We are a family of passionate builders who work hard and play hard. Our culture is built on trust.

What you'll do
- Design and run the services behind our payments API
- Review code and mentor engineers
- Take part in the on-call rotation

What you'll need
- 5+ years of experience building backend services in Python or Go
- Strong knowledge of PostgreSQL and relational data modelling
- Experience with Kafka or a similar message queue
- Excellent communication skills

Nice to have
- Kubernetes
- Terraform

Benefits
- Competitive salary and equity
- Unlimited paid time off
- Free lunch on Fridays

Example Corp is an equal opportunity employer.
"""),
    'p2-analyst-sample-labs': (
        'Sample Labs', 'Data Analyst',
        """Data Analyst - Sample Labs

Sample Labs turns lab data into decisions. Join a small team in Springfield.

Responsibilities
\u2013 Build weekly dashboards for lab managers
\u2013 Answer ad hoc questions with SQL

Requirements
\u2013 Proficiency in SQL
\u2013 Experience building dashboards in Tableau or a similar tool
\u2013 Comfortable with Excel
\u2013 2+ years of experience analysing data

Perks
\u2013 Health cover
\u2013 Learning budget
"""),
    'p3-java-prose-acme': (
        'Acme Co', 'Java Developer',
        """Java Developer at Acme Co

Acme Co builds point of sale software for small shops. We are looking for a Java Developer to join our team in Springfield. You will have at least three years of experience with Java and Spring, a good grasp of SQL, and the habit of writing tests as you go. Experience with Docker is a plus. We offer flexible hours, a pension plan and twenty five days of holiday. Send us a note about the best thing you have built.
"""),
    'p4-staff-data-engineer-initech': (
        'Initech Example', 'Staff Data Engineer',
        """Staff Data Engineer
Initech Example, Springfield

We move a lot of data. We need someone who has done it before.

Responsibilities:
* Own the data platform roadmap
* Lead a team of six engineers

Who you are
* 15+ years of professional experience in data engineering
* Deep experience with Spark and Airflow
* Hands-on with AWS
* Proven record of mentoring staff

What we offer
* Remote friendly
* Generous parental leave
"""),
    'p5-junior-frontend-globex': (
        'Globex Example', 'Junior Frontend Developer',
        """JUNIOR FRONTEND DEVELOPER (Globex Example)

WHO WE ARE
Globex Example makes storefront tools.

WHAT YOU'LL BRING
\u00b7 Proficiency in JavaScript, TypeScript and React
\u00b7 CSS and HTML fundamentals
\u00b7 Eye for design

BONUS POINTS
\u00b7 Experience with Figma
"""),
    'p6-bi-analyst-initech': (
        'Initech Example', 'Business Intelligence Analyst',
        """Business Intelligence Analyst

Initech Example is hiring a Business Intelligence Analyst. You have 3 years of experience analysing data and presenting it to non-technical teams. You write SQL every day and build reports in Tableau. Knowledge of Python is preferred. We are an equal opportunity employer and offer a full benefits package.
"""),
}


def _profile(name, email, roles, skills, edu, summary, prefs=None):
    prof = {
        'schema_version': 1,
        'contact': {'name': name, 'email': email, 'phone': '+1 555 0100', 'location': 'Springfield', 'links': []},
        'summary': summary, 'roles': [], 'skills': [], 'education': [], 'stories': [], 'answers': [],
        'preferences': {'home_location': {'city': 'Springfield', 'region': '', 'country': '', 'city_pattern': ''},
                        'locations': [], 'seniority_floor': '', 'comp_floor': None, 'comp_currency': '', 'role_family': '',
                        'languages': [], 'branch_ranks': {}, 'branch_weights': {},
                        'skip_lists': {'companies': [], 'titles': [], 'keywords': []}, 'scoring_axes': []},
    }
    for i, (title, company, start, end, bullets) in enumerate(roles, 1):
        prof['roles'].append({'id': 'role-%d' % i, 'company': company, 'title': title, 'start': start, 'end': end,
                              'location': 'Springfield',
                              'bullets': [{'id': 'role-%d-b%d' % (i, j), 'text': t, 'flagship': False}
                                          for j, t in enumerate(bullets, 1)]})
    for i, n in enumerate(skills, 1):
        prof['skills'].append({'id': 'skill-%d' % i, 'name': n, 'category': ''})
    for i, (school, degree, st, en) in enumerate(edu, 1):
        prof['education'].append({'id': 'edu-%d' % i, 'school': school, 'degree': degree, 'start': st, 'end': en})
    if prefs:
        prof['preferences'].update(prefs)
    return prof


PROFILES = {
    'profile-backend': _profile(
        'Robin Example', 'robin@example.com',
        [('Senior Engineer', 'Example Corp', '2019-01', '',
          ['Built the deploy pipeline used by twelve teams, written in Python and Go.',
           'Moved the orders data model onto PostgreSQL and cut query time by half.',
           'Mentored four engineers and ran the on-call rota.']),
         ('Engineer', 'Sample Labs', '2014-06', '2019-01',
          ['Wrote the lab scheduling service in Java.', 'Added a Kafka queue between intake and reporting.'])],
        ['Python', 'Go', 'Java', 'PostgreSQL', 'Kafka', 'Docker', 'Mentoring'],
        [('Springfield University', 'BSc Computer Science', '2010', '2014')],
        'Backend engineer who builds reliable services.'),
    'profile-analyst': _profile(
        'Sam Sample', 'sam@example.com',
        [('Store Operations Manager', 'Acme Co', '2016-01', '2024-08',
          ['Tracked weekly stock levels in Excel for a nine person team.',
           'Cut shrinkage by a fifth after finding the cause in the sales data.']),
         ('Sales Assistant', 'Globex Example', '2012-06', '2015-12', ['Served customers and balanced the till.'])],
        ['Excel', 'SQL', 'Tableau'],
        [('Springfield Community College', 'AS Business Administration', '2010', '2012')],
        'Retail operations manager moving into data analysis.'),
}


# ---- writers -----------------------------------------------------------------------------------------

def make_docx(lines):
    """tools/make_fixtures.make_docx, then each tab character becomes a real Word tab element."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import make_fixtures
    src = zipfile.ZipFile(io.BytesIO(make_fixtures.make_docx(lines)))
    members = []
    for info in src.infolist():
        data = src.read(info)
        if info.filename == 'word/document.xml':
            data = data.decode('utf-8').replace('\t', '</w:t></w:r><w:r><w:tab/></w:r><w:r><w:t xml:space="preserve">').encode('utf-8')
        members.append((info.filename, data))
    return make_fixtures._zip(members)


def main(argv):
    out = Path(argv[1]) if len(argv) > 1 else OUT
    out.mkdir(parents=True, exist_ok=True)
    truth = {}
    for key, r in RESUMES.items():
        txt = [('\u2022 ' + ln[2:]) if ln.startswith('- ') and key in ('a-company-first', 'c-tabs', 'f-two-column') else ln
               for ln in r['lines']]
        (out / ('resume-%s.txt' % key)).write_bytes(('\n'.join(txt) + '\n').encode('utf-8'))
        (out / ('resume-%s.docx' % key)).write_bytes(make_docx(r['lines']))
        truth['resume-' + key] = r['truth']
    for key, r in HARD.items():
        (out / (key + '.txt')).write_bytes(('\n'.join(r['lines']) + '\n').encode('utf-8'))
        truth[key] = r['truth']
    (out / 'pdf-two-column-rows.pdf').write_bytes(make_pdf_columns(PDF_LEFT, PDF_RIGHT))
    truth['pdf-two-column-rows'] = PDF_TRUTH
    (out / 'linkedin-save-to-pdf.txt').write_bytes(('\n'.join(LINKEDIN) + '\n').encode('utf-8'))
    truth['linkedin-save-to-pdf'] = LINKEDIN_TRUTH
    (out / 'Positions.csv').write_bytes(POSITIONS_CSV.encode('utf-8'))
    truth['Positions'] = POSITIONS_TRUTH
    (out / 'postings').mkdir(exist_ok=True)
    for key, (company, title, text) in POSTINGS.items():
        (out / 'postings' / (key + '.txt')).write_bytes(text.encode('utf-8'))
    for key, prof in PROFILES.items():
        (out / (key + '.json')).write_text(json.dumps(prof, indent=1) + '\n', encoding='utf-8')
    (out / 'truth.json').write_text(json.dumps(truth, indent=1, ensure_ascii=False) + '\n', encoding='utf-8')
    print('wrote rehearsal fixtures to %s' % out)
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
