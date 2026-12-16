"""KB import fixes. Invented demo data only (tests/fixtures/kb-demo).

1. Every role of a master or site resume is read, each with its company and dates, and every role bullet sits
   under its role: headings with the employer above the titles, a top-level # Experience, roles set as bold or
   dated lines, "Title @ Company", nested lists, and further sections such as "Earlier experience".
2. No silent drops: past the cap the unplaced list says exactly how many more lines were not shown.
3. Deny patterns from claims.json run in a linear-time matcher (round 2: core/safe_regex.py), so a hostile
   pattern such as (a+)+$ is harmless; one the matcher refuses is literal text, listed, never dropped.
"""
try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import json, sys, time, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from core import extract, fact_guard, kb_import

KB = ROOT / 'tests' / 'fixtures' / 'kb-demo'
TRUTH = json.loads((KB / 'truth.json').read_text('utf-8'))


def kb_files():
    return [(f.name, f.read_bytes()) for f in sorted(KB.iterdir()) if f.is_file() and f.name != 'truth.json']


def roles_of(md, name='master-resume.md'):
    draft, unplaced = kb_import.import_kb([(name, md.encode('utf-8'))])
    return [[r['company'], r['title'], r['start'], r['end'], [b['text'] for b in r['bullets']]] for r in draft['roles']], unplaced


class EveryRoleRead(unittest.TestCase):
    def test_each_resume_alone_gives_every_role_with_company_dates_and_its_bullets(self):
        for name in ('master-resume.md', 'site-resume.md'):
            got, _ = roles_of((KB / name).read_text('utf-8'), name)
            want = TRUTH['role_files'][name]
            self.assertEqual(got, want, name)
            self.assertTrue(all(r[0] and r[2] for r in got), name)        # every role has a company and dates

    def test_the_whole_kb_places_every_role_bullet_under_its_role(self):
        draft, _ = kb_import.import_kb(kb_files())
        roles = {(r['company'], r['title']): {b['text'] for b in r['bullets']} for r in draft['roles']}
        for name in ('master-resume.md', 'site-resume.md'):
            for company, title, _s, _e, bullets in TRUTH['role_files'][name]:
                self.assertIn((company, title), roles)
                self.assertEqual([b for b in bullets if b not in roles[(company, title)]], [], (name, company, title))

    def test_role_shapes(self):
        shapes = {
            'bold lines': '# R\n## Experience\n**Staff Engineer** | Example Corp | 2019 – 2021\n- a1.\n- a2.\n'
                          '**Software Engineer** | Sample Labs | 2016 – 2019\n- b1.\n',
            'top-level section': '# R\n# Experience\n## Staff Engineer — Example Corp\n2019 – 2021\n- a1.\n- a2.\n'
                                 '## Software Engineer — Sample Labs\n2016 – 2019\n- b1.\n# Skills\n- Go\n',
            'employer above titles': '# R\n## Experience\n### Example Corp\n#### Staff Engineer (2019 – 2021)\n- a1.\n- a2.\n'
                                     '### Sample Labs\n#### Software Engineer (2016 – 2019)\n- b1.\n',
            'bold employer, dates below': '# R\n## Experience\n**Example Corp** — Staff Engineer\n_2019 – 2021_\n- a1.\n- a2.\n\n'
                                          '**Sample Labs** — Software Engineer\n_2016 – 2019_\n- b1.\n',
            'at sign': '# R\n## Experience\n### Staff Engineer @ Example Corp · 2019–2021\n- a1.\n- a2.\n'
                       '### Software Engineer @ Sample Labs · 2016–2019\n- b1.\n',
            'nested list': '# R\n## Earlier roles\n- **Staff Engineer, Example Corp** (2019 – 2021)\n  - a1.\n  - a2.\n'
                           '- **Software Engineer, Sample Labs** (2016 – 2019)\n  - b1.\n',
        }
        want = [['Example Corp', 'Staff Engineer', '2019', '2021', ['a1.', 'a2.']],
                ['Sample Labs', 'Software Engineer', '2016', '2019', ['b1.']]]
        for label, md in shapes.items():
            got, unplaced = roles_of(md)
            self.assertEqual(got, want, label)
            self.assertEqual([u for u in unplaced if u['section'] == 'Experience'], [], label)

    def test_a_line_after_the_bullets_that_is_not_a_role_is_listed_not_made_a_role(self):
        got, unplaced = roles_of('# R\n## Experience\n### Staff Engineer — Example Corp\n2019 – 2021\n- a1.\n'
                                 'Promoted twice in three years.\n')
        self.assertEqual(got, [['Example Corp', 'Staff Engineer', '2019', '2021', ['a1.']]])
        self.assertIn('Promoted twice in three years.', [u['text'] for u in unplaced])
        got, unplaced = roles_of('# R\n## Experience\n### Staff Engineer — Example Corp\n2019 – 2021\n- a1.\n'
                                 '**Key results**\n- a2.\n- Led the migration:\n  - a3.\n')
        self.assertEqual(got, [['Example Corp', 'Staff Engineer', '2019', '2021', ['a1.', 'a2.', 'Led the migration:', 'a3.']]])
        self.assertIn('Key results', [u['text'] for u in unplaced])


