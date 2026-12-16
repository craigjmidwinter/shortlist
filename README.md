# Shortlist

Shortlist is a local-first app that helps one person run a job search on their own computer.

> Status: v0.1, the first public release. The path that works end to end: build your profile from your resume or
> LinkedIn export, add postings, read the ranked list with reasons shown, pick one, get a tailored resume and cover
> note in which every line cites your profile, and export both as PDFs. You review everything and apply by hand
> with the PDFs. Nothing is sent anywhere on your behalf.

## Outbound calls (read before you start)

The app makes exactly these kinds of network calls, and only when you ask:

1. **Model provider**: only if you set one (see "What is sent to the provider"). Either an API key in the environment plus a base URL and model name, or a command you set in `provider.json` that runs on your machine. With neither set, nothing is sent.
2. **Posting fetch**: a posting URL you paste is fetched once, with the user agent `Shortlist/<version>`.
3. **Enabled sources**: a job source you turn on (all are off by default) is queried within its documented rate limit. Today: `greenhouse`, `lever` and `ashby`, each per company board name you list in the app's boards settings (stored in `sources.json`). No company list ships with the app.

4. **Resume templates** — Only **Preview URL** requests a public HTTPS JSON file at the address you paste (for example, a raw GitHub file). The site must allow cross-origin reads. The browser sends no app token, cookies, referrer, picture or resume. Redirects are refused. The limit is 16 KiB and eight seconds. You can also preview a local file offline.

5. **Optional modules**: the enabled scraper sends your search terms and location to its public job site when you press Fetch now (see "Optional modules"). With every module off, nothing extra runs and nothing extra is sent. **Mail triage makes no network call at all**: it only reads files in a folder on this computer.

Nothing else. No telemetry, no login, no cookies, no browser automation.

## Your data stays on this computer

Everything Shortlist keeps is in one data folder on this computer (see "Quickstart" for where). The app creates it
with mode 0700, so on Linux and macOS only your user can open anything inside it, and it writes exported PDFs,
interview-prep sessions, the bullet bank and import lists with mode 0600. Nothing in it is sent anywhere except
the outbound calls listed above, and only when you ask. There is no account and no cloud copy; to back it up or
move it, copy the folder.

## What is sent to the provider

A provider is off until you set one. When you ask the app to tailor or score something, it sends exactly three things in one request: the posting text, the profile items it needs (ids and wording of your roles, bullets and skills), and the instruction prompt. Nothing else: no data folder listing, no history, no identifiers beyond what is in those items.

One exception, only when you tick "Read it with my model" while reading a resume (it is off by default): This sends the whole text of your resume and export to the provider you set up. That is the text of the files you upload (from a LinkedIn export zip, only Profile, Positions, Education and Skills), and nothing else from this computer. An upload over 60,000 characters goes as up to four parts, sent at the same time.

