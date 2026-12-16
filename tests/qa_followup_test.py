"""Offline checks for the seven print designs, the Settings workflow and legacy data."""
try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import json
import os
import sys
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'tests')]
from core import paths, render_resume as rr, resume_design, resume_style as styles, tailor
from server import app, resume_preview
from tools.editor_evidence import geometry
import resume_style_test as helpers


def designs():
    for name, style in styles.PRESETS.items():
        if style['image'] == 'off':
            yield name, dict(style=style)
    yield 'Picture', dict(style=dict(styles.PRESETS['Margin'], image='circle'), rgb=helpers.RGB)


def held_block(path, style):
    """The height, in pt, of the first two list items at the top of page 2 (a held pair moves as one block)."""
    from tools.editor_evidence import pdf_probe
    pages, _ = pdf_probe.read(path)
    rows = pdf_probe.text_lines(pages[1])
    left = 43.2 if style == styles.PRESETS['Folio'] else 39.6
    indent = 12 if style['markers'] else 10
    starts = [i for i, (_y, x, _t) in enumerate(rows) if abs(x - left - indent) >= 1]
    end = starts[2] if len(starts) > 2 else len(rows) - 1
    return rows[0][0] - rows[end][0]


def profiles():
    yield 1, json.loads((ROOT / 'fixtures/robin-profile.json').read_text())
    yield 2, helpers.fixture('robin-long')


