# Shortlist

**Fewer applications, better ones.**

Shortlist runs on your computer and does the tedious half of a job search. It ranks postings against your real
experience and says why. It asks the questions a recruiter would. It drafts a résumé and cover note where every line
cites your own history, because a tailored résumé that makes things up is worse than none.

Your data doesn't leave your machine unless you tell it to, and it never applies for you. You still do the interview.
Sorry.

![The ranked list, with why the selected posting fits (sample data)](docs/img/ux/04-home.png)

> Status: v0.1, the first public release.

## Quickstart

Setup, in five steps:

1. **Pick one way to run it.**
   - **Docker:** everything included, PDF export too. Set `SHORTLIST_TOKEN` to any long random string first.

         docker compose up --build

   - **Local:** Python 3.10+ and npm. PDF export needs Chrome or Edge installed (or `CHROME_BIN` set to one).

         npm start

2. **Open http://127.0.0.1:8787.** With Docker, type your `SHORTLIST_TOKEN` when the page asks for it.
3. **First run** is one screen: your résumé or LinkedIn export, what you're searching for, and an optional AI tool.
4. **Add a posting:** paste one, or turn on a company board in Sources.
5. **Pick one, tailor it, export the PDF,** and apply yourself.

Moving from an older Docker image? Its data volume belongs to root, so give it to the app's user once:
`docker compose run --rm --user root app chown -R 10001:10001 /data`. Full setup, data folder and settings:
[docs/guide.md](docs/guide.md).

## What it does

| | |
|---|---|
| **Ranks postings** | A list sorted by fit, with the reasons shown. Filters narrow it and never hide why. |
| **Asks about the gaps** | When a posting wants something your profile doesn't show, it asks you, with one follow-up at most for where, when and how much. |
| **Tailors honestly** | A résumé and cover note where every line cites a profile item. A line that can't be traced is dropped, not used. |
| **Fills the page** | Up to two pages (three if you allow it), the last one filled properly: spacing first, then your own content. Nothing invented to pad it. |
| **Turns answers into bullets** | Your answers count as evidence. One becomes a résumé bullet only when you confirm it, and you can undo it. |
| **Builds your knowledge base** | Optional questions about the gaps in your own profile, outside any posting. |
| **Doesn't repeat itself** | A question you already answered or declined, on any posting, isn't asked as new. You see your earlier answer and decide. |
| **Exports PDFs** | Seven designs, Letter or A4. After export the text is read back (with pdftotext or pypdf), and a one-column résumé is checked so applicant tracking systems read it in the right order. |
| **Tracks the rest** | Applications, interview rounds, debriefs and a fit check, all local. |

Keys on the list: `j`/`k` move, `p` pick and tailor, `x` skip, `u` undo, `o` open, `/` search.

## Bring your own AI, or none

Ranking, the fit check, page fill and the gap questions work with no AI at all. Tailoring and a few drafting steps
use a provider you set:
- a command already on your machine (Claude Code, Codex, `llm`, `ollama`, and a few others);
- or an API key, the API's address and a model name.

For tailoring it sends only the posting, the profile items it needs and the instruction. Its output goes through a
fact check before you see it. Details: [docs/privacy.md](docs/privacy.md#what-is-sent-to-the-provider).

## Your data stays on this computer

- **One folder,** made so only your user can open it. No account, no cloud copy. Back it up by copying the folder.
- **Network calls happen only when you ask:** your provider, a posting link you paste, job sources you turn on
  (Greenhouse, Lever and Ashby company boards), the opt-in Indeed scraper, and a résumé template address you
  preview.
- **No telemetry,** no login, no cookies, no browser automation.

The complete list of every outbound call, and what each sends: [docs/privacy.md](docs/privacy.md).

## Optional modules

All off by default. One that is off does not run at all.

| Module | What it does |
|---|---|
| **Interview prep** | Likely questions for one interview, a study page per question, practice with feedback. Only your own answers can be saved to your knowledge base. |
| **Mail triage** | Reads a mail folder on this computer and proposes status changes for you to confirm. No network call, no model. |
| **Scraper: Indeed** | Searches public job pages slowly, without logging in. Indeed's terms forbid automated access; turning it on is your call. |

How to turn them on, and exactly what each one reads and sends: [docs/modules.md](docs/modules.md).

## What it won't do

- Submit applications, fill job-board forms, or log in to anything.
- Fetch LinkedIn. Bring your own export.
- Make your drafts better than your profile. Read every line before you send it.

PDF export needs Chrome or Edge (or `CHROME_BIN`).

## Security

Local only: it listens on `127.0.0.1`, checks the Host and Origin of every request, and needs a per-start token on
its API calls. Don't expose it to a network. Details: [docs/security.md](docs/security.md). To report a problem:
[SECURITY.md](SECURITY.md).

## More

- [docs/guide.md](docs/guide.md): the full walk-through, settings, markdown pipeline import, tracking, interviews and
  the fit check.
- [docs/privacy.md](docs/privacy.md): outbound calls, the data folder and the provider.
- [docs/modules.md](docs/modules.md): optional modules in depth.
- [docs/security.md](docs/security.md): the token, network binding and the PDF browser sandbox.

## Contributing

    npm test
    npm run gates

See [AGENTS.md](AGENTS.md), [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md).