class NoSilentDrops(unittest.TestCase):
    def test_the_cap_says_exactly_how_many_more(self):
        lines = [{'section': 'Notes', 'text': 'line %d' % i} for i in range(250)]
        out = extract.cap_unplaced(lines)
        self.assertEqual(len(out), extract.MAX_UNPLACED)
        self.assertEqual(out[:199], lines[:199])
        self.assertEqual(out[-1], {'section': 'Not shown', 'text': '51 more lines not shown'})
        self.assertEqual(extract.cap_unplaced(lines[:200]), lines[:200])
        self.assertEqual(extract.cap_unplaced(lines[:201])[-1]['text'], '2 more lines not shown')

    def test_demo_bank_is_separate_from_review(self):
        bank = []
        _, shown = kb_import.import_kb(kb_files(), bank=bank)
        self.assertEqual(len(bank), TRUTH['bank_untagged'])
        self.assertEqual(len([t for t in bank if '(sample line ' in t]), TRUTH['bank_untagged'] - 1)
        self.assertIn('Built a self-serve metrics catalogue used by 60 analysts.', bank)
        self.assertFalse(any(u['section'] in ('Bullet bank', 'Not shown') for u in shown))
        # what was stripped as not true, and the notes left out, lead the list, so the cap never hides them
        lead = [u for u in shown if u['section'] in ('Not true of me', 'Not imported')]
        self.assertEqual(len(lead), 2)
        self.assertEqual(shown[:len(lead)], lead)


HOSTILE = ['(a+)+$', '(a*)*b', '(a|aa)*b', '(a|a)+$', r'(\w+\s?)+$', 'a*a*a*b', '.*.*.*x', 'a{1,30}{1,30}$', r'(a)\1+', '(?=a+)+']


class DenyPatternsAreSafe(unittest.TestCase):
    """Round 2: the matcher is linear-time (core/safe_regex.py), so the hostile shapes are accepted and harmless;
    back-references and look-arounds are kept as literal text and listed, never dropped."""

    def test_hostile_patterns_are_kept_and_none_is_dropped(self):
        led, phrases, bad = kb_import.clean_ledger({'deny': [{'pattern': p} for p in HOSTILE] + [{'pattern': 'ok', 'near': '(a+)+$'}]})
        self.assertEqual(len(led['deny']), len(HOSTILE) + 1)
        self.assertEqual(bad, 0)
        refused = {r['pattern'] for r in kb_import.refused_patterns(led['deny'])}
        self.assertTrue({'a{1,30}{1,30}$', r'(a)\1+'} <= refused, refused)
        self.assertTrue(fact_guard.safe_pattern('(a+)+$'))

    def test_a_hostile_pattern_on_a_long_input_returns_quickly(self):
        long = 'a' * 5000 + '!'
        for p in HOSTILE:
            fact_guard._compiled.pop(p, None)
            t = time.perf_counter()
            hit = fact_guard.deny_match(long, [{'pattern': p}])
            took = time.perf_counter() - t
            self.assertEqual(hit, '', p)
            self.assertLess(took, 0.05, p)
            self.assertEqual(fact_guard.denied_in([long], {'deny': [{'pattern': p, 'id': 'x'}]}), [], p)
        self.assertEqual(fact_guard.deny_match('the text holds a{1,30}{1,30}$ as written', [{'pattern': 'a{1,30}{1,30}$'}]), 'a{1,30}{1,30}$')

    def test_the_slowest_shapes_stay_quick_on_a_realistic_line(self):
        # review nit 2: a realistic resume line (about 600 characters), with headroom for a slow, busy host
        line = ('Led the platform group through a two-year migration of 30 services to Kubernetes, ' * 8)[:600]
        for p in ['.*a?b', r'\s+(x|y)', '[a-z]+b', 'a?' * 6 + 'b', '(a|a)(a|a)(a|a)(a|a)(a|a)(a|a)b', '[^!]*(x|y)']:
            self.assertTrue(fact_guard.safe_pattern(p), p)
            fact_guard._compiled.pop(p, None)
            t = time.perf_counter()
            fact_guard.deny_match(line, [{'pattern': p}])
            self.assertLess(time.perf_counter() - t, 0.05, p)

    def test_the_patterns_people_write_still_work(self):
        cases = [(r'\b50 engineers\b', 'Led an organisation of 50 engineers.'),
                 ('kubernetes (administrator )?certif', 'Holds a Kubernetes administrator certificate.'),
                 (r'\$2M', 'Owned a $2M budget.'), (r'data\s+engineering', 'Certificate in Data  Engineering'),
                 ('1,437', '1,437 downloads'), ('(?:lead|head) of platform', 'Head of Platform'), ('[0-9]+ reports', '12 reports')]
        for p, text in cases:
            self.assertTrue(fact_guard.usable_pattern(p), p)
            self.assertEqual(fact_guard.deny_match(text, [{'pattern': p}]), p)
        led, _, bad = kb_import.clean_ledger(json.loads((KB / 'claims.json').read_text('utf-8')))
        self.assertEqual((len(led['deny']), bad), (3, 0))


if __name__ == '__main__':
    unittest.main()
