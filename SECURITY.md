# Security

## Reporting a vulnerability

Please report a vulnerability privately through GitHub: open this repository's **Security** tab and choose
**Report a vulnerability**. That opens a private report that only the maintainers can read.

Please do not open a public issue for a security problem, and do not include real personal data, tokens or keys in
a report. A description, the version you ran and the steps to reproduce it are enough.

## Which versions get fixes

Only the latest release gets security fixes. If you run an older version, update to the latest release first and
check whether the problem is still there.

## What to expect

Shortlist runs on your own computer and binds to the local machine by default. Reports about anything that
lets another program or web page read your data folder, reach the local API without the token, or make the app
run a command you did not set are especially welcome.

## The page's Content-Security-Policy

Every response carries its own policy with a fresh style nonce. The app page puts its nonce in a
`jobkit-style-nonce` meta tag, and the resume preview frames use it for their one style block: a preview frame is a
`srcdoc` document, so it runs under the page's policy. No script runs in a preview frame, and any style without the
nonce is refused.

`font-src` is `data:` only. The resume and cover-note fonts ship in the repository (`templates/fonts/`, each with
its licence) and are embedded in the printed document and its preview as `data:` URIs, so page count and fill do
not depend on the fonts a machine has installed, and no font is ever fetched.

`connect-src` is `'self'` on every response except the app page. Model providers are never called from the
browser: the server calls the API or runs the command you set, so the browser needs no provider endpoint.

The app page alone also allows `https:` in `connect-src`, for one browser-side read: **Preview URL** for a public
resume template (docs/privacy.md, "Outbound calls", item 4). The address is one you type, so the host cannot be listed in
advance. The page limits that read in code: HTTPS only, a public host name, no port, credentials, query or
fragment, a path ending in `.json`, no cookies or app token, no referrer, redirects refused, 16 KiB and eight
seconds at most. The template is read as data and checked; it is never run or put into the page as markup. To keep
the policy at `'self'`, use a local template file instead of Preview URL.