- API: set `ANTHROPIC_API_KEY` (or `OPENAI_API_KEY` for an OpenAI-compatible service) plus `SHORTLIST_PROVIDER_BASE_URL` and `SHORTLIST_PROVIDER_MODEL`, or put `base_url` and `model` in `provider.json`. Uses the standard library only. The call never follows a redirect (a redirect is an error), so the key is not sent to another address.
- Command: in `<data>/provider.json` set `{"kind": "command", "argv": ["your-cli", "--print"]}`. The prompt goes to its stdin and its stdout is the answer. It runs as a list, never through a shell, with a 120 s timeout (`timeout`; on timeout or output cap the whole process tree is killed, via a Windows Job Object or a POSIX process group) and a 200 kB output cap (`max_bytes`; a cut answer is flagged). The program must be on an allow-list: the built-in known LLM CLIs `claude`, `llm`, `ollama`, `gemini`, `codex`, `aichat` and `sgpt` (matched on the file name, any case, without `.exe`/`.cmd` and the like; trailing dots and spaces are ignored, and quotes, control characters and 8.3 short names are refused). Anything else is refused with a sentence naming the program. Extra rules per program: `ollama` accepts only the subcommand `run`; `codex` accepts only `exec`, needs `--sandbox` to be absent or exactly `read-only`, and refuses `--full-auto`, `--dangerously*` and `--yolo`; `claude` keeps the tools/permission rules below; `llm` refuses `install`, `uninstall`, `plugins`, `keys`, `logs`, `templates` and `tools`; `gemini`, `aichat` and `sgpt` refuse any argument containing `shell`, `exec`, `tool`, `mcp`, `extension`, `yolo` or `sandbox=`, except the restrictive forms listed below. To use another program, such as your own wrapper script, set `SHORTLIST_EXTRA_PROGRAMS` in the shell that starts the app: comma-separated file names and/or absolute paths (name the interpreter, or the script path if it is directly executable). This is the only way to extend the list; the Provider panel and `PUT /api/provider` cannot. A program added this way still gets every generic flag refusal, shells and launchers (`bash`, `cmd`, `env`, `npx` and so on) stay refused, and interpreters such as `python` and `node` stay refused when given inline code (`-c`, `-e`, `-m`, `-`). The app refuses to load a command carrying a tool, edit, approve or sandbox flag. The check is conservative and advisory: it refuses any argument containing "danger", flags such as `--mcp-config`, `--add-dir`, `--settings`, `--allow-all`, `--yes-always` or any flag containing "bypass" or "skip-permissions", config settings such as `-c approval_policy=...` or `sandbox_mode=...`, and a command written as one string. It cannot know what an arbitrary program does, so see "Security notes". A few restrictive forms are allowed because they only narrow what a CLI may do: `--tools` followed by an empty argument (or `--tools=`), `--disallowedTools` / `--disallowed-tools` with any value, `--strict-mcp-config`, and `--permission-mode` with `default` or `plan`. For example, a tool-less argv for a CLI that has a print mode is `["your-cli", "--print", "--tools", "", "--strict-mcp-config"]` (the empty string is its own list item). The command runs with your environment minus any variable whose name contains `KEY`, `SECRET`, `TOKEN`, `PASS`, `PASSWORD` or `CREDENTIAL` (any case), or has `PAT` as a whole underscore-separated word (such as `GITHUB_PAT`). System names such as `PATH`, `PATHEXT`, `HOME`, `USERPROFILE`, `APPDATA`, `LOCALAPPDATA`, `TEMP`, `TMP`, `TMPDIR`, `SYSTEMROOT`, `WINDIR`, `COMSPEC`, `SHELL`, `TERM`, `USER`, `USERNAME`, `LOGNAME`, `LANG`, `LANGUAGE`, `TZ` and `LC_*` are never removed, so a CLI that needs its own key must log in through its own config rather than the environment. Posting text is untrusted input to that CLI and may try to instruct it; keep its tools disabled and do not rely on this check alone. An API `base_url` must be `https://` (`http://` only for `127.0.0.1` or `localhost`); an invalid `timeout` or `max_bytes` in `provider.json` is reported as a provider problem.

## Quickstart

Docker:

    docker compose up --build

The container needs `SHORTLIST_TOKEN` in your environment (any long random string) and will not start without it.

Or with Python 3.10+ and npm:

    npm start

Then open http://127.0.0.1:8787 . Your data lives in one folder: `SHORTLIST_DATA` if you set it, otherwise a folder of your own outside the checkout (`~/.local/share/shortlist`, or `$XDG_DATA_HOME/shortlist`; `~/Library/Application Support/shortlist` on macOS; `%LOCALAPPDATA%\shortlist` on Windows), created private to you on first start. A `./data` folder from an older setup is still used when it exists (it stays git-ignored), and so is a per-user folder named `job-search-kit` from before the app was called Shortlist: it is used where it is and never moved, and the startup output and "Is it working?" say so. The app prints the folder it uses when it starts.

