---
id: ashby
title: "Source: Ashby job posting API"
status: done
wave: 1
labels: [source]
---
Status: built (sources/ashby.py, a provider).
## What
Read postings from Ashby job posting API through the Source interface (sources/base.py).
Shipped: sources/ashby.py (board listing and a pasted posting URL), with tests in tests/sources_test.py and
tests/postings_test.py. The terms page is recorded in terms() as unverified until a person re-reads it.
## Acceptance
- [ ] terms re-read: URL, date, what they allow, required attribution and rate limit, recorded in terms()
- [x] off by default; turned on in config; makes no request until the user asks
- [x] maps every field it can onto Posting; unknown fields dropped, never guessed
- [x] a recorded-response fixture (invented or the provider's own documented sample), and a test with no network
- [x] the README's outbound-calls list names it
## Not
No login, cookie, browser automation or scraping.
