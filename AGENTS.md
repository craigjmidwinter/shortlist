# AGENTS.md

Shortlist (repository `job-search-kit`): local-first job-search app (Python standard library server, plain web UI, no build step).

- Run: `npm start` (port 8787). Test: `npm test`. Gates: `npm run gates`, `python3 tools/leak_scan.py control`.
- Layout: `server/` API, `web/` UI, `sources/` job sources (one interface), `tasks/sources/` one task per source, `tools/` gate scanners, `laps/` per-lap builds and reports.
- Rules: no personal data (fixtures use Robin Example, robin@example.com, +1 555 0100, Example Corp, Sample Labs, Springfield); secrets only from the environment; no submitting applications, no login, no cookies, no scraping; no third-party hosts beyond the outbound list in docs/privacy.md.
- Every claim in a generated draft must trace to a knowledge-base item.