Settings are environment variables named `SHORTLIST_*` (`SHORTLIST_PORT`, `SHORTLIST_DATA`, `SHORTLIST_TOKEN` and the others below). The older `JOBKIT_*` names still work when the `SHORTLIST_*` one is unset.

The path from there, in the app:

1. **First run, one screen.** Choose your resume (PDF, DOCX or text) and/or your LinkedIn export, type what you search for (keywords, location, remote, max age of a posting), and choose a model: "Use Claude Code" or "Use Codex" if the app found that CLI on your PATH, or skip it. Press Find jobs. Your profile is saved then, not before, and you land on the ranked list. Anything the reader could not place shows as a notice on the list and is fixed on the Profile page; you can also skip the resume and fill the profile by hand. Reading the resume with your model is opt-in: tick "Read it with my model instead" (it needs a model chosen on the same screen). This sends the whole text of your resume and export to the provider you set up. Every field the model returns must quote the text it came from; a code check keeps only fields whose quote is in your files, lists the rest as left out, and you see the result before anything is saved. The review quotes beside each field the text of your files it came from, and flags every place where the model and the built-in reader read the files differently; a refused value is never shown. The reply itself is never stored. Unticked, or if the provider fails, the check refuses more than half of what it sent, or the files hold too much text to send, the built-in reader on your computer is used and the screen says so, with a Retry that asks the model again when that can help.
   A markdown knowledge base reads the same way: choose its `.md` files (resume variants, a bullet bank) and its `claims.json` together. Each role keeps its company, title and dates as fields, fragments of one employer in several files become one role, and skills, summaries, education and projects are kept as written. Sections are read by their shape as well as their name: a contact section gives contact details, list lines under a product or other named section become a project, and a bold line inside a role ("**Migration:** ...") never starts a new role. Notes sections (Gaps, Evidence, Internal notes, anything marked never-claim), bullet-bank framings and HTML comments are never imported; the review lists their headings and line counts only. Markdown emphasis is taken off every line, even a bold mark left open. Claims and deny patterns from `claims.json` go to the fact ledger in your data folder (added, never replacing what is there); a line that matches a deny pattern is never tailored in or printed. Deny patterns run in a matcher that takes time in proportion to the line, never more, whatever the pattern (it cannot backtrack): alternations, `?`, `*`, `+`, `{m,n}` and groups are all accepted. Lines over 20,000 characters, and a check that runs past a quarter of a second, count as matches, so the line is held back. A pattern the matcher cannot run (a back-reference, a look-ahead or look-behind, or one longer than 300 characters) is kept and matched as plain text, and the import review lists it with the reason. When more lines than the review can show are left to place, its last line says exactly how many more were not shown. Re-reading a knowledge base under Profile shows every change as a ticked or unticked item before anything is saved. A bullet bank is held until you confirm (or apply and save) the import, then added to `bullet-bank.json` with each line kept once; if that file cannot be read, the bank is shown as empty with a note, and the unreadable file is kept aside as `bullet-bank.corrupt.json`. Lines left to place and imported answers over the length cap are kept in `review-lists.json` in your data folder.