class Workflow(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.enterContext(patch.object(paths, 'data_dir', return_value=self.root))
        self.request = helpers.Requests().request

    def test_migrations(self):
        cases = [
            (None, ['Index', 'Index'], [5, 5], 'Index', 'ledger'),
            (None, ['Folio', 'Index'], [20, 10], 'Folio', 'two-rail'),
            ('Margin', [], [], 'Margin', 'classic'),
            (None, [], [], 'Classic', 'classic'),
            ('Margin', ['Folio', 'Index'], [20, 10], 'Folio', 'two-rail'),
            ('Folio', ['Margin', 'Index'], [10, 10], 'Index', 'ledger'),
        ]
        for i, (old, names, times, expected, cover) in enumerate(cases):
            root = self.root / str(i)
            with self.subTest(case=i), patch.object(paths, 'data_dir', return_value=root):
                paths.drafts_dir().mkdir(mode=0o700, parents=True)
                if old:
                    app._write_json(root / 'resume-design.json', dict(style=styles.PRESETS[old]))
                for j, name in enumerate(names):
                    f = tailor.draft_path(str(j))
                    app._write_json(f, dict(preset=name, cover_layout=['two-rail', 'ledger'][j],
                                            tailored_at=times[j] if j else 1, exported_at=times[j] if not j else 1,
                                            posting_id=str(j)))
                    os.utime(f, (100+j, 100+j))
                first = resume_design.design()
                backup = json.loads((root / 'resume-choices.backup.json').read_text())
                self.assertEqual(first['style'], styles.PRESETS[expected])
                self.assertEqual(first['cover_layout'], cover)
                self.assertEqual(backup['_global'], dict(style=styles.PRESETS[old]) if old else None)
                for j, name in enumerate(names):
                    choice = backup[str(j) + '.json']
                    self.assertEqual((choice['preset'], choice['last_used']), (name, times[j]))
                    data = json.loads(tailor.draft_path(str(j)).read_text())
                    self.assertEqual(set(data), {'posting_id', 'tailored_at', 'exported_at'})
                def snapshot():
                    return {f: (f.read_bytes(), f.stat().st_mtime_ns) for f in root.rglob('*.json')}
                before = snapshot()
                self.assertEqual(resume_design.design(), first)
                self.assertEqual(snapshot(), before)
                self.assertTrue(all(f.stat().st_mode & 0o777 == 0o600 for f in before))

    def test_prior_archive_and_interrupted_migration(self):
        old = self.root / 'resume-choices.backup.json'
        old.write_text('{}')
        file = tailor.draft_path('demo')
        app._write_json(file, dict(style=styles.PRESETS['Folio'], last_used='2026-12-01T12:00:00Z'))
        app._write_json(self.root / 'resume-design.json', dict(style=styles.PLAIN))
        write = resume_design._write

        def interrupt(path, data):
            if path.name == 'resume-design.json':
                raise OSError('interrupted')
            write(path, data)

        with patch.object(resume_design, '_write', interrupt), self.assertRaises(OSError):
            resume_design.design()
        self.assertNotIn('style', json.loads(file.read_text()))
        self.assertEqual(old.read_text(), '{}')
        self.assertEqual(resume_design.design()['style'], styles.PRESETS['Folio'])

    def test_export_ignores_job_choices(self):
        p = helpers.fixture()
        tailor.save_draft(tailor.whole_draft(p), 'demo')
        seen = []

        def export(doc, path):
            seen.append(doc)
            path.write_bytes(b'/Type /Page')

        with patch.object(rr, 'export_pdf', export), patch.object(app, '_ats', return_value={}):
            for name in ('Index', 'Margin'):
                resume_design.design({'preset': name})
                for route in ('/api/drafts/demo/export', '/api/postings/demo/export-untailored'):
                    for payload in ({'preset': 'Folio'}, {'style': json.dumps(styles.PLAIN)}, {'template': 'ledger'}):
                        status, result = self.request(route, payload)
                        self.assertEqual((status, result['template']), (200, name))
                        # the saved design, at the spacing page fit chose for it (core/page_fit.py)
                        self.assertEqual(seen[-1], styles.render(p, styles.PRESETS[name], fit=result['fit']['spacing']))
            self.assertGreater(json.loads((self.root / 'design-usage.json').read_text())['demo.json'], 0)

    def test_tailor_and_cover(self):
        p = helpers.fixture()
        resume_design.design({'preset': 'Index', 'cover_layout': 'two-rail'})
        with patch.object(app.provider_mod, 'load', return_value=object()), \
                patch.object(tailor, 'tailor', return_value=tailor.whole_draft(p)), \
                patch.object(tailor, 'measured', return_value=lambda d: 1) as measure:
            status, data = self.request('/api/postings/demo/tailor', {'preset': 'Folio'})
            self.assertEqual(status, 200)
            self.assertEqual(measure.call_args.kwargs['options']['style'], styles.PRESETS['Index'])
            self.assertNotIn('layouts', data)
            self.assertTrue((self.root / 'design-usage.json').exists())
        with patch.object(app.render_cover, 'render_cover_html', return_value='') as render, \
                patch.object(app.render_cover, 'fit_problem', return_value='stop'):
            self.request('/api/drafts/demo/export-cover', {'template': 'ledger'})
            self.assertEqual(render.call_args.args[-1], 'two-rail')

    def test_tailor_fill_route(self):
        p = helpers.fixture('robin-long')
        thin = tailor.whole_draft(p)
        for role in thin.roles:
            del role['bullets'][2:]
        resume_design.design({'preset': 'Folio'})
        with patch.object(rr, 'find_browser', return_value=None), \
                patch.object(app.provider_mod, 'load', return_value=object()), \
                patch.object(tailor, 'tailor', return_value=thin):
            status, filled = self.request('/api/postings/demo/tailor', {}, profile=p)
            self.assertEqual(status, 200, filled.get('error'))
            self.assertEqual(filled['fill_stats']['measure'], 'estimate')
            self.assertEqual(filled['fill_stats']['stop'], 'target')
            status, preview = self.request('/api/resume-preview', dict(posting='demo', draft=True), profile=p)
            self.assertEqual(status, 200, preview.get('error'))
            self.assertEqual(preview['pages'], 2)
            self.assertTrue(85 <= preview['fill'] <= 100)

    def test_sample_settings_and_gate(self):
        for route in ('/api/postings/demo/tailor', '/api/drafts/demo/export', '/api/drafts/demo/export-cover',
                      '/api/postings/demo/export-untailored', '/api/resume-preview'):
            self.assertEqual(self.request(route, {'preset': 'Folio'}, token=False)[0], 401)
        code, sample = self.request('/api/resume-preview', {'cover_layout': 'ledger', 'save': True})
        self.assertEqual(code, 200)
        self.assertTrue(sample['sample'])
        self.assertIn('Robin Example', sample['html'])
        self.assertEqual(resume_design.design()['cover_layout'], 'ledger')
        self.assertEqual(len(sample['presets']), 7)

    def test_only_fitted_frames(self):
        p = helpers.fixture('robin-long')
        resume_design.design({'preset': 'Folio'})
        with patch.object(rr, 'find_browser', return_value=None), \
                patch.object(resume_preview, 'paged', wraps=resume_preview.paged) as frames:
            status, data = self.request('/api/resume-preview', dict(posting='demo'), profile=p)
        self.assertEqual(status, 200)
        self.assertEqual(data['pages'], 2)
        self.assertEqual(frames.call_count, 1)
        count = resume_preview.estimated_count(frames.call_args.args[0], styles.PRESETS['Folio'])
        self.assertEqual((count, round(100 * count.fill)), (2, data['fill']))

    def test_frames(self):
        with patch.object(rr, 'find_browser', return_value=None):
            for pages, p in profiles():
                for name, options in designs():
                    with self.subTest(pages=pages, design=name):
                        payload = dict(options, posting='demo', style=json.dumps(options['style']))
                        code, data = self.request('/api/resume-preview', payload, profile=p)
                        self.assertEqual(code, 200, data.get('error'))
                        self.assertEqual(data['pages'], pages)
                        self.assertIn('column-fill:auto', data['html'])
                        self.assertNotIn('<script', data['html'])
                        self.assertIn('nonce="' + app.PREVIEW_NONCE_SLOT + '"', data['html'])
                        self.assertTrue(25 <= data['fill'] <= 100)
                        if pages == 2:
                            count = data['pages']
                            style = options['style']
                            leading = 1.36 if name == 'Folio' else 1.33 if style['body'] == 'serif' else 1.30
                            pitch = round(style['size'] * leading / .75) * .75
                            minimum = resume_preview.block_minimum(style, count.next_role, count.lines, pitch)
                            self.assertTrue(count.first_gap <= 24 or count.first_gap < minimum)
                        self.assertNotRegex(data['html'], r'<li\b[^>]*>[^<]*<br\b')
                        self.assertEqual(data['html'].count('<img'), int(name == 'Picture'))

    @unittest.skipUnless(rr.find_browser(), 'requires a print browser')
    def test_pdf_parity(self):
        for pages, p in profiles():
            cases = list(designs())
            if pages == 2:
                cases.append(('Custom Ledger', dict(style=dict(styles.PRESETS['Ledger'], accent='#123456'))))
            for name, opts in cases:
                with self.subTest(pages=pages, design=name):
                    resume_design.design(opts)
                    with patch.object(app.profile_mod, 'exists', return_value=True), \
                            patch.object(app.profile_mod, 'load', return_value=p):
                        code, data = self.request('/api/resume-preview', {})
                    self.assertEqual(code, 200, data.get('error'))
                    self.assertFalse(data['estimated'])
                    self.assertNotRegex(data['html'], r'<li\b[^>]*>[^<]*<br\b')
                    status, pdf = self.request('/api/postings/demo/export-untailored', {}, profile=p)
                    self.assertEqual(status, 200, pdf)
                    self.assertEqual(data['pages'], rr.page_count(self.root / 'out' / pdf['file']))
                    self.assertEqual(data['pages'], pages)
                    measured = geometry(self.root / 'out' / pdf['file'], opts['style'], p)
                    self.assertEqual(data['pages'], measured['pdf_pages'])
                    self.assertAlmostEqual(data['fill'], measured['pdf_fill'], delta=3)
                    if pages == 2:
                        gap = measured['first_gap']
                        # an entry page fit kept together (a lone bullet otherwise at the top of page 2) moves as one
                        # block: the gap it leaves is less than that block, measured at the top of page 2
                        least = held_block(self.root / 'out' / pdf['file'], opts['style']) if pdf['fit']['kept_together'] else 0
                        self.assertTrue(gap <= 24 or gap < max(measured['block_min'], least), (measured, least, pdf['fit']))
                        if name in ('Ledger', 'Custom Ledger'):
                            for pitch in measured['pitch']:
                                self.assertAlmostEqual(pitch, 13.97, delta=.5)

    def test_family_gate(self):
        self.assertEqual(self.request('/api/role-family', {}, token=False)[0], 401)
        with patch.object(app.Handler, '_picks_profile', return_value=helpers.fixture('robin-long')):
            self.assertEqual(self.request('/api/role-family', {}), (200, {'inferred': 'engineering'}))


class PrintRules(unittest.TestCase):
    def test_geometry(self):
        for name, opts in designs():
            with self.subTest(design=name):
                html = rr.render_html(helpers.fixture('robin-long'), options=opts)
                style = opts['style']
                leading = '1.36' if name == 'Folio' else '1.33' if style['body'] == 'serif' else '1.30'
                self.assertIn('var(--size)/' + leading, html)
                self.assertIn('--size:%spt' % style['size'], html)
                self.assertIn('margin:0.5in ' + ('0.6in' if name == 'Folio' else '0.55in'), html)
                self.assertIn('margin:calc(10pt * var(--k)) 0 4pt;padding:0 0 3pt', html)
                self.assertIn('.entry + .entry{margin-top:calc(6pt * var(--k))}', html)
                self.assertIn('ul{margin:2pt 0 0;padding:0 0 0 12pt', html)
                self.assertIn('li{break-inside:auto;orphans:2;widows:2}', html)
                self.assertNotIn('break-before:avoid', html)
                self.assertNotIn('.keep{break-inside:avoid', html)
                if name == 'Index':
                    self.assertIn('padding-left:10pt;text-indent:-10pt', html)
                    self.assertIn('li + li,ul.rest{margin-top:3pt}', html)
                else:
                    self.assertIn('margin-left:-9pt', html)
                    self.assertIn('li + li{margin-top:1.5pt}', html)
                if style['layout'] == 'two-column':
                    self.assertIn('float:right;box-sizing:content-box;width:2.1in', html)
                    self.assertIn('margin-left:3pt;border-left:1pt solid var(--accent);padding-left:10pt', html)
                    self.assertIn('</header>\n<aside>', html)
                    self.assertNotIn('display:grid', html)

    def test_overflow(self):
        p = helpers.fixture('robin-long')
        p['skills'] = [dict(id='s%d' % i, name='Skill %d' % i, category='') for i in range(200)]
        html = styles.render(p, styles.PRESETS['Ledger'])
        self.assertNotIn('<aside>', html)
        self.assertLess(html.index('>Experience<'), html.index('>Skills<'))
        self.assertIn('Skill 199', html)

    def test_fill(self):
        p = helpers.fixture('robin-long')
        d = tailor.whole_draft(p)
        for role in d.roles:
            del role['bullets'][2:]
        style = styles.PRESETS['Folio']

        def measure(trial):
            doc = tailor.render(trial, p, options=dict(style=style))
            pages, fill, _ = resume_preview.estimate(resume_preview.describe(doc)['nodes'], style, 525.6, 720)
            count = rr.PageCount(pages)
            count.fill = fill
            return count

        with patch.object(tailor, 'check_line', wraps=tailor.check_line) as guard:
            result = tailor.fill_to_target(d, p, 2, measure)
            added = result.added
            self.assertGreaterEqual(len(added), 8)
            source = {b['id']: (i, b['text']) for i, r in enumerate(p['roles']) for b in r['bullets']}
            order = []
            for item in added:
                i, text = source[item['cites'][0]]
                order.append(i)
                self.assertEqual(item['text'], text)
                self.assertTrue(any(c.args[:2] == (text, item['cites']) for c in guard.call_args_list))
            self.assertEqual(order, sorted(order))
        count = measure(result)
        self.assertEqual(count, 2)
        self.assertTrue(.85 <= count.fill <= 1)
        p['deny'] = [added[0]['text']]
        self.assertNotIn(added[0], tailor.fill_to_target(d, p, 2, measure).added)

    def test_fill_stops_before_overflow_and_checks_skills(self):
        p = helpers.fixture('robin-long')
        d = tailor.whole_draft(p)
        d.skills.clear()
        p['deny'] = [p['skills'][0]['name']]
        def measure(trial):
            count = rr.PageCount(3 if len(trial.skills) > 1 else 2)
            count.fill = .6
            return count
        with patch.object(tailor, 'check_line', wraps=tailor.check_line) as guard:
            result = tailor.fill_to_target(d, p, 2, measure)
        skill = p['skills'][1]
        self.assertEqual(result.skills, [skill['id']])
        self.assertTrue(any(c.args[:2] == (skill['name'], [skill['id']]) for c in guard.call_args_list))
        self.assertEqual(result.fill_stats['stop'], 'page_cap')

    def test_baseline(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'print.pdf'
            for y in (864, 1824):
                path.write_bytes(b'1 0 obj /Type /Pages /Kids [2 0 R] endobj\n2 0 obj /Contents 3 0 R endobj\n'
                                 b'3 0 obj /FlateDecode stream\n' + zlib.compress(b'1 0 0 -1 50 %d Tm' % y) +
                                 b'\nendstream endobj')
                self.assertAlmostEqual(rr.last_fill(path, 2, 960), .9)

    def test_accessibility(self):
        css = (ROOT / 'web/app.css').read_text()
        self.assertIn('.style-editor :focus-visible { outline: 2px', css)
        self.assertIn('prefers-reduced-motion: reduce', css)
        js = (ROOT / 'web/pick.js').read_text()
        self.assertNotIn('cover-layout', js)
        self.assertIn('Edit in Settings', js)
        self.assertNotRegex(js, r'innerHTML|outerHTML|insertAdjacentHTML|document\.write')


class RevisionFive(unittest.TestCase):
    def test_paragraphs(self):
        with patch.object(rr, 'find_browser', return_value=None):
            for pages, p in profiles():
                for name, opts in designs():
                    with self.subTest(design=name, pages=pages):
                        doc = rr.render_html(p, options=opts)
                        self.assertNotRegex(doc, r'<li\b[^>]*>[^<]*<br\b')

    def test_floor_before_target(self):
        p = helpers.fixture('robin-long')
        d = tailor.whole_draft(p)
        for role in d.roles:
            del role['bullets'][1:]
        d.roles.pop()
        count = rr.PageCount(2)
        count.fill = .9
        result = tailor.fill_to_target(d, p, 2, lambda _: count)
        self.assertEqual({r['role_id']: len(r['bullets']) for r in result.roles},
                         {r['id']: min(3, len(r['bullets'])) for r in p['roles']})

    def test_ledger_body(self):
        doc = styles.render(helpers.fixture('robin-long'), styles.PRESETS['Ledger'])
        self.assertIn('body p,body li,body h3{line-height:1.33}', doc)

    def test_unreadable_baseline(self):
        doc = styles.render(helpers.fixture(), styles.PLAIN)
        with patch.object(rr, 'find_browser', return_value=True), \
                patch.object(rr, 'measure_pages', return_value=rr.PageCount(1)):
            data = resume_preview.paged(doc, styles.PLAIN, 'test')
            self.assertIsNone(data['fill'])
            self.assertFalse(data['estimated'])

    def test_family(self):
        from core import match, profile
        headline = 'Software Engineering Leader'
        jobs = [dict(id=t, title=t) for t in ('Sales Director', 'Engineering Director')]
        for titles, skills, explicit, kept in [
                (['Director of Software Development', 'Senior Lead Developer'], [], '', 1),
                (['Manager', 'Consultant'], ['Python', 'Distributed systems'], '', 1),
                (['Engineering Manager'], [], 'Sales', 0),
                (['Sales Director', 'Platform Lead', 'CTO'], [], '', 1),
                (['Sales Director', 'Platform Lead'], [], '', 1),
                (['Software Engineer'], [], 'HR', None)]:
            with self.subTest(titles=titles, explicit=explicit):
                p = profile.empty_profile()
                if titles[0] == 'Director of Software Development':
                    p['headlines'] = [dict(id='h', text=headline)]
                if titles == ['Sales Director', 'Platform Lead']:
                    p['summary'] = 'Technology leader'
                p['roles'] = [dict(id=t, title=t, bullets=[]) for t in titles]
                p['skills'] = [dict(id=s, name=s) for s in skills]
                p['preferences']['role_family'] = explicit
                rows = match.rank(p, jobs)
                self.assertEqual([r.posting_id for r in rows if not r.below_floor],
                                 [] if kept is None else [jobs[kept]['id']])
                for row in rows:
                    if row.below_floor:
                        self.assertIn('outside your role family', row.reasons)
        self.assertIn('Target role family', (ROOT / 'web/profile.js').read_text())


    def test_other_families(self):
        from core import match
        for title, family in [('Business Development Manager', 'sales'), ('SEO Lead', 'marketing'),
                              ('Talent Acquisition', 'recruiting'), ('Controller', 'finance'),
                              ('Help Desk Lead', 'customer support'), ('Employee Relations', 'hr'),
                              ('Litigation Specialist', 'legal')]:
            with self.subTest(title=title):
                self.assertEqual(match._infer_function({'roles': [{'title': title}]}), family)


class RevisionSix(unittest.TestCase):
    def test_collisions(self):
        from core import match, profile
        kept = ['Support Engineer', 'People Platform Engineer', 'Sourcing Systems Developer',
                'Engineering Manager, Support Platform', 'Customer Success Engineer', 'Data Operations Engineer',
                'Law Architect', 'Contracts SRE', 'Benefits Site Reliability', 'Brand Technical Lead',
                'People Data', 'Support Development', 'Software Support', 'People Platform']
        hidden = ['Customer Support Manager', 'Sourcing Recruiter', 'People Partner', 'Customer Success Manager',
                  'Sales Operations Analyst', 'Support Engineeringly', 'Civil Engineer']
        p = profile.empty_profile()
        for family in ('Engineering', 'Engineering leadership'):
            p['preferences']['role_family'] = family
            for title in kept + hidden:
                with self.subTest(title=title, family=family):
                    row, = match.rank(p, [dict(id=title, title=title)])
                    self.assertEqual((row.below_floor, 'outside your role family' in row.reasons),
                                     (title in hidden, title in hidden))

    def test_minimum(self):
        for lines, legal in [(3, 3), (5, 2), (1, 1)]:
            with self.subTest(lines=lines):
                self.assertEqual(resume_preview.block_minimum(styles.PLAIN, True, lines, 13.25),
                                 6 + (2 + legal) * 13.25)
                self.assertEqual(resume_preview.block_minimum(styles.PLAIN, False, lines, 13.25), 1.5 + legal * 13.25)
                self.assertEqual(resume_preview.block_minimum(styles.PRESETS['Index'], False, lines, 13), 3 + legal * 13)

    def test_visible_merge(self):
        p = helpers.fixture('robin-long')
        p['roles'] = p['roles'][:1]
        items = p['roles'][0]['bullets'] = p['roles'][0]['bullets'][:3]
        merged = dict(text=' '.join(b['text'] for b in items), cites=[b['id'] for b in items])
        draft = tailor.build_draft(p, dict(id='demo'), dict(bullets=[merged]))
        self.assertFalse(draft.rejected)
        count = rr.PageCount(1)
        count.fill = .9
        with patch.object(tailor, 'check_line', wraps=tailor.check_line) as guard:
            fitted, _, _ = tailor.fit_export(draft, p, 2, lambda _: count)
        for result in (fitted, tailor.fill_to_target(draft, p, 2, lambda _: count)):
            shown = rr.renderable(tailor.draft_to_profile(result, p))
            self.assertEqual([b['text'] for b in shown['roles'][0]['bullets']], [b['text'] for b in items])

        self.assertEqual([c.args[:2] for c in guard.call_args_list], [(b['text'], [b['id']]) for b in items])
        shown = app._checked_resume(p, {}, draft)
        self.assertEqual([b['text'] for b in shown['roles'][0]['bullets']], [b['text'] for b in items])
        partial = dict(text=' '.join(b['text'] for b in items[:2]), cites=merged['cites'][:2])
        thin = tailor.build_draft(p, dict(id='demo'), dict(bullets=[partial]))
        topped, _, _ = tailor.fit_export(thin, p, 2, lambda _: count)
        self.assertEqual([b['text'] for b in topped.roles[0]['bullets']], [b['text'] for b in items])
        p['deny'] = [items[0]['text']]
        blocked = tailor.build_draft(dict(p, deny=[]), dict(id='demo'), dict(bullets=[merged]))
        safe, _, _ = tailor.fit_export(blocked, p, 2, lambda _: count)
        self.assertEqual([b['text'] for b in safe.roles[0]['bullets']], [b['text'] for b in items[1:]])

    def test_editor_layout(self):
        css = (ROOT / 'web/app.css').read_text()
        self.assertIn('minmax(480px, 1fr)', css)
        self.assertIn('.style-preview { position: sticky', css)
        self.assertIn('.style-preview { grid-row: 1', css)
        js = (ROOT / 'web/pick.js').read_text()
        self.assertLess(js.index('Header picture'), js.index('Cover letter layout'))
        self.assertIn("el('legend', { text: 'Cover letter' })", js)

    def test_custom_ledger(self):
        style = dict(styles.PRESETS['Ledger'], accent='#123456')
        doc = styles.render(helpers.fixture('robin-long'), style)
        self.assertIn('body p,body li,body h3{line-height:1.33}', doc)

    def test_pdf_three_line_opening(self):
        # Print baselines from the bottom edge, marker at +3 and wraps at +12.
        first = [(112.25, 42.6, 'First'), (99, 51.6, 'wrap')]
        second = [(742, 39.6, 'Example Corp'), (728.75, 39.6, 'Engineer'),
                  (713.5, 42.6, 'Bullet'), (700.25, 51.6, 'wrap'), (687, 51.6, 'wrap'),
                  (672.25, 42.6, 'Next')]
        pages = [dict(box=[0, 0, 612, 792], items=[(x, y, t) for y, x, t in rows])
                 for rows in (first, second)]
        with patch('tools.pdf_probe.read', return_value=(pages, {})):
            result = geometry(None, styles.PLAIN, dict(roles=[dict(company='Example Corp')]))
        self.assertEqual(result['first_gap'], 63)
        self.assertEqual(result['role_min'], 72.25)

    def test_oldest_floor_before_spare_skills(self):
        p = helpers.fixture('robin-long')
        for role in p['roles']:
            del role['bullets'][3:]
        draft = tailor.whole_draft(p)
        budget = sum(len(r['bullets']) for r in draft.roles) + 1

        def pages(d):
            return 3 if sum(len(r['bullets']) for r in d.roles) + len(d.skills) > budget else 2

        fitted, _, after = tailor.fit_export(draft, p, 2, pages)
        self.assertEqual(after, 2)
        self.assertEqual([len(r['bullets']) for r in fitted.roles], [3] * len(p['roles']))
