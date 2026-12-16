# Resume and cover-note fonts

Every resume design and cover note is set in one of the fonts below. They are embedded in the printed document
(`core/fonts.py`, as `data:` URIs), so the page count and the fill of the last page are the same on every machine:
no installed font decides layout, and nothing is fetched. Ligatures are off in every template, as in the preview.

| Family  | Used for                                         | Metrics of     | Licence           |
|---------|--------------------------------------------------|----------------|-------------------|
| Arimo   | Classic (resume and cover); the "sans" choice     | Arial          | `arimo/OFL.txt`   |
| Gelasio | Two-rail, Ledger body; the "serif" choice         | Georgia        | `gelasio/OFL.txt` |
| Inter   | Ledger headings; the "system" choice              | (its own)      | `inter/OFL.txt`   |
| Cousine | the "mono" choice                                 | Courier New    | `cousine/OFL.txt` |

All four are under the SIL Open Font License 1.1; none declares a Reserved Font Name. Each folder's `OFL.txt` is
the licence as published with the font, unchanged.

Files: the static WOFF2 files of the Google Fonts `latin` and `latin-ext` subsets, weights 400 and 700 and the 400
italic, unmodified, from the `@fontsource` npm packages (arimo 5.3.1, gelasio 5.3.1, cousine 5.3.1, inter 5.3.2).
A document carries regular and bold, the italic only when its style uses italics, and the `latin-ext` faces only
when its text holds such a letter. A weight of 600 is drawn with the bold.
