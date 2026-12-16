"""The default resume: one column, never clipped, read back in the order it was laid out. Demo data only.

Tests that read a PDF's text back use pdftotext or pypdf, as an applicant-tracking system would, and FAIL (they do
not skip) when neither is on the computer. Geometry, colour and fonts are read from the PDF by tools/pdf_probe.py."""
try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import copy, json, re, sys, tempfile, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tools'))
from core import ats_check, fact_guard, fonts, profile as profile_mod, render_cover, render_resume as rr, tailor
import pdf_probe

BROWSER = rr.find_browser()


def load(name):
    return json.loads((ROOT / name).read_text('utf-8'))


def short():
    return load('fixtures/robin-profile.json')


def long_():
    return load('tests/fixtures/robin-long.json')


def full():
    return load('tests/fixtures/robin-full.json')


PROFILES = ['fixtures/robin-profile.json', 'tests/fixtures/robin-long.json', 'tests/fixtures/robin-full.json']
POSTING = {'posting_id': 'p1', 'title': 'Platform Engineer', 'company': 'Northwind Example', 'description': 'Python pipelines, reporting and release tooling.'}


def entries(doc):
    """[(item id, number of bullets)] for every experience or project entry in a rendered page, any layout."""
    out = []
    for m in re.finditer(r'<(article|div) class="entry" data-item="([^"]*)">(.*?)</\1>\s*(?=<article|<div class="entry"|</section|</main|$)', doc, re.S):
        out.append((m.group(2), m.group(3).count('<li')))
    return out


class Defaults(unittest.TestCase):
    def test_classic_is_the_default_and_two_column_layouts_are_opt_in_with_a_warning(self):
        self.assertEqual(rr.DEFAULT_TEMPLATE, 'classic')
        self.assertEqual(rr.render_html(short()), rr.render_html(short(), 'classic'))
        self.assertNotEqual(rr.render_html(short()), rr.render_html(short(), 'two-rail'))
        self.assertEqual(set(rr.MULTI_COLUMN), {'two-rail', 'ledger'})
        from server import app
        lay = app._layouts()
        self.assertEqual((lay[0]['name'], lay[0]['default'], lay[0]['warning']), ('classic', True, ''))
        for x in lay[1:]:
            self.assertIn('misread by applicant-tracking systems', x['warning'])
        js = (ROOT / 'web' / 'pick.js').read_text('utf-8')
        self.assertIn("id: 'layout-warning'", js)
        self.assertIn('Two-column layouts can be misread by applicant-tracking systems', js)
        self.assertIn("label('Cover letter layout'", js)
        self.assertNotIn('cover-layout', js)

    def test_the_cover_note_has_the_same_single_column_default(self):
        d = tailor.Draft(cover=[{'text': 'I build reliable services in Python.', 'cites': ['skill-python']}])
        doc = render_cover.render_cover_html(d, full(), POSTING)
        self.assertIn('robin@example.com</span> | <span', doc)
        self.assertIn('Engineering leader for platform and reliability teams', doc)
        self.assertNotIn('<aside', doc)
        self.assertIn('size:Letter', doc)


