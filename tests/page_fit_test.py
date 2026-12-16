"""Page fit (core/page_fit.py): the spacing bands, the PDF measure (fill, page-break defects, empty role headings),
the compact one-line role, and the search; all without a browser. The bars on real prints are in page_fill_test.py."""
try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core import page_fit, render_resume as rr, resume_style, tailor  # noqa: E402

LONG = json.loads((ROOT / 'tests/fixtures/robin-long.json').read_text('utf-8'))


def classic(prof, fit=None):
    return rr.render_html(prof, options={'style': resume_style.PRESETS['Classic'], 'fit': fit})


class Bands(unittest.TestCase):
    def test_every_step_is_on_its_grid_and_inside_its_band(self):
        for i in range(-100, 101):
            k = page_fit.knobs(i / 100)
            self.assertEqual(resume_style.fit_values(k), (k['lh'], k['gap'], k['size']))
            self.assertLessEqual(abs(k['lh']), 0.07)
            self.assertLessEqual(abs(k['gap']), 1.0)
            self.assertLessEqual(abs(k['size']), 0.3)
            self.assertEqual(k['gap'] * 4, round(k['gap'] * 4))
        self.assertEqual(page_fit.knobs(-1), {'lh': -0.07, 'gap': -1.0, 'size': -0.3})
        self.assertEqual(page_fit.knobs(5), page_fit.knobs(1))   # clamped to the band
        self.assertEqual(page_fit.knobs(0), {'lh': 0.0, 'gap': 0.0, 'size': 0.0})

    def test_exact_size_never_moves_the_size(self):
        for i in range(-100, 101):
            self.assertEqual(page_fit.knobs(i / 100, exact=True)['size'], 0.0)

    def test_a_step_outside_its_band_or_grid_is_refused(self):
        for bad in ({'lh': 0.08}, {'gap': 1.25}, {'gap': 0.3}, {'size': 0.4}, {'size': 0.15}, {'width': 1}):
            with self.assertRaises(ValueError, msg=bad):
                resume_style.fit_values(bad)
        with self.assertRaises(ValueError):
            classic(LONG, {'lh': 0.2})

    def test_no_fit_prints_the_design_as_it_was_and_the_steps_move_it(self):
        self.assertEqual(classic(LONG), classic(LONG, {'lh': 0.0, 'gap': 0.0, 'size': 0.0}))
        loose = classic(LONG, page_fit.knobs(1))
        self.assertNotEqual(classic(LONG), loose)
        self.assertIn('/1.37 ', loose)   # 1.30 + 0.07
        self.assertIn('/1.23 ', classic(LONG, page_fit.knobs(-1)))


def unit_lines(doc, per_page, start_page=1, aside_x=None):
    """Fake bbox lines for a document: each unit one line, per_page lines a page (the main column only)."""
    out, n = [], 0
    for u in page_fit.units(doc):
        if u.flow != 'main':
            continue
        page = start_page + n // per_page
        y = 36 + 14 * (n % per_page)
        out.append((page, 40.0, float(y), float(y + 11), u.text))
        n += 1
    return out


