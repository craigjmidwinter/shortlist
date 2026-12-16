# UX pass: what changed and why

This pass rebuilt the web UI around one idea: open the app, see ranked jobs, act on one with a single press, and
always see what the app is doing. The server, the scoring and the sources are the same; the short list of server
additions is at the end. The UI is still plain JavaScript and CSS with no build step and no library.

Every picture below is made by `tools/screenshots.py` from demo data (Robin Example, invented companies, links on
example.com) against the app on 127.0.0.1 with a temporary data folder that the tool deletes.

    CHROME_BIN=/path/to/chrome python3 tools/screenshots.py --check

`--check` also fails when any page script throws or logs an error, so the tool doubles as a browser smoke test.

## Shell

![Home](img/ux/04-home.png)

- **Before:** a row of tabs and one long page per tab.
- **Now:** a sidebar with New (count), My picks (count), Sources, Profile (a mark when something needs checking) and
  Is it working?. Under it: search (press `/`), then a provider status line with a gear that opens the Provider page.
  Applications and Modules keep their old screens under a divider.
- **Why:** the counts answer "is there anything for me?" without opening a page, and the provider line answers
  "will tailoring work?" from anywhere.
- A skip link, a live region (`role="status"`) for announcements, and a visible focus ring on every control.

## First run

![First run](img/ux/01-first-run.png)

- One screen: resume, what you search for (keywords, location, remote, max age), sources, model. Then Find jobs goes
  straight to the ranked list ([the list after first run](img/ux/02-first-list.png)).
- The resume is read as soon as it is chosen and the screen says what was read ("2 roles read, 4 skills"). Nothing
  is saved until Find jobs.
- There is no review step in the way. Profile problems show as a notice on the list with a Review button.
- "Use Claude Code" and "Use Codex" appear as found or not found; choosing one saves its preset: Claude Code
  with its tools off, Codex in its read-only sandbox.

## New: the two-pane list

- Left: ranked rows with company, title, age, fit and tags. Right: the selected posting with why it fits (each
  stated requirement, matched to a profile item or marked as not in the profile), the fit check and the posting text.
