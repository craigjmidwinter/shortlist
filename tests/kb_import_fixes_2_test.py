"""KB import fixes, round 2. Invented demo data only (tests/fixtures/kb-demo/shapes mirrors the structure of a real
KB: heading levels, generic heading words, date shapes, bold run-in lines; no real content).

1. Roles are read by shape, not by heading name: list lines under contact, product, skills (<qualifier>) and other
   sections are kept (contact details, projects, skills) or listed, never dropped; every role keeps the dates its
   source has, in every date shape; a line with no year gets no date; a bold or prose line outside a role shape is
   never a role.
2. Deny patterns run in a linear-time matcher (core/safe_regex.py): 80-way alternations, {m,n} repeats and optional
   groups are accepted; (a+)+$ and .*a?b on a 20,000-character line stay under 50 ms; a long line or a check past its
   budget fails closed; a pattern the matcher refuses is kept as literal text and listed with its reason.
3. Markdown emphasis, paired or not, never reaches a bullet or the exported page.
"""
try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import json, os, re, sys, tempfile, time, unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))
from core import extract, fact_guard, kb_import, postings, profile as profile_mod, safe_regex
from sources.base import Posting

SHAPES = ROOT / 'tests' / 'fixtures' / 'kb-demo' / 'shapes'
TRUTH = json.loads((ROOT / 'tests' / 'fixtures' / 'kb-demo' / 'truth.json').read_text('utf-8'))['shapes']
FILES = ('master-resume.md', 'site-resume/resume.md')


def read(rel):
    return kb_import.import_kb([(rel, (SHAPES / rel).read_bytes())])


def list_lines(rel):
    return [kb_import.md_text(re.sub(r'^\s*[-*+]\s+', '', x)) for x in (SHAPES / rel).read_text('utf-8').splitlines()
            if re.match(r'^\s*[-*+]\s+', x)]


def placed(line, draft):
    """True when a list line reached the profile: a role or project bullet, every skill of a skill line, or a
    contact detail."""
    bullets = {b['text'] for r in draft['roles'] for b in r['bullets']} | {b['text'] for p in draft.get('projects') or [] for b in p['bullets']}
    if line in bullets:
        return True
    names = {s['name'] for s in draft['skills']}
    pieces = [x.strip() for x in line.split(',') if x.strip()]
    if pieces and all(x in names for x in pieces):
        return True
    c = draft['contact']
    value = re.sub(r'^[A-Za-z][\w /-]{0,20}:\s*', '', line)
    return bool(value) and value in (c['email'], c['phone'], c['location']) or value in c['links']


def tally(rel):
    draft, unplaced = read(rel)
    lines = list_lines(rel)
    listed = {u['text'] for u in unplaced}
    kept = [x for x in lines if placed(x, draft)]
    unpl = [x for x in lines if x not in kept and x in listed]
    dropped = [x for x in lines if x not in kept and x not in listed]
    return draft, unplaced, lines, kept, unpl, dropped


