#!/usr/bin/env python3
"""The page-fill bars (LAP L2): every synthetic fixture in every design on Letter and A4, as the untailored export
prints it. Counts only, never text. Needs a print browser (CHROME_BIN) and pdftotext.

  page_fill_bars.py            the export as this tree makes it (core/page_fit.fit_resume)
  page_fill_bars.py --before   the export as it was before page_fit: render, and when over the limit the trim
                               order measured at the design's own spacing; measured the same way
  page_fill_bars.py --json     one JSON object per line instead of the table
"""
import copy, json, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from core import page_fit, render_resume as rr, resume_style, tailor  # noqa: E402

FIXTURES = (('robin-profile', 'fixtures/robin-profile.json'), ('robin-long', 'tests/fixtures/robin-long.json'),
            ('robin-full', 'tests/fixtures/robin-full.json'), ('senior-profile', 'tests/fixtures/senior-profile.json'))
DESIGNS = ('Classic', 'Folio', 'Two-rail', 'Ledger')
PAGES = ('Letter', 'A4')
MAX_PAGES = 2


def fixture(path, page):
    p = json.loads((ROOT / path).read_text('utf-8'))
    p = copy.deepcopy(p)
    prefs = p.setdefault('preferences', {})
    prefs['render'] = dict(prefs.get('render') or {}, page=page)
    return p


def bullets(doc):
    return sum(1 for u in page_fit.units(doc) if u.kind == 'bullet')


def after(prof, design):
    res = page_fit.fit_resume(prof, {'style': resume_style.PRESETS[design], 'rgb': ''}, MAX_PAGES)
    return res.layout, res.doc, {'spacing': res.spacing, 'renders': res.renders, 'stop': res.stop}


def before(prof, design):
    opts = {'style': resume_style.PRESETS[design], 'rgb': ''}
    doc = rr.render_html(prof, options=opts)
    lay = page_fit.measure(doc)
    if lay.pages > MAX_PAGES:
        cut, _, _ = tailor.fit_export(tailor.whole_draft(prof), prof, MAX_PAGES, tailor.measured(prof, None, opts))
        doc = tailor.render(cut, prof, options=opts)
        lay = page_fit.measure(doc)
    return lay, doc, {}


def rows(mode):
    for name, path in FIXTURES:
        for design in DESIGNS:
            for page in PAGES:
                lay, doc, extra = mode(fixture(path, page), design)
                yield dict(fixture=name, design=design, page=page, pages=lay.pages,
                           fill=None if lay.fill is None else round(100 * lay.fill, 1),
                           defects=None if lay.defects is None else len(lay.defects),
                           defect_kinds=sorted({d['kind'] for d in lay.defects or []}),
                           empty_headings=len(lay.empty), bullets=bullets(doc),
                           coverage=None if lay.coverage is None else round(lay.coverage, 3), **extra)


def main(argv):
    mode = before if '--before' in argv else after
    out = list(rows(mode))
    if '--json' in argv:
        for r in out:
            print(json.dumps(r, sort_keys=True))
        return 0
    print('| fixture | design | page | pages | last-page fill % | defects | empty headings | bullets |')
    print('|---|---|---|---|---|---|---|---|')
    for r in out:
        print('| %(fixture)s | %(design)s | %(page)s | %(pages)s | %(fill)s | %(defects)s | %(empty_headings)s | %(bullets)s |' % r)
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
