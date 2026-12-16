"""FIX-A2: the two knowledge-base import bars and the ats_gate rule. Invented data only (Robin Example, Example Corp,
Sample Labs, Springfield).

1 Only the master file's labelled headline can be the default headline. A labelled line in a variant file
  (generic/..., site) is the person's own words, so it is offered as an alternative, never as the default; an
  unlabelled line under a title is never a headline at all.
2 A section bound for Projects by its heading alone ("Product") is notes when prose lines (not list lines, not
  'Label: value', not a dates line) are at least half of its lines, a tie included; a year or a date range never
  vetoes that. It goes to Not imported with its heading and count. A name, dates and list lines stay a project.
3 The ats_gate mixes-skill check counts a skill only outside the bullet's own text.
4 The gate checks the fitted profile: a bullet the fit took off is never 'missing'.
"""
try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tools'))
from core import kb_import, tailor
import ats_gate

ROLE = '## Experience\n### Staff Engineer — Example Corp (2019 – 2024)\n- Led a team of six engineers.\n'


def load(*files):
    return kb_import.import_kb([(n, t.encode('utf-8')) for n, t in files])


def heads(draft):
    return [h['text'] for h in draft.get('headlines') or []]


class DefaultHeadline(unittest.TestCase):
    def test_only_the_masters_labelled_line_is_the_default(self):
        d, un = load(('master-resume.md', '# Robin Example\nHeadline: Platform engineer for data tooling\n'
                                          'robin@example.com\n\n' + ROLE),
                     ('generic/leadership.md', '# Robin Example\nEngineering leader who grows calm teams\n\n' + ROLE))
        self.assertEqual(heads(d), ['Platform engineer for data tooling'])
        self.assertIn({'section': 'Header', 'text': 'Engineering leader who grows calm teams'}, un)

    def test_a_variants_labelled_line_is_an_alternative_after_the_masters(self):
        d, _ = load(('generic/leadership.md', '# Robin Example\nTagline: Engineering leader who grows calm teams\n\n' + ROLE),
                    ('master-resume.md', '# Robin Example\nHeadline: Platform engineer for data tooling\n\n' + ROLE))
        self.assertEqual(heads(d), ['Platform engineer for data tooling', 'Engineering leader who grows calm teams'])

    def test_a_variants_line_is_never_the_default_alone(self):
        for variant in ('# Robin Example\nTagline: Engineering leader who grows calm teams\n\n',
                        '# Robin Example\n## Tagline\nEngineering leader who grows calm teams\n\n'):
            with self.subTest(variant=variant):
                d, un = load(('master-resume.md', '# Robin Example\nPlatform engineer for data tooling\n\n' + ROLE),
                             ('generic/leadership.md', variant + ROLE))
                self.assertNotIn('headlines', d)     # the master's line is unlabelled; the variant's waits for the person
                self.assertIn({'section': 'Alternative headline', 'text': 'Engineering leader who grows calm teams'}, un)
                self.assertIn({'section': 'Header', 'text': 'Platform engineer for data tooling'}, un)

    def test_a_site_file_is_a_variant_and_a_lone_resume_is_its_own_master(self):
        d, un = load(('resume.md', '# Robin Example\nHeadline: Platform engineer for data tooling\n\n' + ROLE),
                     ('site-resume.md', '# Robin Example\nHeadline: Builder of calm platforms\n\n' + ROLE))
        self.assertEqual(heads(d), ['Platform engineer for data tooling', 'Builder of calm platforms'])
        d, _ = load(('resume.md', '# Robin Example\nHeadline: Platform engineer for data tooling\n\n' + ROLE))
        self.assertEqual(heads(d), ['Platform engineer for data tooling'])