class Form(unittest.TestCase):
    def test_section_order_and_form_with_every_optional_field(self):
        lines = rr.source_lines(full())
        self.assertEqual(lines[:4], ['Robin Example', 'Engineering leader for platform and reliability teams',
                                     'robin@example.com | +1 555 0100 | Springfield, Canada | example.com/in/robin', 'Summary'])
        heads = [x for x in lines if x in ('Summary', 'Core Competencies', 'Experience', 'Projects', 'Skills', 'Education')]
        self.assertEqual(heads, ['Summary', 'Core Competencies', 'Experience', 'Projects', 'Skills', 'Education'])
        at = lines.index
        self.assertEqual(lines[at('Core Competencies') + 1], 'Platform engineering | Incident response | Team leadership')
        self.assertEqual(lines[at('Experience') + 1:at('Experience') + 3],
                         ['Example Corp, Springfield | Mar 2022 – Present', 'Staff Software Engineer (prev. Senior Software Engineer, Software Engineer)'])
        self.assertEqual(lines[at('Buildcache | buildcache.example.com') + 1], 'Founder')   # a web address stands where there are no dates
        self.assertEqual(lines[at('Projects') + 1:at('Skills')], ['Paperweight | paperweight.example.com', 'A small tool that files scanned letters by date and sender.'])
        self.assertEqual(lines[at('Skills') + 1:at('Education')], ['Languages: Python, SQL', 'Practice: Automated testing', 'Other: Public speaking'])
        self.assertEqual(lines[at('Education') + 1:], ['Springfield Technical College, Springfield | 2010 – 2012', 'Diploma in Network Engineering (incomplete)'])

    def test_flagship_bullets_lead_and_the_rest_keep_profile_order(self):
        p = full()
        r = p['roles'][1]
        want = [b['text'] for b in r['bullets'] if b.get('flagship')] + [b['text'] for b in r['bullets'] if not b.get('flagship')]
        lines = rr.source_lines(p)
        i = lines.index('Senior Software Engineer')
        self.assertEqual(lines[i + 1:i + 1 + len(want)], want)

    def test_the_document_is_one_column_in_reading_order_with_plain_text_contact(self):
        doc = rr.render_html(full())
        body = doc.split('</style>', 1)[1]
        text = re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', body))
        at = 0
        for ln in rr.source_lines(full()):
            import html as _h
            parts = [x for x in re.split(r'\s*[|,:]\s*|\s*\(prev\. |\)', ln) if x]
            for part in parts:
                i = _h.unescape(text).find(part, at)
                self.assertNotEqual(i, -1, part)
                at = i
        self.assertNotIn('<aside', body)
        self.assertNotIn('<a ', body)      # contact details are text, not links an extractor may skip
        self.assertNotIn('<table', body)
        self.assertNotIn('<img', body)

    def test_nothing_is_rendered_that_is_not_a_resume_section(self):
        p = full()
        p['stories'] = [{'id': 'story-1', 'title': 'A private story', 'text': 'Only for interviews.', 'tags': []}]
        p['answers'] = [{'id': 'answer-1', 'question': 'Notice period?', 'text': 'Four weeks, privately.'}]
        doc = rr.render_html(p)
        for hidden in ('A private story', 'Only for interviews', 'Notice period', 'privately', 'Empty idea', 'Placeholder Inc'):
            self.assertNotIn(hidden, doc)

    def test_page_size_follows_the_country(self):
        def page(loc, tpl='two-rail'):
            p = short()
            p['contact']['location'] = loc
            return rr.resolve_tokens(p, tpl, None)['page']
        self.assertEqual([page('Springfield, Canada'), page('Springfield, ON'), page('Springfield, USA'), page('Springfield, United States')], ['Letter'] * 4)
        self.assertEqual([page('Springfield, United Kingdom'), page('Springfield, Germany')], ['A4', 'A4'])
        self.assertEqual((page('Springfield'), page('Springfield', 'classic'), page('Springfield, Germany', 'classic')), ('A4', 'Letter', 'A4'))
        p = short()
        p['contact']['location'] = 'Springfield, Canada'
        self.assertEqual(rr.resolve_tokens(p, 'classic', {'page': 'A4'})['page'], 'A4')   # the person's own choice still wins


class Style(unittest.TestCase):
    def css(self, kind):
        return (ROOT / 'templates' / kind / 'classic' / 'template.html').read_text('utf-8').split('<style>')[1].split('</style>')[0]

    def test_every_colour_is_pure_black_on_white(self):
        for kind in ('resume', 'cover'):
            css = self.css(kind)
            self.assertEqual(set(re.findall(r'#[0-9a-fA-F]{3,8}\b', css)), {'#000', '#fff'}, kind)
            self.assertNotRegex(css, r'rgba?\(|hsla?\(|var\(--(ink|muted|accent|rail|paper)\)|opacity|gradient|shadow', kind)
            self.assertRegex(css, r'body\{color:#000;')
        tokens = load('templates/resume/classic/tokens.json')
        self.assertEqual({tokens['colors'][k] for k in ('ink', 'muted', 'accent')}, {'#000000'})

    def test_nothing_can_clip_and_breaks_keep_headings_with_their_text(self):
        for kind in ('resume', 'cover'):
            css = self.css(kind)
            self.assertNotRegex(css, r'overflow\s*:\s*hidden|max-height|text-overflow|line-clamp|position\s*:\s*(absolute|fixed)|[^-]height\s*:', kind)
            self.assertIn('font-variant-ligatures:none', css)
            self.assertRegex(css, r'h1,h2,h3,p,li,span,b,div\{font-variant-ligatures:none')   # after every font shorthand
        css = self.css('resume')
        self.assertIn('@page{size:$page_size;margin:0.5in 0.55in}', css)
        self.assertRegex(css, r'h2\{[^}]*break-after:avoid')
        self.assertNotIn('.keep{break-inside:avoid}', css)
        self.assertRegex(css, r'li\{[^}]*break-inside:auto;orphans:2;widows:2')
        self.assertNotIn("break-before:avoid", css)
        self.assertRegex(css, r'text-transform:uppercase')
        doc = rr.render_html(long_())
        self.assertIn('--size:10.2pt', doc)
        self.assertIn('/1.30 var(--font-body)', doc)
        self.assertRegex(doc, r'<div class="keep"><p class="org">[^<]+</p><h3>[^<]+</h3><ul><li')   # heading and title lead into the first bullet

    def test_fonts_are_embedded_and_nothing_is_fetched(self):
        doc = rr.render_html(full())
        self.assertIn('--font-body:"Arimo", sans-serif', doc)
        self.assertEqual(fonts.families(doc), ['Arimo'])
        self.assertEqual(doc.count('@font-face{font-family:"Arimo";'), 2)     # regular and bold, Latin only
        self.assertIn('font-variant-ligatures:none', doc)
        self.assertNotRegex(fonts.without_faces(doc), r'@font-face|@import|url\(|<link|<script|https?://')


