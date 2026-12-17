---
id: smartrecruiters
title: "Source: SmartRecruiters public postings API"
status: open
wave: 1
labels: [source]
---
Status: not built. Shortlist does not fetch from this source.
## What
Read postings from SmartRecruiters public postings API through the Source interface (sources/base.py).
## Acceptance
- [ ] terms re-read: URL, date, what they allow, required attribution and rate limit, recorded in terms()
- [ ] off by default; turned on in config; makes no request until the user asks
- [ ] maps every field it can onto Posting; unknown fields dropped, never guessed
- [ ] a recorded-response fixture (invented or the provider's own documented sample), and a test with no network
- [ ] the README's outbound-calls list names it
## Not
No login, cookie, browser automation or scraping.
