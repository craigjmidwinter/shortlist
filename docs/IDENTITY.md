# Identity

- Display name: **Shortlist**. It is the name in the README, the page title, help and error text, and the fetch
  User-Agent (`Shortlist/<version>`, set in `core/appinfo.py`).
- The public repository is `shortlist`. The package name stays `job-search-kit`, and so do internal identifiers
  (module names, the `jobkit-*` meta names, header and storage keys, test names).
- Settings are documented as `SHORTLIST_*`. The older `JOBKIT_*` names are read when the new one is unset.
- A new install's data folder is `shortlist`; an existing `job-search-kit` folder is found and used, never moved.
- Mark: `web/mark.svg`, a list with a tick, drawn with one stroke colour (`currentColor`) on a 24px grid.
  `web/favicon.svg` is the same shape in the light accent.
- Palette and type tokens are CSS custom properties at the top of `web/app.css`, light and dark. Dark follows
  `prefers-color-scheme` unless `data-theme="light"` or `data-theme="dark"` is set on `<html>`; the header button
  sets it and remembers the choice.
- Type uses system stacks only: a humanist sans for the interface, a serif (Charter, Cambria, Georgia) for headings.
- Contrast: `python3 tools/contrast.py` measures every text and background pair in both themes and in each resume
  template's `tokens.json`; all must reach 4.5:1. `--control` plants a 3:1 pair that must fail.
- Resume templates: `templates/resume/two-rail` (default) and `ledger`, rendered by `core/render_resume.py`.

## Voice

**Voice: straight talk.** Short sentences. Say what it does, then what it won't. On the job seeker's side, never
breathless: no "supercharge", no "AI-powered", no exclamation marks. Honest about limits, in the same breath as the
feature. Dry humour is allowed, once per page at most, and never at the reader's expense. Numbers over adjectives.
Applies to the README, docs, help text and error messages. Error messages say what happened and what to do next.