class ProductSection(unittest.TestCase):
    def not_imported(self, un):
        return ' '.join(u['text'] for u in un if u['section'] == 'Not imported')

    def test_a_product_section_of_notes_prose_is_never_drafted(self):
        for body in ('The deploy tool is the story to lead with for platform roles.\n'
                     'It shows ownership of an internal product from idea to adoption.\n',
                     'Lead with the deploy tool when the role is about internal platforms.\n'
                     '- Shipped the deploy tool.\n'
                     'Keep it short on the site and longer in the master copy.\n',
                     '- Angle: internal product thinking\n- Shipped the deploy tool.\n'):
            with self.subTest(body=body):
                d, un = load(('master-resume.md', '# Robin Example\nrobin@example.com\n\n' + ROLE + '\n## Product\n' + body))
                self.assertNotIn('projects', d)
                self.assertRegex(self.not_imported(un), r'Product \(master-resume\.md\): \d lines?')
                self.assertFalse(any('deploy tool' in u['text'] for u in un if u['section'] != 'Not imported'))

    def test_a_real_product_section_is_still_a_project(self):
        d, _ = load(('master-resume.md', '# Robin Example\nrobin@example.com\n\n' + ROLE +
                     '\n## Product\nLedgerkit (2021 – 2023)\n- Built a CSV reconciliation tool used by 40 teams.\n'
                     '- Wrote the import engine.\n'))
        self.assertEqual([len(p['bullets']) for p in d['projects']], [2])
        self.assertIn('Built a CSV reconciliation tool used by 40 teams.', [b['text'] for b in d['projects'][0]['bullets']])

    def product(self, body):
        return load(('master-resume.md', '# Robin Example\nrobin@example.com\n\n' + ROLE + '\n## Product\n' + body))

    def test_t1_twenty_prose_lines_and_one_year_line_are_notes(self):
        prose = ['I keep coming back to the deploy tool as the clearest proof of product sense, point %d.' % i
                 for i in range(1, 21)]
        prose.insert(7, 'The first version went out to three teams in 2022 and spread from there.')
        d, un = self.product('\n'.join(prose) + '\n')
        self.assertNotIn('projects', d)
        self.assertIn('Product (master-resume.md): 21 lines', self.not_imported(un))
        self.assertFalse(any('deploy tool' in u['text'] or '2022' in u['text'] for u in un if u['section'] != 'Not imported'))

    def test_t2_a_name_dates_and_three_bullets_are_a_project(self):
        d, _ = self.product('Ledgerkit\n2021 – 2023\n- Built a CSV reconciliation tool used by 40 teams.\n'
                            '- Cut month-end close from five days to two.\n- Wrote the import engine.\n')
        self.assertEqual([len(p['bullets']) for p in d['projects']], [3])

    def test_t3_a_name_dates_two_bullets_and_a_short_prose_line_are_a_project(self):
        d, _ = self.product('Ledgerkit\n2021 – 2023\nA side project.\n- Built a CSV reconciliation tool used by 40 teams.\n'
                            '- Cut month-end close from five days to two.\n')
        self.assertEqual([len(p['bullets']) for p in d['projects']], [2])

    def test_t4_an_even_split_is_notes(self):
        d, un = self.product('The deploy tool is the product story for platform roles.\n'
                             'Keep it short on the site and longer in the master copy.\n'
                             '- Shipped the deploy tool to 40 teams.\n- Cut deploy time by half.\n')
        self.assertNotIn('projects', d)
        self.assertIn('Product (master-resume.md): 4 lines', self.not_imported(un))

    def test_prose_line_shapes(self):
        for raw, prose in (('- A list line is never prose, however long it runs on.', False),
                           ('Launched: 2022', False), ('Mar 2021 – Present', False), ('Ledgerkit (2021 – 2023)', False),
                           ('We ran it from 2021 – 2023 for the finance group.', True), ('A side project.', True)):
            with self.subTest(raw=raw):
                self.assertEqual(kb_import._prose_line(raw), prose)


PROFILE = {'skills': [{'id': 'skill-1', 'name': 'Python'}, {'id': 'skill-2', 'name': 'Kubernetes'}],
           'roles': [{'id': 'role-1', 'company': 'Example Corp', 'title': 'Staff Engineer', 'start': '2019', 'end': '2024',
                      'bullets': [{'id': 'b1', 'text': 'Built the billing service in Python for 40 teams at Example Corp.'},
                                  {'id': 'b2', 'text': 'Ran quarterly reliability reviews with the platform group.'}]}]}


class MixedSkill(unittest.TestCase):
    def test_a_bullet_that_names_a_skill_in_its_own_words_is_not_a_mix(self):
        text = '• Built the billing service in Python for 40 teams at Example Corp.\n'
        self.assertEqual(ats_gate.mixed_lines(text, PROFILE), [])

    def test_a_skill_beside_a_bullet_is_a_mix(self):
        for ln in ('• Ran quarterly reliability reviews with the platform group.      Kubernetes',
                   'Python   • Built the billing service in Python for 40 teams at Example Corp.',
                   '• Built the billing service in Python for 40 teams at Example Corp.   Kubernetes'):
            with self.subTest(line=ln):
                self.assertEqual(ats_gate.mixed_lines(ln + '\n', PROFILE), [ln])

    def test_lines_with_no_bullet_are_never_a_mix(self):
        self.assertEqual(ats_gate.mixed_lines('Skills\nPython, Kubernetes\n', PROFILE), [])


class FittedProfile(unittest.TestCase):
    def test_the_gate_checks_the_fitted_profile(self):
        prof = dict(PROFILE, contact={'name': 'Robin Example', 'email': 'robin@example.com'})
        whole = tailor.whole_draft(prof)
        fitted = tailor.Draft.from_dict(whole.to_dict())
        fitted.roles[0]['bullets'] = fitted.roles[0]['bullets'][:1]       # the fit took the second bullet off
        seen = {}

        def check(profile, pdf):
            seen['bullets'] = [b['text'] for r in profile['roles'] for b in r['bullets']]
            return []
        with mock.patch.object(tailor, 'fit_export', return_value=(fitted, None, 2)), \
                mock.patch.object(tailor, 'measured', return_value=None), \
                mock.patch.object(ats_gate.rr, 'export_pdf'), mock.patch.object(ats_gate, 'check', check):
            shown, problems = ats_gate.gate_profile(prof, 'unused.pdf')
        self.assertEqual(problems, [])
        self.assertEqual(seen['bullets'], ['Built the billing service in Python for 40 teams at Example Corp.'])
        self.assertNotIn('Ran quarterly reliability reviews with the platform group.',
                         [b['text'] for r in shown['roles'] for b in r['bullets']])


if __name__ == '__main__':
    unittest.main()
