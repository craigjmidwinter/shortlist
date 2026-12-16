# Page-fill bars

Every synthetic fixture, exported untailored (the whole profile, page limit 2), in each measured design on
Letter and A4. **Before**: the export at 460e34a (render, and the trim order when over the limit).
**After**: `core/page_fit.fit_resume`: render, measure the PDF, fit the spacing in its bands, and only then
cut. Both measured the same way (`pdftotext -bbox-layout`, see `core/page_fit.py`). Regenerate with
`python3 tools/page_fill_bars.py` (and `--before` on the older tree); `tests/page_fill_test.py` pins each bar.

Fill is the share of the last page's text area used. Defects are page-break defects measured on the PDF (a
heading last on a page, a lone bullet at the top or bottom of a page, a bullet split across pages). Spacing
is line height / gap steps / size in pt, against the design's own values. Stop `all_used`: the knowledge
base has nothing more to print, so the shortfall is reported (with a notice) after the loosest spacing that
prints without a defect.

| fixture | design | page | pages before → after | fill % before → after | defects before → after | empty role headings | bullets before → after | spacing (lh, gap, size) | stop |
|---|---|---|---|---|---|---|---|---|---|
| robin-profile | Classic | Letter | 1 → 1 | 50.7 → 56.9 | 0 → 0 | 0 → 0 | 5 → 5 | +0.07, +1.00, +0.3 | all_used |
| robin-profile | Classic | A4 | 1 → 1 | 49.1 → 53.2 | 0 → 0 | 0 → 0 | 5 → 5 | +0.07, +1.00, +0.3 | all_used |
| robin-profile | Folio | Letter | 1 → 1 | 60.5 → 65.3 | 0 → 0 | 0 → 0 | 5 → 5 | +0.07, +1.00, +0.3 | all_used |
| robin-profile | Folio | A4 | 1 → 1 | 56.6 → 61.1 | 0 → 0 | 0 → 0 | 5 → 5 | +0.07, +1.00, +0.3 | all_used |
| robin-profile | Two-rail | Letter | 1 → 1 | 40.6 → 43.7 | 0 → 0 | 0 → 0 | 5 → 5 | +0.07, +1.00, +0.3 | all_used |
| robin-profile | Two-rail | A4 | 1 → 1 | 38.0 → 40.9 | 0 → 0 | 0 → 0 | 5 → 5 | +0.07, +1.00, +0.3 | all_used |
| robin-profile | Ledger | Letter | 1 → 1 | 46.7 → 50.4 | 0 → 0 | 0 → 0 | 5 → 5 | +0.07, +1.00, +0.3 | all_used |
| robin-profile | Ledger | A4 | 1 → 1 | 43.7 → 47.1 | 0 → 0 | 0 → 0 | 5 → 5 | +0.07, +1.00, +0.3 | all_used |
| robin-long | Classic | Letter | 2 → 2 | 78.6 → 91.0 | 1 → 0 | 0 → 0 | 30 → 30 | +0.04, +0.75, +0.2 | target |
| robin-long | Classic | A4 | 2 → 2 | 66.2 → 72.3 | 0 → 0 | 0 → 0 | 30 → 30 | +0.03, +0.50, +0.1 | all_used |
| robin-long | Folio | Letter | 2 → 2 | 98.4 → 91.7 | 1 → 0 | 0 → 0 | 29 → 30 | -0.06, -0.75, -0.2 | target |
| robin-long | Folio | A4 | 2 → 2 | 93.3 → 93.3 | 0 → 0 | 0 → 0 | 30 → 30 | +0.00, +0.00, +0.0 | target |
| robin-long | Two-rail | Letter | 2 → 2 | 74.7 → 89.8 | 0 → 0 | 0 → 0 | 30 → 30 | +0.06, +0.75, +0.3 | target |
| robin-long | Two-rail | A4 | 2 → 2 | 62.1 → 75.6 | 1 → 0 | 0 → 0 | 30 → 30 | +0.07, +1.00, +0.3 | all_used |
| robin-long | Ledger | Letter | 2 → 2 | 82.5 → 85.3 | 0 → 0 | 0 → 0 | 30 → 30 | +0.03, +0.50, +0.1 | target |
| robin-long | Ledger | A4 | 2 → 2 | 69.4 → 83.6 | 1 → 0 | 0 → 0 | 30 → 30 | +0.07, +1.00, +0.3 | all_used |
| robin-full | Classic | Letter | 2 → 2 | 30.8 → 32.0 | 0 → 0 | 0 → 0 | 17 → 17 | +0.03, +0.50, +0.1 | all_used |
| robin-full | Classic | A4 | 2 → 2 | 22.1 → 31.4 | 0 → 0 | 0 → 0 | 17 → 17 | +0.07, +1.00, +0.3 | all_used |
| robin-full | Folio | Letter | 2 → 2 | 49.4 → 51.2 | 0 → 0 | 0 → 0 | 17 → 17 | +0.03, +0.50, +0.1 | all_used |
| robin-full | Folio | A4 | 2 → 2 | 38.1 → 50.2 | 1 → 0 | 0 → 0 | 17 → 17 | +0.07, +1.00, +0.3 | all_used |
| robin-full | Two-rail | Letter | 2 → 2 | 18.8 → 29.3 | 1 → 0 | 0 → 0 | 17 → 17 | +0.07, +1.00, +0.3 | all_used |
| robin-full | Two-rail | A4 | 2 → 2 | 13.2 → 13.7 | 0 → 0 | 0 → 0 | 17 → 17 | +0.04, +0.50, +0.2 | all_used |
| robin-full | Ledger | Letter | 2 → 2 | 26.6 → 33.4 | 1 → 0 | 0 → 0 | 17 → 17 | +0.07, +1.00, +0.3 | all_used |
| robin-full | Ledger | A4 | 2 → 2 | 20.5 → 21.7 | 0 → 0 | 0 → 0 | 17 → 17 | +0.06, +0.75, +0.2 | all_used |
| senior-profile | Classic | Letter | 2 → 2 | 97.1 → 92.7 | 0 → 0 | 0 → 0 | 54 → 54 | -0.02, -0.25, -0.1 | target |
| senior-profile | Classic | A4 | 2 → 2 | 96.5 → 96.5 | 0 → 0 | 0 → 0 | 54 → 54 | +0.00, +0.00, +0.0 | target |
| senior-profile | Folio | Letter | 2 → 2 | 99.3 → 93.7 | 0 → 0 | 0 → 0 | 39 → 48 | -0.07, -1.00, -0.3 | target |
| senior-profile | Folio | A4 | 2 → 2 | 98.7 → 91.5 | 0 → 0 | 0 → 0 | 40 → 48 | -0.07, -1.00, -0.3 | target |
| senior-profile | Two-rail | Letter | 2 → 2 | 95.6 → 87.3 | 0 → 0 | 0 → 0 | 53 → 54 | -0.02, -0.25, -0.1 | target |
| senior-profile | Two-rail | A4 | 2 → 2 | 88.0 → 90.1 | 1 → 0 | 0 → 0 | 54 → 54 | +0.00, +0.00, +0.0 | target |
| senior-profile | Ledger | Letter | 2 → 2 | 99.6 → 90.3 | 1 → 0 | 0 → 0 | 52 → 54 | -0.03, -0.50, -0.1 | target |
| senior-profile | Ledger | A4 | 2 → 2 | 95.3 → 95.3 | 0 → 0 | 0 → 0 | 54 → 54 | +0.00, +0.00, +0.0 | target |

Totals: defects 9 → 0; empty role headings 0 → 0; prints at 2 pages with the last page 85–97% full 5 → 13 of 32; the rest have nothing more to print (stop `all_used`).