class Headline(unittest.TestCase):
    def shown(self, p, tpl='classic'):
        m = re.search(r'<p class="headline"[^>]*>([^<]*)</p>', rr.render_html(p, tpl))
        return m.group(1) if m else ''

    def test_a_listed_headline_is_used(self):
        for tpl in ('classic', 'two-rail'):
            self.assertEqual(self.shown(full(), tpl), 'Engineering leader for platform and reliability teams')

    def test_without_one_the_newest_title_stands_only_when_it_reads_as_a_title(self):
        self.assertEqual(self.shown(short()), 'Senior Software Engineer')
        p = short()
        p['roles'][0]['title'] = ''
        self.assertEqual(self.shown(p), '')
        p['roles'][0]['title'] = 'Sample Labs'            # an employer stored as a title by an old import
        self.assertEqual(self.shown(p), '')
        p['roles'][0]['title'] = 'Example Corp'
        self.assertEqual(self.shown(p), '')

    def test_it_is_never_an_employer_in_any_fixture_or_layout(self):
        for name in PROFILES:
            p = load(name)
            companies = {r['company'].strip().lower() for r in p['roles']}
            for tpl in rr.templates():
                self.assertNotIn(self.shown(p, tpl).strip().lower(), companies, (name, tpl))
        p = full()
        p['headlines'] = [{'id': 'headline-1', 'text': 'Example Corp'}]
        self.assertNotIn(self.shown(p), ('Example Corp',))

    def test_tailoring_picks_one_by_id_and_cannot_write_its_own(self):
        p = full()
        base = {'bullets': [{'text': p['roles'][0]['bullets'][0]['text'], 'cites': ['role-1-b1']}]}
        d = tailor.build_draft(p, POSTING, dict(base, headline='headline-2'))
        self.assertEqual(d.headline, {'id': 'headline-2', 'text': 'Staff engineer for developer tools', 'cites': ['headline-2']})
        d = tailor.build_draft(p, POSTING, dict(base, headline='Platform Engineer at Northwind Example'))
        self.assertIn(d.headline['id'], ('headline-1', 'headline-2'))
        self.assertTrue(any(r['section'] == 'headline' for r in d.rejected))
        self.assertNotIn('Northwind', json.dumps(tailor.draft_to_profile(d, p)))
        d = tailor.build_draft(p, POSTING, base)
        self.assertIn(d.headline['id'], ('headline-1', 'headline-2'))
        self.assertEqual(tailor.build_draft(long_(), POSTING, base).headline, {})
        self.assertEqual(self.shown(tailor.draft_to_profile(tailor.build_draft(p, POSTING, dict(base, headline='headline-2')), p)), 'Staff engineer for developer tools')

    def test_the_prompt_lists_headlines_and_forbids_the_posting_title(self):
        prompt = tailor.build_prompt(full(), POSTING)
        self.assertIn('[headline-1] HEADLINE: Engineering leader for platform and reliability teams', prompt)
        self.assertIn("never use the posting's title or a company name", prompt)


