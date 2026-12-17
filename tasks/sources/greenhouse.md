---
id: greenhouse
title: "Source: Greenhouse job board API"
status: done
wave: 1
labels: [source]
---
Status: built (sources/greenhouse.py, a provider).
## What
Read postings from Greenhouse job board API through the Source interface (sources/base.py).
## Acceptance
- [ ] terms re-read: URL, date, what they allow, required attribution and rate limit, recorded in terms()
- [x] off by default; turned on in config; makes no request until the user asks
- [x] maps every field it can onto Posting; unknown fields dropped, never guessed
- [x] a recorded-response fixture (invented or the provider's own documented sample), and a test with no network
- [x] the README's outbound-calls list names it
## Not
No login, cookie, browser automation or scraping.