class RolesByShape(unittest.TestCase):
    def test_every_list_line_is_kept_or_listed_and_the_bar_is_met(self):
        for rel in FILES:
            want = TRUTH[rel]
            draft, unplaced, lines, kept, unpl, dropped = tally(rel)
            self.assertEqual(len(lines), want['list_lines'], rel)
            self.assertEqual(dropped, [], rel)                                   # nothing goes nowhere
            self.assertGreaterEqual(len(kept), want['keep_at_least'], (rel, unpl))
            self.assertLessEqual(len(unpl), want['list_lines'] - want['keep_at_least'], rel)

    def test_every_role_with_company_title_and_the_dates_its_source_has(self):
        for rel in FILES:
            draft, _ = read(rel)
            got = [[r['company'], r['title'], r['start'], r['end'], len(r['bullets'])] for r in draft['roles']]
            self.assertEqual(got, TRUTH[rel]['roles'], rel)

    def test_bold_run_in_and_prose_lines_never_become_roles(self):
        draft, unplaced = read('master-resume.md')
        names = {r['company'] for r in draft['roles']} | {r['title'] for r in draft['roles']}
        for word in TRUTH['master-resume.md']['not_roles']:
            self.assertFalse(any(n.startswith(word) for n in names if n not in ('Example Corp',)), word)
        texts = [u['text'] for u in unplaced]
        self.assertIn('Atlas migration: since 2022 the order store runs on the new cluster.', texts)
        self.assertIn('Operators read Lumen first when a page fires, Present or not.', texts)

    def test_projects_skills_contact_and_education_by_shape(self):
        draft, _ = read('master-resume.md')
        want = TRUTH['master-resume.md']
        self.assertEqual({p['name']: len(p['bullets']) for p in draft['projects']}, want['projects'])
        self.assertEqual([s['name'] for s in draft['skills']], want['skills'])
        self.assertEqual({k: draft['contact'][k] for k in want['contact']}, want['contact'])
        self.assertEqual([[e['degree'], e['school'], e['start'], e['end']] for e in draft['education']], want['education'])
        draft, unplaced = read('site-resume/resume.md')
        self.assertEqual({p['name']: len(p['bullets']) for p in draft['projects']}, TRUTH['site-resume/resume.md']['projects'])
        # "| Fall - Spring": words where the dates would be, so no date is invented
        self.assertEqual([[e['start'], e['end']] for e in draft['education']], [['', '']])
        self.assertIn('It collects talk recordings and notes from the monthly meetups.', [u['text'] for u in unplaced])

    def test_every_date_shape(self):
        shapes = {'### Example Corp (Platform group / remote) — 2019 – Present': ('2019', ''),
                  '### Example Corp — 2016 – 2019': ('2016', '2019'),
                  '### Example Corp Labs — 2016 – 2019': ('2016', '2019'),
                  '### Example Corp (Platform group / remote) | 2019 - Present': ('2019', ''),
                  '### Example Corp | 2016 - 2019': ('2016', '2019'),
                  '### Example Corp | 2016–2019': ('2016', '2019'),
                  '### Example Corp | Mar 2016 – Feb 2019': ('2016-03', '2019-02')}
        for head, (s, e) in shapes.items():
            md = '# R\n## experience\n%s\n**Staff Engineer** (team: Atlas)\n- a1.\n**Atlas migration, March 2021-onward:** b.\n- a2.\n' % head
            draft, _ = kb_import.import_kb([('r.md', md.encode())])
            got = [[r['company'], r['title'], r['start'], r['end'], [b['text'] for b in r['bullets']]] for r in draft['roles']]
            self.assertEqual(got[0][2:4], [s, e], head)
            self.assertEqual(len(got), 1, head)
            self.assertEqual(got[0][1:2] + got[0][4:], ['Staff Engineer', ['a1.', 'a2.']], head)
        md = '# R\n## volunteer\n**Springfield Food Bank, Volunteer Coordinator** — 2012 – 2014\n'
        draft, _ = kb_import.import_kb([('r.md', md.encode())])
        self.assertEqual([[r['company'], r['title'], r['start'], r['end']] for r in draft['roles']],
                         [['Springfield Food Bank', 'Volunteer Coordinator', '2012', '2014']])

    def test_a_line_with_no_year_never_gets_a_date(self):
        for word in ('Present', 'Current', 'Now', 'spring to summer'):
            md = '# R\n## experience\n### Example Corp | %s\n**Staff Engineer**\n- a1.\n' % word
            draft, _ = kb_import.import_kb([('r.md', md.encode())])
            self.assertEqual([(r['start'], r['end']) for r in draft['roles']], [('', '')], word)
            self.assertEqual(draft['roles'][0]['bullets'][0]['text'], 'a1.', word)

    def test_a_one_word_notes_section_without_a_project_shape_is_listed_never_drafted(self):
        md = ('# R\n## Skills\n- Go\n## Sources\nDashboard export saved 2024-03.\n- ask the on-call lead\n'
              '## Questions\n- Is the team remote?\n')
        draft, unplaced = kb_import.import_kb([('r.md', md.encode())])
        body = json.dumps(draft)
        self.assertNotIn('on-call lead', body)
        self.assertNotIn('remote?', body)
        listed = [u['text'] for u in unplaced]
        self.assertIn('ask the on-call lead', listed)      # on the review list, for the person, never dropped
        self.assertIn('Is the team remote?', listed)
        md = '# R\n## Skills\n- Go\n## Gaps\n- No people-management title yet\n'   # a strong notes heading: still never read
        draft, unplaced = kb_import.import_kb([('r.md', md.encode())])
        self.assertNotIn('people-management', json.dumps([draft, unplaced]))