class NoEmptyEntries(unittest.TestCase):
    def test_no_rendered_entry_has_zero_bullets_in_any_fixture_or_layout(self):
        seen = 0
        for name in PROFILES:
            p = load(name)
            bare = {r['id'] for r in p['roles'] if not r['bullets']} | {x['id'] for x in p.get('projects', []) if not x['bullets']}
            for tpl in rr.templates():
                doc = rr.render_html(p, tpl)
                for rid in bare:
                    self.assertNotIn('data-item="%s"' % rid, doc, (name, tpl))
                if tpl == 'classic':
                    for item, n in entries(doc):
                        seen += 1
                        if not item.startswith('edu'):
                            self.assertGreater(n, 0, (name, item))
                else:
                    for r in p['roles']:
                        if r['bullets']:
                            self.assertIn('data-item="%s"' % r['bullets'][0]['id'], doc, (name, tpl))
        self.assertGreater(seen, 12)

    def test_a_four_role_profile_renders_four_titles_each_with_a_bullet(self):
        p = long_()
        p['roles'] = p['roles'][:4]
        got = [(i, n) for i, n in entries(rr.render_html(p)) if i.startswith('role')]
        self.assertEqual([i for i, _n in got], ['role-1', 'role-2', 'role-3', 'role-4'])
        self.assertTrue(all(n >= 1 for _i, n in got))
        self.assertEqual(rr.render_html(p).count('<h3>'), 4)

    def test_an_empty_entry_is_left_out_and_listed(self):
        self.assertEqual(rr.left_out(full()), [{'id': 'role-8', 'kind': 'role', 'label': 'Support Technician at Placeholder Inc'},
                                               {'id': 'project-2', 'kind': 'project', 'label': 'Empty idea'}])
        self.assertEqual(rr.omitted_ids(full()), ['role-8', 'project-2'])
        self.assertEqual((rr.left_out(long_()), rr.omitted_ids(long_())), ([], []))   # the defaults omit nothing on the long fixture
        p = short()
        p['roles'][1]['bullets'] = [{'id': 'role-2-b1', 'text': '   ', 'flagship': False}]
        self.assertEqual([x['id'] for x in rr.left_out(p)], ['role-2'])

    def test_a_draft_that_leaves_a_role_empty_gets_it_filled_from_that_role_or_dropped(self):
        p = full()
        p['roles'][2]['bullets'][3]['flagship'] = False
        reply = {'bullets': [{'text': p['roles'][0]['bullets'][0]['text'], 'cites': ['role-1-b1']}]}
        d = tailor.build_draft(p, POSTING, reply)
        by = {r['role_id']: r['bullets'] for r in d.roles}
        self.assertNotIn('role-8', by)                      # no bullets in the profile: dropped
        for rid in ('role-1', 'role-2', 'role-3', 'role-7'):
            self.assertGreaterEqual(len(by[rid]), 1, rid)
            own = {b['id']: b['text'] for b in next(r for r in p['roles'] if r['id'] == rid)['bullets']}
            for b in by[rid]:
                self.assertEqual(own[b['cites'][0]], b['text'])   # the role's own bullet, as written, cited
        doc = tailor.render(d, p)
        self.assertTrue(all(n >= 1 for i, n in entries(doc) if i.startswith('role')))
        rep = tailor.report(d, p)
        self.assertEqual([x['id'] for x in rep['left_out']], ['role-8', 'project-2'])

    def test_every_generated_draft_in_the_suite_renders_no_bare_entry(self):
        p = long_()
        replies = [{}, {'bullets': []}, {'bullets': [{'text': 'Invented a thing at 900 percent.', 'cites': ['role-2-b1']}]},
                   {'bullets': [{'text': b['text'], 'cites': [b['id']]} for b in p['roles'][3]['bullets']]}]
        for reply in replies:
            d = tailor.trim(tailor.build_draft(p, POSTING, reply))
            got = [n for i, n in entries(tailor.render(d, p)) if i.startswith('role')]
            self.assertEqual(len(got), 6)
            self.assertTrue(all(n >= 1 for n in got))

    def test_the_pages_say_so(self):
        pick, prof = (ROOT / 'web' / 'pick.js').read_text('utf-8'), (ROOT / 'web' / 'profile.js').read_text('utf-8')
        self.assertIn("'Left out: ' + plural(left.length, 'entry', 'entries') + ' with no content'", pick)
        self.assertIn("text: 'Add bullets'", pick)
        self.assertIn("'#/profile/' + encodeURIComponent(x.id)", pick)
        self.assertIn('No bullets: it will not appear on a resume.', prof)
        self.assertIn('function focusItem(id)', prof)


