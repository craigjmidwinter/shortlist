"""FIX-AUDIT2 bundle A: nothing KB-internal or broken prints. Invented data only (Robin Example, Example Corp,
Sample Labs, Springfield).

1  A file's title or subtitle is never a headline; a headline comes only from a line written as one.
2  A contact field takes only an email, phone, web address or place: a bare date is never contact.
3  A notes-shaped section (notes words, or prose about the file or a branch) goes to Not imported, with its
   heading and count, never into Projects.
7  A review line over the cap is never stored cut: it is kept whole and marked over cap.
15 Two files' copies of one job (same company, overlapping dates) become one role.
4  The same bullet under two roles prints once, on the newer role (tailor and fill).
5  A project named like a role's company is not also a project: the role keeps its lines.
6  An education status line such as "(Incomplete)" is kept and printed.
"""
try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from core import extract, kb_import, render_resume, tailor

MASTER = """# Robin Example
## Master resume — all roles, long form
Last updated 2026-11-02
robin@example.com | +1 555 0100 | Springfield

## Headline
Platform engineer for data tooling

## Summary
Platform engineer who builds the data tooling small teams rely on.

## Experience
### Staff Engineer — Example Corp (2019 – 2024)
- Led the move of 40 services to one deploy pipeline, cutting release time from days to hours.
- Built the on-call handbook used by six teams.

### Software Engineer — Sample Labs (2015 – 2019)
- Wrote the billing export used by every customer.

## Projects
### Ledgerkit
- Open-source ledger checker with 200 users.
### Sample Labs
- Rebuilt the billing export as a product.

## Positioning
- Lead with platform work; keep billing as the second story.
- This file is the long form; the site branch trims it.

## Education
### Example University
BSc Computer Science, 2004 – 2007
- (Incomplete)

## Product notes
- Example Corp deploy tool: pitch as internal product.

## Product
- The site branch drops this section.
"""

SITE = """# Robin Example — site resume
_Version for the website, 2026-10_

## Contact
- Email: robin@example.com
- Updated: 2026-10-01

## Experience
### Staff Engineer — Example Corp (2019 – 2023)
- Led the move of 40 services to one deploy pipeline, cutting release time from days to hours.
- Mentored four engineers to senior.
### Staff Software Engineer — Example Corp (2020 – 2024)
- Ran quarterly reliability reviews.
"""


def load(*files):
    return kb_import.import_kb([(n, t.encode('utf-8')) for n, t in files])


def page_lines(prof):
    """The lines a classic resume of the whole profile puts on the page."""
    p = {k: v for k, v in prof.items() if k != 'ledger'}
    return render_resume.source_lines(tailor.draft_to_profile(tailor.whole_draft(p), p))


