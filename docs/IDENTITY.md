# Identity

Status: proposed. The owner decides. Name clashes have not been checked offline.

- Display name: **Shortlist**. Alternates: Fieldnote, Tally.
- Repository and package name stay `job-search-kit`.
- Mark: `web/mark.svg`, a list with a tick, drawn with one stroke colour (`currentColor`) on a 24px grid.
  `web/favicon.svg` is the same shape in the light accent.
- Palette and type tokens are CSS custom properties at the top of `web/app.css`, light and dark. Dark follows
  `prefers-color-scheme` unless `data-theme="light"` or `data-theme="dark"` is set on `<html>`; the header button
  sets it and remembers the choice.
- Type uses system stacks only: a humanist sans for the interface, a serif (Charter, Cambria, Georgia) for headings.
- Contrast: `python3 tools/contrast.py` measures every text and background pair in both themes and in each resume
  template's `tokens.json`; all must reach 4.5:1. `--control` plants a 3:1 pair that must fail.
- Resume templates: `templates/resume/two-rail` (default) and `ledger`, rendered by `core/render_resume.py`.