class NoSilentDrops(unittest.TestCase):
    def test_the_summary_is_rendered_whenever_it_is_set(self):
        p = long_()
        d = tailor.build_draft(p, POSTING, {'bullets': []})
        self.assertFalse(d.summary.get('text'))
        self.assertIn(p['summary'][:40], tailor.render(d, p))

    def test_trimming_keeps_a_bullet_per_role_and_every_flagship(self):
        p = long_()
        for r in p['roles']:
            r['bullets'][1]['flagship'] = True
        reply = {'bullets': [{'text': b['text'], 'cites': [b['id']]} for r in p['roles'] for b in r['bullets']]}
        d = tailor.trim(tailor.build_draft(p, POSTING, reply), 2, pages=lambda x: 9)   # nothing ever fits: every allowed cut is made
        flag = {b['id'] for r in p['roles'] for b in r['bullets'] if b.get('flagship')}
        kept = {c for r in d.roles for b in r['bullets'] for c in b['cites']}
        self.assertTrue(flag <= kept)
        self.assertTrue(all(len(r['bullets']) >= 1 for r in d.roles))
        self.assertEqual(len(d.roles), 6)
        self.assertIn('does not fit 2 pages', d.notice)
        self.assertEqual(len(d.trimmed), sum(len(r['bullets']) for r in p['roles']) - sum(len(r['bullets']) for r in d.roles))
        self.assertTrue(all(t['reason'] for t in d.trimmed))   # every cut is named

    def test_the_fit_is_measured_and_only_the_cuts_needed_are_made(self):
        p = long_()
        reply = {'bullets': [{'text': b['text'], 'cites': [b['id']]} for r in p['roles'] for b in r['bullets']]}
        full_draft = tailor.build_draft(p, POSTING, reply)
        count = lambda d: sum(len(r['bullets']) for r in d.roles)
        calls = []

        def pages(d):   # a stand-in for the rendered page count: 12 bullets to a page
            calls.append(count(d))
            return -(-count(d) // 12)
        self.assertEqual(count(full_draft), 30)
        d = tailor.trim(full_draft, 2, pages=pages)
        self.assertEqual(count(d), 24)                    # the fewest cuts that reach two pages
        self.assertEqual(len(d.trimmed), 6)
        self.assertEqual(tailor.trim(full_draft, 3, pages=pages).trimmed, [])   # a third page, when allowed, cuts nothing
        self.assertLess(len(calls), 14)                   # a search over the cut order, not one render per bullet
        order = [t['text'] for t in tailor.trim(full_draft, 1, pages=pages).trimmed]
        self.assertEqual(order[:6], [t['text'] for t in d.trimmed])   # the same fixed order, cut further

        def broken(d):
            raise tailor.MeasureError('no browser')
        self.assertEqual(tailor.trim(full_draft, 2, pages=broken).to_dict(), tailor.trim(full_draft, 2).to_dict())   # falls back to the estimate

    def test_the_report_lists_what_a_draft_omits_and_rewords(self):
        p = full()
        reply = {'bullets': [{'text': p['roles'][0]['bullets'][0]['text'], 'cites': ['role-1-b1']},
                             {'text': 'Built the reporting pipeline for the support team.', 'cites': ['role-1-b2']}],
                 'skills': ['skill-python'], 'education': []}
        d = tailor.build_draft(p, POSTING, reply)
        rep = tailor.report(d, p)
        ids = {x['id'] for x in rep['omitted']}
        self.assertTrue({'role-1-b3', 'role-1-b4', 'skill-sql', 'edu-1'} <= ids)
        self.assertNotIn('role-1-b1', ids)
        self.assertNotIn('role-8', ids)      # listed once, under left out
        self.assertEqual([(x['id'], x['text']) for x in rep['reworded']], [('role-1-b2', 'Built the reporting pipeline for the support team.')])
        self.assertEqual(rep['reworded'][0]['original'], p['roles'][0]['bullets'][1]['text'])
        on_page = [b['text'] for r in d.roles for b in r['bullets']]
        own = {b['text'] for r in p['roles'] for b in r['bullets']}
        self.assertEqual({t for t in on_page if t not in own}, {x['text'] for x in rep['reworded']})   # identical, or reported


class Deny(unittest.TestCase):
    def prof(self):
        p = full()
        p['deny'] = ['led a team of forty', 'kubernetes']
        p['roles'][0]['bullets'].append({'id': 'role-1-b9', 'text': 'Led a team of  Forty engineers across three offices.', 'flagship': True})
        p['skills'].append({'id': 'skill-k8s', 'name': 'Kubernetes', 'category': 'Languages'})
        return p

    def test_the_match_is_by_words_whatever_the_case_or_spacing(self):
        self.assertEqual(fact_guard.deny_match('Led a  team of FORTY engineers.', ['led a team of forty']), 'led a team of forty')
        self.assertEqual(fact_guard.deny_match('Ran Kubernetes.', ['kubernetes']), 'kubernetes')
        self.assertEqual(fact_guard.deny_match('Led a team of fortyfive.', ['led a team of forty']), '')
        self.assertEqual(fact_guard.deny_match('anything', []), '')
        self.assertEqual(profile_mod.validate(self.prof()), [])
        bad = self.prof()
        bad['deny'] = [3]
        self.assertTrue(profile_mod.validate(bad))

    def test_a_matching_line_is_never_rendered_and_is_reported(self):
        p = self.prof()
        for tpl in rr.templates():
            doc = rr.render_html(p, tpl)
            self.assertNotIn('Forty', doc, tpl)
            self.assertNotIn('Kubernetes', doc, tpl)
        self.assertEqual([(x['id'], x['phrase']) for x in rr.stripped(p)], [('role-1-b9', 'led a team of forty'), ('skill-k8s', 'kubernetes')])
        self.assertIn('role-1-b9', rr.omitted_ids(p))

    def test_tailoring_never_places_one_even_when_flagship_or_reworded(self):
        p = self.prof()
        reply = {'bullets': [{'text': 'Led a team of forty engineers.', 'cites': ['role-1-b9']}, {'text': p['roles'][1]['bullets'][0]['text'], 'cites': ['role-2-b1']}],
                 'cover': [[{'text': 'I led a team of forty.', 'cites': ['role-1-b9']}]]}
        d = tailor.build_draft(p, POSTING, reply)
        self.assertNotIn('orty', json.dumps(d.to_dict()['roles']) + json.dumps(d.cover))
        self.assertEqual([r['reason'] for r in d.rejected if 'not true of you' in r['reason']], ['it matches a phrase you said is not true of you: led a team of forty'] * 2)
        self.assertNotIn('Forty', tailor.render(d, p))
        self.assertEqual([x['id'] for x in tailor.report(d, p)['stripped']], ['role-1-b9', 'skill-k8s'])

    def test_the_profile_page_edits_the_list_and_shows_what_it_strips(self):
        js = (ROOT / 'web' / 'profile.js').read_text('utf-8')
        self.assertIn("id: 'deny-list'", js)
        self.assertIn('never imported, never tailored in and never printed', js)
        self.assertIn("id: 'deny-hits'", js)


class ReadingOrderRule(unittest.TestCase):
    LINES = ['Robin Example', 'robin@example.com | +1 555 0100', 'Experience', 'Example Corp | 2021 – Present', 'Engineer',
             'Cut nightly build time from 40 minutes to 12 by caching.', 'Wrote the on-call guide that the group still uses.']

    def test_in_order_passes_with_wrapped_lines_and_bullet_marks(self):
        text = 'Robin Example\nrobin@example.com | +1 555 0100\n\nEXPERIENCE\nExperience\nExample Corp | 2021 – Present\nEngineer\n• Cut nightly build time from 40\n  minutes to 12 by caching.\n• Wrote the on-call guide that the group still uses.\n'
        self.assertEqual(ats_check.reading_order(text, self.LINES), [])

    def test_out_of_order_missing_and_doubled_lines_are_named(self):
        swapped = 'Robin Example robin@example.com | +1 555 0100 Experience Example Corp | 2021 – Present Engineer Wrote the on-call guide that the group still uses. Cut nightly build time from 40 minutes to 12 by caching.'
        self.assertEqual(ats_check.reading_order(swapped, self.LINES), ['out of order in the PDF text: "Wrote the on-call guide that the group still uses."'])
        gone = swapped.replace('Engineer ', '')
        self.assertIn('missing from the PDF text: "Engineer"', ats_check.reading_order(gone, self.LINES))
        twice = ' '.join(self.LINES) + ' ' + self.LINES[-1]
        self.assertEqual(ats_check.reading_order(twice, self.LINES), ['read more than once in the PDF text: "Wrote the on-call guide that the group still uses."'])

    def test_date_ranges_with_month_names_count(self):
        self.assertEqual(len(ats_check.DATE_RX.findall('Mar 2021 – Present, Jun 2017 – Feb 2021, 2013 – 2017')), 3)

    def test_with_no_extractor_the_export_says_so_and_does_not_pass(self):
        from unittest.mock import patch
        from server import app
        with patch.object(ats_check, 'extractor', return_value=''):
            got = app._ats(short(), Path('nothing.pdf'), '')
            self.assertEqual((got['ran'], got['ok'], got['fix']), (False, False, 'install-extractor'))
            self.assertIn('pdftotext', got['note'])
            with self.assertRaises(ats_check.NoExtractor):
                ats_check.extract_text('nothing.pdf')
        self.assertIn('The reading-order check did not run, so this file is not checked.', (ROOT / 'web' / 'app.js').read_text('utf-8'))


class Pdf(unittest.TestCase):
    """The exported PDF itself. Needs a browser to print with; the text checks also need pdftotext or pypdf."""
    made = {}

    @classmethod
    def setUpClass(cls):
        if not BROWSER:
            raise unittest.SkipTest('no Chrome or Edge on this machine to print a PDF with')
        cls.tmp = tempfile.TemporaryDirectory()
        for key, p in (('long', long_()), ('full', full()), ('short', short())):
            out = Path(cls.tmp.name) / (key + '.pdf')
            rr.export_pdf(rr.render_html(p), out)
            cls.made[key] = (p, out, pdf_probe.read(str(out)))

    @classmethod
    def tearDownClass(cls):
        if BROWSER:
            cls.tmp.cleanup()

    def text(self, key):
        if not ats_check.extractor():
            self.fail('No PDF text extractor: ' + ats_check.NO_EXTRACTOR)
        return ats_check.extract_text(self.made[key][1])[0]

    def test_the_long_fixture_flows_to_a_second_page_and_the_count_is_the_measurement(self):
        p, out, (pages, _fonts) = self.made['long']
        self.assertEqual(rr.page_count(out), 2)
        self.assertEqual(len(pages), 2)
        self.assertEqual(rr.measure_pages(rr.render_html(p)), 2)
        self.assertEqual(rr.page_count(self.made['short'][1]), 1)
        self.assertTrue(pages[1]['items'])   # the second page holds text: nothing was cut at the first

    def test_no_text_sits_outside_the_printable_area_and_no_line_is_missing(self):
        for key in ('long', 'full', 'short'):
            p, _out, (pages, _fonts) = self.made[key]
            got = ''
            for pg in pages:
                w, h = pg['box'][2], pg['box'][3]
                for x, y, _t in pg['items']:
                    self.assertTrue(0.55 * 72 - 1 <= x <= w - 0.55 * 72 + 1, (key, x))
                    self.assertTrue(0.5 * 72 - 1 <= y <= h - 0.5 * 72 + 1, (key, y))
                got += ' '.join(t for _y, _x, t in pdf_probe.text_lines(pg)) + ' '
            flat = re.sub(r'\s+', ' ', got)
            for b in [b['text'] for r in rr.renderable(p)['roles'] for b in r['bullets']]:
                self.assertIn(b, flat, (key, b[:40]))   # every bullet is drawn on a page, whole

    def test_no_page_ends_on_a_heading(self):
        p, _out, (pages, _fonts) = self.made['long']
        heads = {b['text'] for b in rr.classic_blocks(p) if b['kind'] in ('heading', 'org', 'title')} | {'SUMMARY', 'EXPERIENCE', 'SKILLS', 'EDUCATION'}
        for pg in pages[:-1]:
            last = pdf_probe.text_lines(pg)[-1][2].strip()
            self.assertNotIn(last, heads)
        first = pdf_probe.text_lines(pages[1])[0][2].strip()
        self.assertTrue(first)

    def test_no_ligature_is_drawn_even_in_bold_headings(self):
        for key in ('long', 'full'):   # "Staff" and "office" would join into single glyphs an extractor may not split
            drawn = ''.join(t for pg in self.made[key][2][0] for _x, _y, t in pg['items'])
            self.assertIn('Staff Software Engineer', drawn)
            self.assertNotRegex(drawn, '[\ufb00-\ufb06]')

    def test_the_page_is_letter_for_a_canadian_profile(self):
        self.assertEqual(self.made['full'][2][0][0]['box'], [0.0, 0.0, 612.0, 792.0])

    def test_every_font_is_embedded(self):
        for key in ('long', 'full'):
            fonts = self.made[key][2][1]
            self.assertTrue(fonts)
            self.assertTrue(all(emb for _name, emb in fonts), fonts)

    def test_every_text_fill_in_the_pdf_is_black(self):
        for key in ('long', 'full', 'short'):
            for pg in self.made[key][2][0]:
                self.assertTrue(pg['fills'] <= {'0 g', '0 0 0 rg'}, (key, pg['fills']))

    def test_nothing_is_lost_in_the_extracted_text(self):
        for key in ('long', 'full'):
            p = self.made[key][0]
            flat = ats_check._flat(self.text(key))
            shown = rr.renderable(p)
            want = [p['contact']['name']] + [b['text'] for r in shown['roles'] for b in r['bullets']]
            want += [x for r in shown['roles'] for x in (r['company'], r['title'])] + [s['name'] for s in shown['skills']]
            for w in want:
                self.assertIn(ats_check._flat(w), flat, (key, w[:40]))

    def test_reading_order_equals_source_order(self):
        for key in ('long', 'full', 'short'):
            p, out, _probe = self.made[key]
            self.assertEqual(ats_check.order_check(out, p)['problems'], [], key)

    def test_the_gate_passes(self):
        import ats_gate
        if not ats_check.extractor():
            self.fail('No PDF text extractor: ' + ats_check.NO_EXTRACTOR)
        for key in ('long', 'full', 'short'):
            self.assertEqual(ats_gate.check(self.made[key][0], self.made[key][1]), [], key)

    def test_the_cover_note_is_one_measured_page_in_black_with_embedded_fonts(self):
        d = tailor.Draft(cover=[{'text': 'I build reliable services in Python and the tools around them. ' * 3, 'cites': ['skill-python']}] * 3)
        out = Path(self.tmp.name) / 'cover.pdf'
        render_cover.export_pdf(render_cover.render_cover_html(d, full(), POSTING), out)
        pages, fonts = pdf_probe.read(str(out))
        self.assertEqual((rr.page_count(out), len(pages)), (1, 1))
        self.assertTrue(pages[0]['fills'] <= {'0 g', '0 0 0 rg'})
        self.assertTrue(all(emb for _n, emb in fonts))
        long_note = tailor.Draft(cover=[{'text': 'I build reliable services in Python and the tools around them. ' * 12, 'cites': ['skill-python']}] * 9)
        with self.assertRaises(render_cover.TooLong):
            render_cover.export_pdf(render_cover.render_cover_html(long_note, full(), POSTING), Path(self.tmp.name) / 'long-cover.pdf')
        self.assertFalse((Path(self.tmp.name) / 'long-cover.pdf').exists())


class Gate(unittest.TestCase):
    def test_the_reading_order_check_can_run_here(self):
        """Fails, never skips: a computer that cannot read a PDF back cannot say the resume reads in order."""
        self.assertTrue(ats_check.extractor(), ats_check.NO_EXTRACTOR)

    def test_the_gate_is_part_of_npm_run_gates_and_fails_without_an_extractor(self):
        self.assertIn('python3 tools/ats_gate.py', load('package.json')['scripts']['gates'])
        from unittest.mock import patch
        import ats_gate, io, contextlib
        buf = io.StringIO()
        with patch.object(ats_check, 'extractor', return_value=''), contextlib.redirect_stdout(buf):
            self.assertEqual(ats_gate.main(), 1)
        self.assertIn('FAIL ats', buf.getvalue())

    def test_ci_installs_an_extractor_before_the_tests_and_runs_the_gate(self):
        ci = (ROOT / '.github' / 'workflows' / 'ci.yml').read_text('utf-8')
        install, tests, gate = ci.find('install -y --no-install-recommends poppler-utils'), ci.find('unittest discover'), ci.find('tools/ats_gate.py')
        self.assertTrue(0 <= install < tests < gate, 'CI must install poppler-utils before the tests, then run the reading-order gate')


if __name__ == '__main__':
    unittest.main()