HOSTILE_LINE = ('Led the platform group through a long migration, ' * 500)[:20000]


class DenyPatternsLinear(unittest.TestCase):
    """The three syntax shapes refused in round 1, the hostile shapes, and the bounds."""

    # the three shapes, invented: 5 alternatives with 4 optional letters (80 branches); a {m,n} on an escape plus one
    # '+'; 3 optional groups with alternations inside
    BRANCHES = r'\bmanagers? of fifty|head of platforms?|vp,? engineering|cto of sample labs?|director of sres?'
    BOUNDED = r'led\s{1,3}(a )?teams? of [0-9]+|ran [a-z]+ budgets?|owned the p&l?'
    OPTIONAL = (r'(senior |staff |principal )?(platform|infrastructure|reliability) (engineering )?(manager|director|lead)'
                r'( of (the )?(platform|sre|data) (group|team|org))?( at (example corp|sample labs))?,? (since|from) (19|20)[0-9][0-9]?')

    def test_the_three_shapes_are_accepted_and_match(self):
        cases = [(self.BRANCHES, 'Was director of SREs for two years.', 'Was director of engineering.'),
                 (self.BOUNDED, 'Led  teams of 12 engineers.', 'Led nobody.'),
                 (self.OPTIONAL, 'Staff platform manager of the SRE group at Example Corp, since 2019', 'platform engineer since 2019')]
        for p, yes, no in cases:
            self.assertEqual(fact_guard.pattern_problem(p), '', p)
            self.assertEqual(fact_guard.deny_match(yes, [{'pattern': p}]), p, yes)
            self.assertEqual(fact_guard.deny_match(no, [{'pattern': p}]), '', no)
            self.assertEqual(bool(re.search(p, yes, re.I)), True)            # the same answer as Python's engine
        led, _, bad = kb_import.clean_ledger({'deny': [{'id': 'd%d' % i, 'pattern': p, 'retired': True}
                                                       for i, p in enumerate([self.BRANCHES, self.BOUNDED, self.OPTIONAL])]})
        self.assertEqual((len(led['deny']), bad, kb_import.refused_patterns(led['deny'])), (3, 0, []))

    def test_an_80_branch_alternation_and_many_optional_groups(self):
        words = [a + b for a in 'bcdfghj' for b in 'aeiouyklmnrst'][:80]
        p80 = r'\b(' + '|'.join(words) + r')\b'            # 80 plain alternatives, within the 300-character cap
        self.assertEqual(fact_guard.pattern_problem(p80), '')
        self.assertTrue(fact_guard.deny_match('says %s here' % words[-1], [{'pattern': p80}]))
        self.assertFalse(fact_guard.deny_match('says %sx and 12 here' % words[-1], [{'pattern': p80}]))
        many = ''.join('(opt%d )?' % i for i in range(12)) + 'end'
        self.assertEqual(fact_guard.pattern_problem(many), '')
        self.assertTrue(fact_guard.deny_match('opt3 opt7 end', [{'pattern': many}]))
        self.assertEqual(fact_guard.pattern_problem(r'a\s{2,5}b'), '')
        self.assertTrue(fact_guard.deny_match('a   b', [{'pattern': r'a\s{2,5}b'}]))
        self.assertFalse(fact_guard.deny_match('a      b', [{'pattern': r'a\s{2,5}b'}]))

    def test_agrees_with_python_on_ordinary_patterns(self):
        pats = [r'\b50 engineers\b', 'kubernetes (administrator )?certif', r'\$2M', r'data\s+engineering', '1,437',
                '(?:lead|head) of platform', '[0-9]+ reports', '^led', 'team$', r'\Bform', 'a{2}', 'x{2,}y', '[^a-z ]+q',
                r'(?i)CASE', r'(?P<n>ab)+c', 'colou?r', r'\d{3}-\d{4}', '[a-c-]x', r'[\w.]+@example\.com', 'b{,2}c']
        texts = ['Led an organisation of 50 engineers.', 'Holds a Kubernetes administrator certificate.', 'Owned a $2M budget.',
                 'Certificate in Data  Engineering', '1,437 downloads', 'Head of Platform', '12 reports', 'led the team',
                 'platform', 'aa', 'xxxy', 'ABC12q', 'upper case', 'ababc', 'color', 'call 555-0100', '-x',
                 'robin@example.com', 'bbbc', '', 'no match here at all']
        for p in pats:
            self.assertEqual(fact_guard.pattern_problem(p), '', p)
            rx = safe_regex.Pattern(p)
            for t in texts:
                self.assertEqual(rx.search(t)[0] == 'hit', bool(re.search(p, t, re.I)), (p, t))

    def test_hostile_patterns_on_a_20000_character_line_are_quick(self):
        for p, line in (('(a+)+$', 'a' * 19999 + '!'), ('.*a?b', 'a' * 20000), ('(a+)+$', HOSTILE_LINE), ('.*a?b', HOSTILE_LINE),
                        ('(a|aa)*c', 'a' * 20000), (r'(\w+\s?)+$', HOSTILE_LINE[:-1] + '!')):
            self.assertEqual(len(line), 20000)
            fact_guard._compiled.pop(p, None)
            t = time.perf_counter()
            hit = fact_guard.deny_match(line, [{'pattern': p}])
            took = time.perf_counter() - t
            self.assertLess(took, 0.05, (p, took))
        self.assertEqual(fact_guard.deny_match('a' * 19999 + '!', [{'pattern': '(a+)+$'}]), '')
        self.assertEqual(fact_guard.deny_match('a' * 20000, [{'pattern': '.*a?b'}]), '')
        self.assertEqual(fact_guard.deny_match('a' * 20000, [{'pattern': '(a+)+$'}]), '(a+)+$')
        self.assertEqual(fact_guard.denied_in(['a' * 19999 + '!'], {'deny': [{'pattern': '(a+)+$', 'id': 'x'}]}), [])

    def test_a_line_over_the_bound_and_a_check_past_its_budget_fail_closed(self):
        p = 'never in this text'
        self.assertEqual(fact_guard.deny_match('x' * (safe_regex.MAX_TEXT + 1), [{'pattern': p}]), p)
        with mock.patch.object(safe_regex, 'BUDGET', -1.0):
            fact_guard._compiled.pop('zz+q', None)
            self.assertEqual(fact_guard.deny_match('z' * 3000, [{'pattern': 'zz+q'}]), 'zz+q')
        self.assertEqual(fact_guard.deny_match('z' * 3000, [{'pattern': 'zz+q'}]), '')

    def test_a_refused_pattern_is_kept_as_literal_text_and_listed_with_its_reason(self):
        led, _, bad = kb_import.clean_ledger({'deny': [{'id': 'r1', 'pattern': r'(team)\s+\1'}, {'id': 'r2', 'pattern': 'x(?=y)'},
                                                       {'id': 'r3', 'pattern': '(unclosed'}, {'id': 'ok', 'pattern': 'fine'}]})
        self.assertEqual([d['id'] for d in led['deny']], ['r1', 'r2', 'r3', 'ok'])
        self.assertEqual(bad, 0)
        refused = kb_import.refused_patterns(led['deny'])
        self.assertEqual([(r['id'], 'back-reference' in r['reason'] or 'look-ahead' in r['reason'] or 'not a valid' in r['reason'])
                          for r in refused], [('r1', True), ('r2', True), ('r3', True)])
        self.assertEqual(fact_guard.deny_match('a line with x(?=y) in it', [{'pattern': 'x(?=y)'}]), 'x(?=y)')   # literal
        self.assertEqual(fact_guard.deny_match('xy', [{'pattern': 'x(?=y)'}]), '')
        # the import lists it on the review screen, first, with the reason
        claims = json.dumps({'deny': [{'id': 'r1', 'pattern': r'(team)\s+\1', 'retired': True}]}).encode()
        draft, unplaced = kb_import.import_kb([('claims.json', claims), ('r.md', b'# R\n## Skills\n- Go\n')])
        self.assertEqual(unplaced[0]['section'], 'Deny pattern kept as text')
        self.assertIn('back-reference', unplaced[0]['text'])
        self.assertEqual([r['id'] for r in draft['ledger']['refused']], ['r1'])
        self.assertEqual(len(draft['ledger']['deny']), 1)

    def test_the_review_screens_show_a_refused_pattern_as_text(self):
        app = (ROOT / 'web' / 'app.js').read_text('utf-8')
        prof = (ROOT / 'web' / 'profile.js').read_text('utf-8')
        self.assertIn("(lg.refused || []).forEach", app)
        self.assertIn("'Deny pattern kept as text'", prof)
        for src in (app, prof):
            self.assertNotIn('innerHTML', src)