class BundleA(unittest.TestCase):
    def setUp(self):
        self.draft, self.unplaced = load(('master-resume.md', MASTER), ('site-resume.md', SITE))
        self.lines = page_lines(self.draft)
        self.text = '\n'.join(self.lines)

    # 1 -----------------------------------------------------------------------------------------------------
    def test_1_file_title_and_subtitle_are_never_headlines(self):
        heads = [h['text'] for h in self.draft.get('headlines') or []]
        self.assertEqual(heads, ['Platform engineer for data tooling'])
        for t in ('Master resume', 'Version for the website', 'site resume'):
            self.assertNotIn(t, self.text)
        self.assertIn({'section': 'Header', 'text': 'Version for the website, 2026-10'}, self.unplaced)

    def test_1_line_under_the_name_is_listed_not_made_a_headline(self):
        d, un = load(('generic.md', '# Robin Example\nMaster resume, every role\nrobin@example.com\n\n'
                                    '## Experience\n### Staff Engineer — Example Corp (2019 – 2024)\n- Led a team of six.\n'))
        self.assertNotIn('headlines', d)
        self.assertIn({'section': 'Header', 'text': 'Master resume, every role'}, un)

    # 2 -----------------------------------------------------------------------------------------------------
    def test_2_a_bare_date_is_never_contact(self):
        c = self.draft['contact']
        self.assertEqual((c['email'], c['phone'], c['location']), ('robin@example.com', '+1 555 0100', 'Springfield'))
        for date in ('2026-11-02', '2026-10-01', 'Last updated'):
            self.assertNotIn(date, ' '.join(str(v) for v in c.values()))
            self.assertNotIn(date, self.text)

    def test_2_phone_shape_refuses_dates_and_year_ranges(self):
        for t in ('2026-11-02', '02/11/2026', '2019 - 2024', '2019 – 2024'):
            self.assertIsNone(extract.phone_in(t), t)
        self.assertEqual(extract.phone_in('call +1 555 0100').group(0), '+1 555 0100')
        self.assertEqual(extract._contact_from(['robin@example.com | 2026-11-02'])['phone'], '')

    # 3 -----------------------------------------------------------------------------------------------------
    def test_3_notes_blocks_go_to_not_imported_with_heading_and_count(self):
        names = [p['name'] for p in self.draft.get('projects') or []]
        self.assertEqual(names, ['Ledgerkit'])
        note = next(u['text'] for u in self.unplaced if u['section'] == 'Not imported')
        for part in ('Positioning (master-resume.md): 2 lines', 'Product notes (master-resume.md): 1 line',
                     'Product (master-resume.md): 1 line'):
            self.assertIn(part, note)
        for t in ('Lead with platform work', 'This file is the long form', 'pitch as internal product', 'site branch'):
            self.assertNotIn(t, self.text)
            self.assertFalse(any(t in u['text'] for u in self.unplaced if u['section'] != 'Not imported'), t)

    def test_3_a_real_product_section_is_still_a_project(self):
        d, _ = load(('r.md', '# Robin Example\n## Product\n- Shipped the Example Corp deploy tool to 40 teams in 2022.\n'))
        self.assertEqual([p['name'] for p in d['projects']], ['Product'])

    # 7 -----------------------------------------------------------------------------------------------------
    def test_7_an_over_cap_line_is_kept_whole_and_marked(self):
        long = 'Spoke at the Springfield data meetup about ' + ', '.join('topic %d' % i for i in range(60)) + '.'
        self.assertGreater(len(long), extract.MAX_REVIEW_TEXT)
        d, un = load(('r.md', '# Robin Example\nrobin@example.com\n## Talks and writing\n' + long + '\n'))
        got = [u for u in un if u['text'].startswith('Spoke at')]
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]['text'], long)
        self.assertTrue(got[0]['over_cap'])
        self.assertTrue(got[0]['section'].endswith('over cap'))
        short = extract.review_lines([{'section': 'Header', 'text': 'Springfield'}])
        self.assertEqual(short, [{'section': 'Header', 'text': 'Springfield'}])

    def test_7_the_resume_reader_keeps_long_lines_whole_too(self):
        long = 'Volunteered ' + 'every weekend at the Springfield food bank and ' * 12 + 'kept the rota.'
        _d, un = extract.extract_files_report([('r.txt', ('Robin Example\nrobin@example.com\n\nInterests\n' + long + '\n').encode())])
        self.assertIn(long, [u['text'] for u in un])

    # 15 ----------------------------------------------------------------------------------------------------
    def test_15_two_files_copies_of_one_job_become_one_role(self):
        corp = [r for r in self.draft['roles'] if r['company'] == 'Example Corp']
        self.assertEqual(len(corp), 1)
        r = corp[0]
        self.assertEqual((r['title'], r['start'], r['end']), ('Staff Engineer', '2019', '2024'))   # the master leads
        self.assertEqual([b['text'] for b in r['bullets']], [
            'Led the move of 40 services to one deploy pipeline, cutting release time from days to hours.',
            'Built the on-call handbook used by six teams.',
            'Mentored four engineers to senior.',
            'Ran quarterly reliability reviews.'])

    def test_15_within_one_file_and_for_a_promotion_roles_stay_apart(self):
        one = ('# Robin Example\n## Experience\n### Staff Engineer — Example Corp (2019 – 2022)\n- Led a team of six.\n'
               '### Engineering Manager — Example Corp (2021 – 2024)\n- Hired four engineers.\n')
        d, _ = load(('a.md', one))
        self.assertEqual(len(d['roles']), 2)
        promo = ('# Robin Example\n## Experience\n### Senior Engineer — Example Corp (2016 – 2019)\n- Ran the billing migration.\n')
        d, _ = load(('a.md', one), ('b.md', promo))
        self.assertEqual(sorted(r['title'] for r in d['roles']), ['Engineering Manager', 'Senior Engineer', 'Staff Engineer'])

    # 4 -----------------------------------------------------------------------------------------------------
    def test_4_no_bullet_prints_under_two_roles(self):
        bullets = [l for l in self.lines if l.startswith(('Led ', 'Built ', 'Wrote ', 'Mentored ', 'Ran ', 'Open-'))]
        self.assertEqual(len(bullets), len(set(bullets)))

    def profile_with_copy(self):
        return {'contact': {'name': 'Robin Example'}, 'summary': '', 'skills': [], 'education': [], 'roles': [
            {'id': 'role-1', 'company': 'Example Corp', 'title': 'Staff Engineer', 'start': '2019', 'end': '', 'location': '',
             'bullets': [{'id': 'role-1-b1', 'text': 'Cut paging volume by 40%.'},
                         {'id': 'role-1-b2', 'text': 'Ran quarterly game days.'}]},
            {'id': 'role-2', 'company': 'Sample Labs', 'title': 'Engineer', 'start': '2015', 'end': '2019', 'location': '',
             'bullets': [{'id': 'role-2-b1', 'text': 'Cut paging volume by 40% .'},
                         {'id': 'role-2-b2', 'text': 'Wrote the billing export.'}]}]}

    def test_4_the_copy_on_the_newer_role_stays(self):
        p = self.profile_with_copy()
        d = tailor.whole_draft(p)
        got = {r['role_id']: [b['text'] for b in r['bullets']] for r in d.roles}
        self.assertEqual(got, {'role-1': ['Cut paging volume by 40%.', 'Ran quarterly game days.'],
                               'role-2': ['Wrote the billing export.']})
        # a draft that holds both copies (a saved one, or a reply) prints the line once, on the newer role
        both = tailor.Draft(roles=[{'role_id': 'role-2', 'bullets': [{'text': 'Cut paging volume by 40% .', 'cites': ['role-2-b1']}]},
                                   {'role_id': 'role-1', 'bullets': [{'text': 'Cut paging volume by 40%.', 'cites': ['role-1-b1']}]}])
        shown = tailor.draft_to_profile(both, p)
        self.assertEqual([(r['id'], [b['text'] for b in r['bullets']]) for r in shown['roles']],
                         [('role-1', ['Cut paging volume by 40%.'])])

    def test_4_fill_never_adds_a_line_already_on_the_page_or_held_by_a_newer_role(self):
        p = self.profile_with_copy()
        d = tailor.Draft(roles=[{'role_id': 'role-1', 'bullets': [{'text': 'Ran quarterly game days.', 'cites': ['role-1-b2']}]}])
        ids = [item['id'] for kind, _rid, item in tailor.fill_candidates(d, p) if kind == 'bullet']
        self.assertIn('role-1-b1', ids)
        self.assertNotIn('role-2-b1', ids)
        d.roles[0]['bullets'].append({'text': 'Cut paging volume by 40%.', 'cites': ['role-1-b1']})
        ids = [item['id'] for kind, _rid, item in tailor.fill_candidates(d, p) if kind == 'bullet']
        self.assertEqual(ids, ['role-2-b2'])

    # 5 -----------------------------------------------------------------------------------------------------
    def test_5_a_project_named_like_a_role_is_not_printed_twice(self):
        self.assertNotIn('Sample Labs', [p['name'] for p in self.draft.get('projects') or []])
        labs = next(r for r in self.draft['roles'] if r['company'] == 'Sample Labs')
        self.assertIn('Rebuilt the billing export as a product.', [b['text'] for b in labs['bullets']])
        self.assertTrue(any(u['section'] == 'Project kept as a role' for u in self.unplaced))
        # a profile saved before this fix: the role prints, the project does not
        p = self.profile_with_copy()
        p['projects'] = [{'id': 'project-1', 'name': 'Sample Labs', 'url': '', 'bullets': [{'id': 'project-1-b1', 'text': 'A product.'}]},
                         {'id': 'project-2', 'name': 'Ledgerkit', 'url': '', 'bullets': [{'id': 'project-2-b1', 'text': 'A tool.'}]}]
        self.assertEqual([x['name'] for x in tailor.shown_projects(tailor.whole_draft(p), p)], ['Ledgerkit'])

    # 6 -----------------------------------------------------------------------------------------------------
    def test_6_incomplete_status_is_kept_and_printed(self):
        self.assertEqual([(e['school'], e['degree'], e.get('status')) for e in self.draft['education']],
                         [('Example University', 'BSc Computer Science', 'Incomplete')])
        self.assertIn('BSc Computer Science (Incomplete)', self.lines)

    def test_6_status_line_shapes(self):
        for tail in ('- (Incomplete)\n', 'Status: Incomplete\n', '- Status: in progress\n'):
            d, _ = load(('r.md', '# Robin Example\nrobin@example.com\n## Education\n- BSc Computer Science, Example University, 2004 – 2007\n' + tail))
            self.assertEqual(len(d['education']), 1, tail)
            self.assertTrue(d['education'][0].get('status'), tail)


if __name__ == '__main__':
    unittest.main()