class Measure(unittest.TestCase):
    def setUp(self):
        self.doc = classic(LONG)
        self.blocks = page_fit.units(self.doc)

    def test_units_follow_the_document(self):
        kinds = [u.kind for u in self.blocks]
        self.assertIn('heading', kinds)
        self.assertEqual(sum(1 for u in self.blocks if u.kind == 'bullet'),
                         sum(len(r['bullets']) for r in LONG['roles']) + sum(len(p.get('bullets') or []) for p in LONG.get('projects') or []))
        self.assertEqual(page_fit.empty_headings(self.blocks), [])

    def test_fill_is_the_last_page_text_area_used(self):
        lines = unit_lines(self.doc, 50)
        pages = max(p for p, *_ in lines)
        fill, defects, coverage, empty = page_fit.analyse(self.doc, [(612.0, 792.0)] * pages, lines)
        last = max(y1 for p, _x, _y, y1, _t in lines if p == pages)
        self.assertAlmostEqual(fill, (last - 36) / (792 - 72))
        self.assertEqual(coverage, 1.0)
        self.assertEqual(empty, [])

    def test_a_missing_line_lowers_coverage(self):
        lines = unit_lines(self.doc, 50)
        _f, _d, coverage, _e = page_fit.analyse(self.doc, [(612.0, 792.0)] * 3, lines[:-3])
        self.assertLess(coverage, 1.0)

    def break_after(self, kind, nth=0):
        """Lines with a page break right after the nth unit of `kind` in an entry."""
        idx = [i for i, u in enumerate(self.blocks) if u.kind == kind and u.entry and u.flow == 'main'][nth]
        lines, n = [], 0
        for i, u in enumerate(self.blocks):
            if u.flow != 'main':
                continue
            page = 1 if i <= idx else 2
            lines.append((page, 40.0, 36.0 + n, 47.0 + n, u.text))
            n += 1
        return page_fit.analyse(self.doc, [(612.0, 792.0)] * 2, lines)[1], idx

    def test_a_heading_last_on_a_page_is_a_defect(self):
        defects, idx = self.break_after('org')
        self.assertEqual([d['kind'] for d in defects], ['heading_at_page_end'])
        self.assertEqual(defects[0]['entry'], self.blocks[idx].entry)

    def test_a_lone_bullet_at_the_bottom_or_the_top_is_a_defect(self):
        defects, _ = self.break_after('bullet', 0)   # the first role's first bullet alone at the bottom
        self.assertEqual([d['kind'] for d in defects], ['lone_bullet_at_page_end'])
        entry = self.blocks[[i for i, u in enumerate(self.blocks) if u.kind == 'bullet'][0]].entry
        last = max(i for i, u in enumerate(self.blocks) if u.entry == entry and u.kind == 'bullet')
        nth = [i for i, u in enumerate(self.blocks) if u.kind == 'bullet' and u.entry].index(last - 1)
        defects, _ = self.break_after('bullet', nth)   # its last bullet alone at the top of the next
        self.assertEqual([d['kind'] for d in defects], ['lone_bullet_at_page_top'])

    def test_a_bullet_split_across_pages_is_a_defect(self):
        idx = [i for i, u in enumerate(self.blocks) if u.kind == 'bullet'][1]
        lines, n = [], 0
        for i, u in enumerate(self.blocks):
            if u.flow != 'main':
                continue
            if i == idx:
                half = len(u.text) // 2
                cut = u.text.rfind(' ', 0, half)
                lines += [(1, 40.0, 36.0 + n, 47.0 + n, u.text[:cut]), (2, 40.0, 36.0, 47.0, u.text[cut:])]
            else:
                lines.append((1 if i < idx else 2, 40.0, 36.0 + n, 47.0 + n, u.text))
            n += 1
        defects = page_fit.analyse(self.doc, [(612.0, 792.0)] * 2, lines)[1]
        self.assertIn('bullet_split', [d['kind'] for d in defects])

    def test_a_clean_break_between_roles_is_no_defect(self):
        idx = [i for i, u in enumerate(self.blocks) if u.kind == 'org' and u.entry][1] - 1
        lines, n = [], 0
        for i, u in enumerate(self.blocks):
            if u.flow == 'main':
                lines.append((1 if i <= idx else 2, 40.0, 36.0 + n, 47.0 + n, u.text))
                n += 1
        self.assertEqual(page_fit.analyse(self.doc, [(612.0, 792.0)] * 2, lines)[1], [])

    def test_a_hold_keeps_only_that_entry_together(self):
        defects, _ = self.break_after('bullet', 0)
        held = page_fit.hold(self.doc, page_fit.holds_for(defects))
        self.assertEqual(held.count('class="entry hold-e"'), 1)
        self.assertIn('.hold-e>ul.rest>li:first-child{break-before:avoid}', held)
        self.assertEqual(page_fit.hold(self.doc, frozenset()), self.doc)