class NoMarkdownLeak(unittest.TestCase):
    def test_md_text_strips_paired_and_unpaired_emphasis(self):
        for raw, want in (('Rewrote the paging rules so a page always means **act now', 'Rewrote the paging rules so a page always means act now'),
                          ('closed here.** and more', 'closed here. and more'), ('__half bold', 'half bold'),
                          ('a *word and `code`', 'a word and code'), ('**pair** and __pair__ and *one*', 'pair and pair and one'),
                          ('keeps snake_case and 5 * 3', 'keeps snake_case and 5 * 3')):
            self.assertEqual(kb_import.md_text(raw), want, raw)

    def test_an_unclosed_bold_in_a_role_bullet_never_reaches_the_exported_text(self):
        import kb_import_test as kt
        from server_tailor_test import serve, call
        draft, _ = read('master-resume.md')
        role = draft['roles'][0]
        self.assertIn('Rewrote the paging rules so a page always means act now', [b['text'] for b in role['bullets']])
        del draft['ledger']
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {'JOBKIT_DATA': tmp}):
            draft['contact']['name'] = 'Robin Example'
            Path(tmp, 'profile.json').write_text(json.dumps(draft), 'utf-8')
            pid = postings.add(Posting('fixture', 'kbm1', 'Example Corp', 'Platform Engineer', '', 'Springfield',
                                       'Platform engineering role.', '2026-12-01'), 'paste')[0].id
            srv = serve()
            self.addCleanup(srv.shutdown)
            docs = []
            with mock.patch('core.render_resume.export_pdf', side_effect=kt.fake_pdf(docs)):
                st, res, _ = call(srv, '/api/postings/%s/export-untailored' % pid, 'POST', {'template': 'classic'})
            self.assertEqual(st, 200, res)
            self.assertTrue(docs)
            text = re.sub(r'<[^>]+>', ' ', docs[-1])
            self.assertIn('act now', text)
            self.assertEqual(text.count('**'), 0)
            self.assertEqual(text.count('__'), 0)


if __name__ == '__main__':
    unittest.main()