2. **New.** The home screen is the ranked list on the left and the selected posting on the right, with why it fits. Filters (remote, hybrid, on-site, near me, posted within N days, salary floor, role family, source, companies, keywords) narrow the list and never change the order. Jobs below your profile’s seniority or pay floor are hidden until you select “Include jobs below my seniority or pay floor”. `+ Add` takes a pasted posting or a Greenhouse, Lever or Ashby posting link (fetched once). For a LinkedIn link, paste the text instead.
3. **Pick and tailor.** One press on a row (or `p`) picks it and, when a provider is set, tailors it. The tailored resume is filled to the page limit from your own profile: bullets, skills and education the model left out are added back word for word while they fit. The row shows each state in place: working, done with a link to the draft, or the error with Retry. Skip (`x`) can be undone for 10 seconds.
4. **My picks.** A pick's page shows the resume and the cover note side by side. Every line cites the profile items it came from; a line that cannot be traced is listed as dropped and never used. Edit, then Export resume PDF or Export cover PDF. The file is named from your profile, for example `Your Name Resume.pdf`, kept in a folder of its own for that posting (`out/<posting>/` in your data folder, so exporting for another posting never replaces it), and checked for readable text. You apply by hand. The resume is one column by default (the Classic layout: name, one contact line, Summary, Experience, Skills, Education, in reading order, pure black text, US Letter for a location in Canada or the United States and A4 elsewhere). It is never cut off: a long resume runs to a second page, the fit is measured on the printed PDF, and a third page is used only if you tick it. Two-column layouts are still under Layout, with a warning that applicant-tracking systems can misread them. Before export the page lists everything that is not on the resume: entries with no bullets (with Add bullets), lines stripped by your "Not true of me" list, profile items the draft omits, and bullets it reworded. After export the PDF's text is read back with `pdftotext -layout` (or the Python package `pypdf` if that is what you have) and compared with the order it was laid out in; if neither is installed the page says the file is not checked, and `npm run gates` fails rather than skips. Under the draft, **Questions to make you a better fit** asks about what the posting states that your profile shows little or nothing for. Answer in your own words, choose the job it belongs to (or none), or Skip. Each answer is saved in your profile (`answers`, marked as written by you) exactly as typed, placed on this resume under that job word for word, and offered to every later tailoring. Nothing is sent anywhere for this, and the app never writes an answer for you. Your answers are listed there and under Profile, where you can edit or delete them; a resume line that used a deleted answer is removed.
5. **Sources.** Turn on company boards and list board names, then Fetch now. All are off until you turn them on.
6. **Profile.** Edit every section, reorder roles and bullets, send a bullet to another role, place or dismiss lines the reader could not place, and re-read a newer resume as a list of changes you tick. Optional fields: headlines (the line under your name; tailoring picks one of yours and never writes its own, and an employer's name is never used), core competencies, projects, earlier titles in a job, a web address for an entry with no dates, a status on an education entry, and a "Not true of me" list. A role with no bullets is flagged, since it will not appear on a resume.
7. **Provider** (the line at the bottom of the sidebar, or the environment: see "What is sent to the provider"). The page looks for `claude` and `codex` on your PATH by running `--help` only; it never opens a CLI's login or settings files. One click sets a command: for Claude Code with its tools off (`claude -p --tools "" --strict-mcp-config`), for Codex in its read-only sandbox (`codex exec --sandbox read-only`; the sandbox stops writes, it does not turn Codex's tools off), and Test connection sends one tiny prompt and shows the reply or the error. Typing a command yourself and API keys are under Advanced. Without a provider, everything above still works and you can export an untailored resume.
8. **Is it working?** One page with a check of each part, postings stored per source, and picks per week.

Keys on the list: `j`/`k` or the arrow keys move, `p` pick and tailor, `x` skip, `u` undo, `o` open the posting, `/` search. What changed in this design pass, and what is not there yet, is in `docs/UX-PASS.md`.

## Markdown pipeline import

In Sources, open **Markdown pipeline import** and choose a local markdown pipeline table (`pipeline.md`). You can include interviews (`_interviews.json`), fit answers (`fit-answers.json`) and standing answers (`standing-answers.md`). Preview the changes before confirming. Imported applications appear in Applications. For answers over 300 characters, choose **Edit** to shorten the full answer in Profile, then save it there. The importer skips the Standing grant section.

## Tracking

