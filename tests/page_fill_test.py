"""The page-fill bars (LAP L2) on real prints: every synthetic fixture in Classic, Folio, Two-rail and Ledger, on
Letter and A4, exported untailored through core/page_fit.fit_resume and measured with pdftotext. Each bar is pinned:
- pages: within the target of 2; robin-long is exactly 2 in the Gelasio designs (Folio, Two-rail, Ledger);
- fill: 85-97% of the last page where the knowledge base has enough, else the shortfall is reported (stop
  all_used, a notice) after the loosest spacing was tried; a print that had to be cut is always in the band;
- 0 page-break defects, 0 full role headings with nothing under them, no clipped text;
- no bullet dropped that fit before (BEFORE: the bullets each export printed at 460e34a, see docs/page-fill-bars.md);
- every step inside its band.
The table these produce is docs/page-fill-bars.md (tools/page_fill_bars.py)."""
try:   # test isolation first: no real data folder or setting reaches a test (tests/isolation.py)
    from tests import isolation  # noqa: F401
except ImportError:
    import isolation  # noqa: F401
import shutil
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'tools')]
from core import page_fit, render_resume as rr, resume_style, tailor  # noqa: E402
import page_fill_bars as bars  # noqa: E402

BEFORE = {
    ('robin-profile', 'Classic'): (5, 5), ('robin-profile', 'Folio'): (5, 5),
    ('robin-profile', 'Two-rail'): (5, 5), ('robin-profile', 'Ledger'): (5, 5),
    ('robin-long', 'Classic'): (30, 30), ('robin-long', 'Folio'): (29, 30),
    ('robin-long', 'Two-rail'): (30, 30), ('robin-long', 'Ledger'): (30, 30),
    ('robin-full', 'Classic'): (17, 17), ('robin-full', 'Folio'): (17, 17),
    ('robin-full', 'Two-rail'): (17, 17), ('robin-full', 'Ledger'): (17, 17),
    ('senior-profile', 'Classic'): (54, 54), ('senior-profile', 'Folio'): (39, 40),
    ('senior-profile', 'Two-rail'): (53, 54), ('senior-profile', 'Ledger'): (52, 54),
}   # (Letter, A4)
GELASIO = ('Folio', 'Two-rail', 'Ledger')


@unittest.skipUnless(rr.find_browser() and shutil.which('pdftotext'), 'needs a print browser and pdftotext')
class Bars(unittest.TestCase):
    results = None

    @classmethod
    def setUpClass(cls):
        cases = [(name, path, design, page) for name, path in bars.FIXTURES for design in bars.DESIGNS for page in bars.PAGES]

        def one(case):
            name, path, design, page = case
            prof = bars.fixture(path, page)
            res = page_fit.fit_resume(prof, {'style': resume_style.PRESETS[design], 'rgb': ''}, bars.MAX_PAGES)
            total = sum(len(r.get('bullets') or []) for r in prof['roles']) + \
                sum(len(p.get('bullets') or []) for p in prof.get('projects') or [])
            return (name, design, page), (res, total)
        cls.results = dict(one(case) for case in cases)   # serially: one print browser at a time (repo rule)

    def each(self):
        return [(key, res, total) for key, (res, total) in sorted(self.results.items())]

    def test_pages_within_the_target(self):
        for (name, design, page), res, _ in self.each():
            with self.subTest(key=(name, design, page)):
                self.assertLessEqual(res.layout.pages, bars.MAX_PAGES)
                if name == 'robin-long' and design in GELASIO:
                    self.assertEqual(res.layout.pages, 2)

    def test_fill_in_the_band_or_the_shortfall_reported_after_the_loosest_spacing(self):
        for key, res, total in self.each():
            with self.subTest(key=key):
                lay = res.layout
                if page_fit.in_band(lay, bars.MAX_PAGES):
                    self.assertEqual(res.stop, 'target')
                    continue
                self.assertIsNone(res.cut, 'a print that was cut must land in the band')
                self.assertEqual(res.stop, 'all_used')
                self.assertTrue(res.notice)
                self.assertLess(lay.fill, page_fit.LO)   # short, never over-full
                self.assertEqual(bars.bullets(res.doc), total)   # everything the knowledge base has is printed
                self.assertGreater(res.spacing['gap'], 0)          # loosened: toward the loosest step without a defect
        senior = [r for (n, _d, _p), (r, _t) in self.results.items() if n == 'senior-profile']
        self.assertTrue(all(page_fit.in_band(r.layout, 2) for r in senior))

    def test_no_defect_no_empty_heading_no_clipped_text(self):
        for key, res, _ in self.each():
            with self.subTest(key=key):
                self.assertEqual(res.layout.defects, [])
                self.assertEqual(res.defects, [])
                self.assertEqual(res.layout.empty, [])
                self.assertEqual(res.layout.coverage, 1.0)

    def test_no_bullet_dropped_that_fit_before(self):
        for (name, design, page), res, total in self.each():
            with self.subTest(key=(name, design, page)):
                before = BEFORE[(name, design)][bars.PAGES.index(page)]
                self.assertGreaterEqual(bars.bullets(res.doc), before)
                if res.cut is None:
                    self.assertEqual(bars.bullets(res.doc), total)

    def test_every_step_inside_its_band(self):
        for key, res, _ in self.each():
            with self.subTest(key=key):
                self.assertEqual(resume_style.fit_values(res.spacing), (res.spacing['lh'], res.spacing['gap'], res.spacing['size']))



@unittest.skipUnless(rr.find_browser() and shutil.which('pdftotext'), 'needs a print browser and pdftotext')
class CompactCell(unittest.TestCase):
    """One fixture cell in the compact older-role form: robin-long, Classic, Letter, its oldest role kept as one line
    (title, company, dates) with no bullets, as the trim order leaves it (core/tailor._trim, C1 and C2). Fitted
    and printed like every other cell, one browser at a time."""

    def test_the_compact_form_prints_as_one_line_with_nothing_bare(self):
        prof = bars.fixture('tests/fixtures/robin-long.json', 'Letter')
        draft = tailor.whole_draft(prof)
        old = draft.roles[-1]
        old['compact'], old['bullets'] = True, []
        role = next(r for r in prof['roles'] if r['id'] == old['role_id'])
        res = page_fit.fit_resume(prof, {'style': resume_style.PRESETS['Classic'], 'rgb': ''}, bars.MAX_PAGES, draft=draft)
        self.assertEqual(res.doc.count('class="entry compact"'), 1)
        compact = [u for u in page_fit.units(res.doc) if u.compact]
        self.assertEqual([u.kind for u in compact], ['org'])   # one line, nothing under it
        self.assertIn('%s, %s' % (role['title'], role['company']), compact[0].text)
        self.assertIn(role['start'][:4], compact[0].text)
        # on the page: title, company and the dates on one printed line
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            pdf = Path(d) / 'cell.pdf'
            pdf.write_bytes(res.layout.pdf)
            _sizes, lines = page_fit.bbox_lines(pdf)
        at = [(p, y0) for p, _x, y0, _y1, t in lines if role['title'] in t and role['company'] in t]
        self.assertEqual(len(at), 1, lines)
        same = ' '.join(t for p, _x, y0, _y1, t in lines if p == at[0][0] and abs(y0 - at[0][1]) < 2)
        self.assertIn(role['start'][:4], same)
        self.assertLessEqual(res.layout.pages, bars.MAX_PAGES)
        self.assertEqual((res.layout.defects, res.layout.empty, res.layout.coverage), ([], [], 1.0))


if __name__ == '__main__':
    unittest.main()