class Compact(unittest.TestCase):
    """C1, C2: an older role drops to one line (title, company, dates), then its bullets go, before it leaves."""

    @staticmethod
    def weight(d):
        return sum((1 if r.get('compact') else 2) + len(r['bullets']) for r in d.roles
                   if r['bullets'] or r.get('compact')) + len(d.skills) // 6 - len(d.projects_cut)

    def test_compact_steps_come_before_any_role_leaves_and_print_one_line(self):
        base = tailor.whole_draft(LONG)
        seen = []
        tailor._trim(base, 2, lambda d: seen.append((self.weight(d), [dict(t) for t in d.trimmed])) and False, LONG, True)
        reasons = [t['reason'] for t in seen[-1][1]]
        first_c1 = reasons.index('older role shortened to one line: title, company, dates')
        self.assertLess(first_c1, reasons.index('older role kept as one line, without its bullets'))
        self.assertLess(reasons.index('older role kept as one line, without its bullets'),
                        reasons.index('older role left off to fit the page'))
        limit = next(w for w, t in seen if len(t) == first_c1 + 1)
        cut, before, after = tailor.fit_export(base, LONG, 2, lambda d: 3 if self.weight(d) > limit else 2)
        self.assertEqual((before, after), (3, 2))
        self.assertEqual(cut.trimmed[-1]['reason'], 'older role shortened to one line: title, company, dates')
        shown = tailor.draft_to_profile(cut, LONG)
        old = [r for r in shown['roles'] if r.get('compact')]
        self.assertEqual(len(old), 1)
        doc = rr.render_html(shown, options={'style': resume_style.PRESETS['Classic']})
        self.assertEqual(doc.count('class="entry compact"'), 1)
        self.assertIn('%s, %s' % (old[0]['title'], old[0]['company']), doc)
        self.assertEqual(page_fit.empty_headings(page_fit.units(doc)), [])

    def test_a_compact_role_without_bullets_stays_and_a_bare_full_role_never_prints(self):
        base = tailor.whole_draft(LONG)
        old = base.roles[-1]
        old['compact'], old['bullets'] = True, []
        shown = tailor.draft_to_profile(base, LONG)
        self.assertTrue(shown['roles'][-1]['compact'])
        self.assertEqual(shown['roles'][-1]['bullets'], [])
        for design in ('Classic', 'Folio', 'Two-rail', 'Ledger'):
            doc = rr.render_html(shown, options={'style': resume_style.PRESETS[design]})
            self.assertEqual(page_fit.empty_headings(page_fit.units(doc)), [], design)
            self.assertIn(shown['roles'][-1]['company'], doc, design)
        bare = json.loads(json.dumps(LONG))
        bare['roles'][-1]['bullets'] = []
        doc = classic(bare)
        self.assertNotIn('data-item="%s"' % bare['roles'][-1]['id'], doc)
        self.assertEqual(page_fit.empty_headings(page_fit.units(doc)), [])
        self.assertEqual(rr.left_out(bare)[-1]['kind'], 'role')

    def test_the_report_counts_a_compact_role_as_on_the_page(self):
        base = tailor.whole_draft(LONG)
        base.roles[-1]['compact'], base.roles[-1]['bullets'] = True, []
        self.assertIn(base.roles[-1]['role_id'], {r['role_id'] for r in base.roles if r['bullets'] or r.get('compact')})


class Search(unittest.TestCase):
    """fit_spacing against a fake print whose length grows with looseness: the bands, the budget, the goal."""

    @staticmethod
    def fake(length0, defect_at=None):
        def render(k):
            return json.dumps(k)

        def measure(doc):
            k = json.loads(doc)
            t = (k['lh'] / 0.07 + k['gap'] + k['size'] / 0.3) / 3
            h = length0 * (1 + 0.12 * t)
            pages, fill = int(h) + 1, h - int(h)
            defects = [{'kind': 'heading_at_page_end', 'page': 1, 'entry': 0, 'text': ''}] if defect_at is not None and abs(t - defect_at) < .05 else []
            return page_fit.Layout(pages, fill, defects, [], 1.0, 'fake')
        return render, measure

    def test_lands_in_the_band_within_the_budget(self):
        for h in (1.70, 1.80, 1.90, 1.95, 2.02, 2.06):
            render, measure = self.fake(h)
            best, spent = page_fit.fit_spacing(render, 2, measure_doc=measure)
            self.assertLessEqual(spent, page_fit.SPACING_RENDERS)
            self.assertTrue(page_fit.good(best.layout, 2), (h, best.layout.pages, best.layout.fill))

    def test_short_takes_the_loosest_and_never_goes_over(self):
        render, measure = self.fake(1.30)
        best, spent = page_fit.fit_spacing(render, 2, measure_doc=measure)
        self.assertEqual(best.spacing, page_fit.knobs(1))
        render, measure = self.fake(2.5)
        best, spent = page_fit.fit_spacing(render, 2, measure_doc=measure)
        self.assertEqual(best.spacing, page_fit.knobs(-1))   # still long: content decides, at the tightest
        self.assertLessEqual(spent, page_fit.SPACING_RENDERS)

    def test_a_defect_moves_the_step(self):
        render, measure = self.fake(1.91, defect_at=0)
        best, _ = page_fit.fit_spacing(render, 2, measure_doc=measure)
        self.assertTrue(page_fit.good(best.layout, 2))
        self.assertNotEqual(best.spacing, page_fit.knobs(0))


if __name__ == '__main__':
    unittest.main()