Once you apply by hand with the exported PDFs, press Mark as applied (on the export screen, or in the Applications view from the shortlist). The app keeps a local record in `track.json` in your data folder: status, the date, the resume and cover files (the posting's own exported copy), your notes, an optional follow-up date, and a history of each change. Nothing is sent anywhere, and the app never applies for you. A picked or applied posting with no change for 21 days shows as archived; set `archive_after_days` in `settings.json` in the data folder to change that. Any change brings it back.

## Interviews

In the Applications view, each card has an Interviews section where you type in rounds by hand: kind, date, who it is with, prep notes, the questions you were asked, an outcome and a debrief. A past round with no debrief is flagged as overdue, and an upcoming one shows the days left; both are worked out each time and never stored. Adding a round to an applied posting offers a Set interviewing button, and never changes the status by itself. Rounds are kept only in `interviews.json` in your data folder. Nothing is sent anywhere, and there is no calendar sync and no mail reading.

## Fit check

Press Fit check on a card to see one row per stated requirement, marked evidenced, partial, plausible or absent, with the profile entries behind it. The rows come from the matcher on your machine, so this works with no provider and nothing is sent anywhere. The coverage figure is worked out from the rows each time and never stored. Only plausible rows (adjacent experience, nothing direct) turn into questions: at most 5 questions per posting in total, and each is asked at most twice (the second time as a follow-up if you answered Not sure). A hard requirement marked absent shows a plain note that the posting may not fit. A yes answer (with one sentence of your own) is only offered as a new profile entry; it is added when you press Confirm, never before. Answers and the ask count are kept in `fit.json` in your data folder.

## Optional modules

Some features are optional modules. All of them are **off by default**, and a module that is off does not run: it reads no mailbox, makes no network call and writes nothing. The registry is in `core/modules.py`, and the choices are stored in `<data>/modules.json`.

What each module does:

- **Mail triage** (`mail-triage`): reads a mail folder on this computer and proposes status changes for you to confirm. See "Mail triage" below.
- **Interview prep** (`interview-prep`): prep sessions for one interview, a study page per question, and practice with feedback. See "Interview prep" below.
- **Scraper: Indeed** (`scraper-indeed`): searches public job pages slowly without logging in. Its terms forbid automated access. Turning it on is your risk and your responsibility.

**To enable one:** on the shortlist, open **Modules**, press **Enable** on the module, read the confirm screen, tick **I understand** and press **Continue**. Enabling needs both the saved setting and that recorded confirmation (the time, and a hash of the exact text you saw). Editing `modules.json` by hand does not turn a module on.

**To disable one:** open **Modules** and press **Disable**. That is one step, it clears the recorded confirmation, and every code path of the module stops. Turning it on again needs the confirm screen again.

**Outbound calls and limits:** Mail triage stays local. Interview prep calls only the provider you set, like tailoring does. The enabled scraper uses Sources → Fetch now to read robots.txt, public results and postings on www.indeed.com. It allows 10 requests per run and 30 per UTC day including robots.txt, spaced by at least five seconds plus jitter or a longer crawl delay. Blocks stop that source for the UTC day.

### Interview prep

Prep sessions for one interview, a study page per question, and practice (rounds R1 to R3 of the interview coach). Open **Modules**, enable **Interview prep**, then **Open Interview prep**. Choose a posting you track, optionally an interview round you recorded for it, paste the recruiter email or format notes if you have them, and press **Make prep session**.

- **What is sent:** the posting, the rounds recorded for it and the text you paste go to the provider you set (`provider.json` or the environment), the same adapter tailoring uses. No other service is called and no key is added. No audio leaves the computer (see **Practice**).
- **What comes back:** likely questions, each with an answer to study, why it is likely, the concepts it needs and a diagram outline (data only; nothing from the reply is shown as markup). Answers are about the topic, not about you: a sentence written as your own experience, or one matching your "Not true of me" list, is dropped and the question is marked **You need a real example here**.
- **Study page:** open a session, then **Study this question**. Each question gets its own page (← and → move between them) with:
  - **Notes:** your own, kept in the session file. They are sent to your provider only when you finish a practice run on that question, for feedback against them.
  - **Concepts:** **Explain it simpler** or **Go deeper** asks your provider once about a concept the session already lists (no free text is sent), and the answer is kept in the session. A sentence in the first person or on your deny list is dropped.
  - **Diagram:** drawn in the page as inline SVG from the outline (boxes, arrows and text only; nothing is fetched). The outline stays below it as text.
  - **Your stories:** **Find a story in my knowledge base** sends the question and your profile's stories, bullets and answers (with their ids) to your provider. A story is kept only if it cites those ids, brings in no number, name, credential, skill or employer the cited items do not hold (the tailoring fact check), and matches nothing on your "Not true of me" list or the `claims.json` deny patterns. Saved stories are checked again every time the page opens. If none passes, the page says **You need a real example here**.
- A generated question that matches the deny list is dropped. Opening a saved session runs the deny list again (your "Not true of me" list and the `claims.json` patterns, as they are now): a question that now matches is hidden, and a matching sentence, concept or diagram label is left out, with a note saying so. The file is not changed, so taking the phrase off the list brings it back.
- **Practice:** **Practise it** (or **Practise this question** on the study page), then **Start practice**. Answer the question; your provider may ask up to two follow-ups that probe what you said, then **Finish and get feedback** gives feedback against the answer to study and your notes, a short debrief, and a weak or fine rating for each concept the question lists. A feedback sentence on your deny list, or with a number that is in none of your answers, your notes or the answer to study, is dropped. **Concepts to work on** on the Interview prep page counts the weak ratings across all your sessions. The practice page shows the interview round the session is for (or the next one recorded) and the application's status.
  - **Typed by default.** Voice is opt-in for each prep session and resets when the page reloads. The server only ever receives text.
  - **Reading questions aloud** uses only a voice the browser marks as on this computer (`localService`); online voices are never used, and with none the questions are shown, not read.
  - **Answering by voice** is offered only when the browser says it can recognise speech on this computer (on-device recognition, checked by feature detection) and the recognizer is switched to on-device only. Some browsers otherwise send microphone audio to an online service, so anywhere else the answer box is typed only and the page says why. No language pack is installed by the kit.
- **Where it is kept:** one file per session in `<data>/coach/` (folder 0700, files 0600), practice runs included (the last 40 per session). **Delete** removes the file and its weak-concept ratings with it. With the module off, no session is read, written or made.

### Mail triage

Local folder only. You choose a folder on this computer that holds saved mail: a folder of `.eml` files, a Maildir (its `cur` and `new` folders) or an mbox file. The recommended way to fill it is a separate read-only mail exporter that you run yourself; this app has no mail client, holds no mail credentials, and sends nothing. Files are opened read-only and nothing in the folder is ever written, renamed, moved, deleted or marked.

- **Turn on:** Modules, Enable, confirm. Then open **Mail triage** from the Mail triage card, type the folder path, press **Save folder**, then **Scan**. With the module off, no folder is read and no file is opened.
- **How it decides:** plain keyword patterns, no model. For each message in the folder it looks for one of your tracked postings (the company name or the posting title in the sender name, the sender domain or the subject), then checks the subject and the first part of the body against four pattern classes: application received, interview invite, rejection, offer. The patterns are listed in `core/mailtriage.py`.
- **Proposals only:** each proposal shows the posting, the proposed status, the reason (which pattern class), an escaped snippet of at most 300 characters, and a flag. Nothing changes until you press **Accept**, which uses the same status route as the Applications view. **Dismiss** hides a message; only a one-way hash of its reference is saved.
- **Instruction-shaped text** (for example "ignore previous instructions", "you must", "system prompt", an `assistant:` line, or hidden characters) is flagged and never classified, and a flagged message has no Accept button. Message text is untrusted and is never followed.
- **What is kept:** proposals live in memory for the current scan and are not saved or logged. Subjects, senders and bodies are never logged, printed, written to a file or put in an error message. The chosen folder path and the dismissed hashes are saved in `mailtriage.json` in your data folder.
- **Limits:** at most 2000 messages, 256 kB read per message and 50 MB per scan; symbolic links are not followed. No network call is made, and no message is sent to any model.

## Security notes

- The app is local-only and has no login. It listens on `127.0.0.1` by default; do not expose it to a network.
- Every request is checked: the `Host` header must be `127.0.0.1`, `localhost` or `[::1]` with the server's port, an `Origin` header (if sent) must be the same origin, and `POST` and `PUT` must be `application/json` (the file upload also accepts `multipart/form-data`). Anything else gets 403 or 415, and `OPTIONS` is always refused. This blocks DNS rebinding and cross-site requests from web pages you visit.
- The Docker image binds `0.0.0.0` inside the container; use `docker compose up` (it publishes on `127.0.0.1` only). To reach the app under another name or published port, set `SHORTLIST_ALLOWED_HOSTS` to a comma-separated list of extra Host values, for example `SHORTLIST_ALLOWED_HOSTS=myhost.example.com,localhost:9000`. An entry without a port uses the server port.
- A provider command runs as a program on your machine with your environment, minus variables that look like keys, tokens, secrets or passwords. It can only be set from this page, on this machine (or by editing `provider.json`). Only set a command you trust. Programs outside the built-in list can only be allowed with `SHORTLIST_EXTRA_PROGRAMS` in the shell that starts the app, never over HTTP. Never add an interpreter (perl, ruby, python, node) as a provider program: flags such as `perl -x` run code found in the prompt, and the prompt carries posting text written by strangers.
- Responses carry `X-Content-Type-Options`, `X-Frame-Options: DENY`, a same-origin-only `Content-Security-Policy` and `Referrer-Policy: no-referrer`. Idle connections are closed after 30 s.

### Local API token and network binding

- Each start of the server makes a random token (or uses `SHORTLIST_TOKEN` when you set it). The page it serves carries the token in a `<meta>` tag, and the page's script sends it as the `X-Jobkit-Token` header on every request. Every `/api/` request except `GET /api/health` needs that header, compared in constant time; otherwise the answer is 401. The token is never taken from the query string and never logged or printed. PDF downloads are fetched by the page with the header and saved from a blob, so the download link needs no token in its address.
- The page, script, style and icons are served without the header. The token is the only private thing in them, and it sits in the index page. A web page on another site cannot read that page, because the browser's same-origin policy blocks it, and the `Host` and `Origin` checks refuse such requests anyway.
- If `SHORTLIST_HOST` is not `127.0.0.1`, `::1` or `localhost`, the server refuses to start unless `SHORTLIST_TOKEN` is set. Set it yourself to a long random string; the app never prints it. The Docker image defaults to `127.0.0.1`, so a bare `docker run` stays closed; `docker-compose.yml` sets `SHORTLIST_HOST=0.0.0.0` inside the container, requires `SHORTLIST_TOKEN` from your environment and publishes on `127.0.0.1` of the host only.
- The headless browser that makes PDFs runs with its sandbox on. `--no-sandbox` is added only when the process runs as root on a POSIX system (typical in a container) or when you set `SHORTLIST_BROWSER_NO_SANDBOX=1`. If export fails with "The browser could not start its sandbox" (an unprivileged container, or a system that blocks user namespaces), the error names this switch: start the app with `SHORTLIST_BROWSER_NO_SANDBOX=1 npm start`. Leave it unset where the browser can sandbox.

## Limits

It does not submit applications, fill employer or job-board forms, log in to third-party sites, read browser
cookies or profiles, or fetch LinkedIn by URL. LinkedIn input is your own export files only. PDF export needs
Chrome or Edge installed (or `CHROME_BIN` set). Drafts are only as good as the provider and your profile; read
every line before you send it anywhere.

## Checks

    npm test
    npm run gates

See AGENTS.md, CONTRIBUTING.md and SECURITY.md.