- A band marks what is **new since your last visit**. The order inside a band is still the fit order.
- Sort: best fit (the server's order, untouched), newest, company.
- **Filters** ([picture](img/ux/05-filters.png)): remote, hybrid, on-site, near me, posted within N days, and under
  More filters a location text, a salary floor, role family, source, companies to keep or hide, and keywords. Every
  chip shows a live count of what it would leave. A posting with no salary stated is kept and marked "no salary
  stated" when a floor is set, unless you tick the box that hides those. Filters narrow the list; they never change
  the order. "Save as my default" keeps the filter in this browser.
- **Pick and tailor in one press** ([picture](img/ux/06-pick-and-skip.png)). The row changes in place: "Picking…",
  "Tailoring…", then "Picked · tailored · Open", or the error with Retry. The list is not rebuilt and does not
  jump: rows are matched by id and the scroll position is anchored.
- **Skip with Undo** for 10 seconds, on one row or on the ticked rows (Skip selected).
- **+ Add** ([picture](img/ux/07-add.png)) takes pasted text or a posting link.
- **Loading** ([picture](img/ux/03-loading.png)): the last list is drawn at once from the browser's saved copy while
  the fresh one loads; with nothing saved, skeleton rows show with `aria-busy`. "Updated N min ago" appears only when
  the server says when it ranked. "Refreshing… x of y" appears when the server reports progress. The pane is
  never blank.
- [Dark theme](img/ux/14-home-dark.png).

## One helper for every action button

Every button that talks to the server goes through one helper (`JK.action`, over `runAction` in `web/lib.js`):
busy label and disabled while it runs, a 15 second limit (longer only where a model call is expected), the error
shown beside the button with `role="alert"` and a Retry, and a late answer after a timeout is ignored. The state
machine is tested in `tests/js/lib.test.js`.

## My picks and a pick's page

![A pick](img/ux/09-pick.png)

The tailored text in this picture came from the stand-in CLI in `tests/fake_cli`, not from a model. The picture
says so itself: the dashed notice at its top is added by `tools/screenshots.py` and is not part of the app.

- [My picks](img/ux/08-my-picks.png) lists picks as cards with their draft state.
- A pick's page shows resume and cover note side by side. Each line shows the profile items it cites. Lines the
  fact guard dropped are listed with the reason and are never in the draft.
- Export resume PDF, Export cover PDF, Save draft, Re-tailor (asks first when there are edits), Skip this pick.
- With no draft: Tailor now, or export an untailored resume.

## Sources

![Sources](img/ux/11-sources.png)

- What you search for comes first, then keyword sources, then company boards (optional), each with a switch, its
  stored count and its last fetch, then a list import for board links.
- Fetch now shows a result line per source.

## Profile

![Profile](img/ux/12-profile.png)

- Every section is editable in place. Roles are cards with dates and bullets. Reorder by dragging or with the arrow
  buttons (the keyboard path); send a bullet to another role from its menu.
- Each role and bullet says how many drafts cite it; deleting a cited item asks first.
- Lines the resume reader could not place are listed to place (as a bullet or a skill) or dismiss. The role
  picker starts on "Choose a role…" and "Add as a bullet" stays off until a role is chosen.
- **Re-read a resume** ([picture](img/ux/13-profile-merge.png)) is a reviewed merge: a list of changes, additions
  ticked and replacements not, nothing changed until Apply. Saving goes through the existing `PUT /api/profile`.
- Leaving the page with unsaved edits asks first.
- A place is kept (hidden for now) for "changed by your assistant" with an undo, for a later pass.

## Provider

![Provider](img/ux/10-provider.png)

The "Reply: OK" in this picture came from the stand-in CLI in `tests/fake_cli`, not from a model. The dashed
notice at the top of the picture says so and is added by `tools/screenshots.py`; it is not part of the app.

- The page looks for `claude` and `codex` on the PATH and runs `--help` only. It never opens any CLI's login or
  settings files (a test reads the module's source for that).
- One click sets `claude -p --tools "" --strict-mcp-config` (tools off) or `codex exec --sandbox read-only` (a
  read-only sandbox, which stops writes but does not turn tools off), checked by the same command checks as a
  hand-typed command.
- The detail pane makes a posting's address a link only when it is `http:` or `https:`; anything else is shown as
  plain text.
- Test connection sends "Reply with the single word OK" and shows the reply or the error.
- Typing a command yourself and API keys are under Advanced, unchanged.

## Is it working?

![Is it working?](img/ux/15-working.png)

A check per part (app, profile, provider, ranking), postings stored per source, and picks per week.

## Keyboard map

| Key | Where | What it does |
| --- | --- | --- |
| `/` | anywhere | focus search |
| `j` / `k`, down / up arrows | New | next / previous posting |
| `p` | New | pick and tailor the selected posting |
| `x` | New | skip the selected posting |
| `u` | New | undo the last skip (10 seconds) |
| `o` | New | open the posting's link in a new tab |
| Tab, Shift+Tab | anywhere | every control, in reading order, with a visible focus ring |
| arrow buttons | Profile | reorder a role or a bullet without dragging |

Keys are ignored while you type in a field.

## Accessibility

- Colours come only from the token block in `web/app.css` (a test enforces it); `tools/contrast.py` checks every
  pair in light and dark at 4.5:1 or better.
- Progress uses `role="status"`, errors `role="alert"`, loading regions `aria-busy`.
- Nothing needs a pointer: drag has a button path, and the filter chips are buttons with `aria-pressed`.

## Server changes (all of them)

1. `GET /api/picks` rows carry five more read-only facts that the filters read: `source`, `posted_at`, `added_at`,
   `work_mode` and `role_family`. The order and the scores are unchanged (tested).
2. `POST /api/provider/detect`: which of `claude` and `codex` are on the PATH, found by `--help` only.
3. `POST /api/provider/test`: one tiny prompt through the provider that is set; the reply or the error.
4. `server/harness.py` holds 2 and 3. It opens no files.
5. `server/app.py` was stored with the wrong line endings; one commit fixes that with no content change.

The token, the network binding and the provider command checks are untouched. `core/` and `sources/` are untouched.

Gate changes: `tools/fleet_scan.py` has one allow entry, for `tools/screenshots.py`, because that tool starts a
local headless browser with a fresh temporary browser data folder. `tests/gates_test.py` proves the folder is
removed even when the run fails, and that the tool uses a pipe and no port.

## The resume itself (section Z)

The default layout is `classic`: one column in reading order, built from one list of blocks that also gives the
lines an extractor should read (`render_resume.source_lines`). Text is pure black (`#000`), the font is the system
sans stack the browser embeds (no font is bundled or fetched), 10.2pt on 1.44, US Letter with 0.5in and 0.62in
margins when the profile's location is in Canada or the United States (A4 when it names another country).
Nothing can clip: no fixed heights and no hidden overflow, a section heading stays with what follows it, and an
entry's heading, title and first bullet stay together. Ligatures are switched off on every text element, after
each `font` shorthand, so "Staff" is five letters in the PDF.

- **Fit is measured.** `tailor.trim(draft, max_pages, pages=tailor.measured(profile))` prints the draft and counts
  the PDF's pages (`render_resume.page_count`, standard library), then makes the fewest cuts of the fixed order
  that reach the allowed pages. Every cut is named. With no browser it falls back to the line estimate.
- **Depth: the page is filled from your own items.** Before the cut, `tailor.fill()` adds back what the model's
  short reply left out: the skills and education it did not pick, then role bullets no draft line cites, newest
  role first and the bullets the posting asks for or with a number first. Each is added word for word and cited by
  its own id; the most that still print within the allowed pages are kept (measured, as above). The draft names
  them in `added`, and the pick page says how many bullets were added. A senior profile now prints two full pages
  (`tests/resume_depth_test.py`; `docs/img/ux/19-resume-depth-before-*.png` and `-after-*.png`).
- **No empty entries.** A role or project with no bullets is never rendered, in any layout; the pick page lists it
  under "Not on this resume" with Add bullets, which opens Profile at that entry. A tailored draft that leaves a
  role empty gets one of that role's own bullets, as written and cited, or the role is dropped.
- **No silent drops.** The draft reply carries `report`: `left_out`, `stripped` (deny list), `omitted` (profile
  items not on this page, each with its reason) and `reworded` (bullets that are not word for word a profile bullet).
- **Headline.** `profile.headline()`: one of the person's `headlines`, else the newest title when it reads as a
  job title and is no role's employer, else nothing. Tailoring picks a headline by id only.
- **Reading order.** `core/ats_check.py` reads the PDF back with `pdftotext -layout`, else `pypdf`, else raises.
  The export shows each problem; `tools/ats_gate.py` runs in `npm run gates` and fails without an extractor.
- **Import.** Company-first layouts, a tagline under the name, a pipe-separated contact line, projects, education
  with place and status, unknown sections listed as not placed, bold Word bullets as flagship. Opt-in: the person's
  own provider reads the text (`core/import_model.py`); each field must quote its span and a code check keeps only
  what the files say.

| Picture | What it shows |
|---|---|
| `16-resume-classic-p1.png`, `-p2.png` (and `-200` at twice the size) | Pages 1 and 2 of the long demo profile in `classic`. Drawn by the browser from the same HTML in print media at the PDF's page width, with the page break placed where the exported PDF has it; the tool checks every text element computes to `rgb(0, 0, 0)` first. |
| `17-cover-classic.png` (and `-200`) | The matching one-column cover note, one page. |
| `18-import-review.png` | A re-read by the provider (the stand-in CLI): each field with the text of the file it was quoted from, and Read again with my model. Where the model and the built-in reader read the files differently, a list above Retry names each place; refused fields are listed by place and reason, never by value. |

## Known gaps

These are things the plan shows that the engine does not offer yet. The UI says so in place and does not fake data.

- **Keyword sources and a server-side search block are not there yet.** The first-run keywords, location and max age
  are kept in this browser and used as the list's default filter. The Sources page says so. When the engine answers
  with a keyword block, the page reads and saves it there instead (the reader accepts both reply shapes).
- **No salary field on postings.** The salary filter is built and tested against the planned shape; today every
  posting counts as "no salary stated".
- **Unplaced resume lines and over-cap answers are kept in the data folder** (`review-lists.json`, 0600), outside
  the profile, so a reload or a second browser lists the same lines. A list an older page kept in this browser is
  moved there once.
- **Tailoring is one request**, so the row says "Tailoring…" and cannot say "1 of 2". A CLI's error output is
  not shown, only the app's own error sentence.
- **Fetch now answers once for all sources**, so per-source progress is a result line per source at the end, not a
  live bar.
- **"Updated N min ago" and "Refreshing x of y"** show only when the server sends `ranked_at` and progress.
- **Undoing the skip of a posting that was a pick** returns it to New, not to My picks.
- **The saved list copy, the default filter and the last-visit time live in the browser** (localStorage on
  127.0.0.1). Clearing site data resets them; nothing is lost on the server.
- **Role family** shows the engine's own labels, except that "ambiguous" is shown as "unclear".
- **Applications, Modules and Mail** keep their earlier screens inside the new shell.
- `tools/screenshots.py` needs a POSIX system and a Chrome set in `CHROME_BIN`. Where the system refuses Chrome's
  sandbox, the kit's existing `SHORTLIST_BROWSER_NO_SANDBOX=1` switch applies, as for PDF export.
