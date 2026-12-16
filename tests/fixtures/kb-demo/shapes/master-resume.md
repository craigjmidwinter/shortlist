# Robin resume — Robin Example

## contact
- email: robin@example.com
- phone: +1 555 0100
- location: Springfield
- site: example.com/robin
- code: example.com/robin/code
- open to: remote or hybrid work around Springfield
- languages: English and Spanish
- tone: plain and direct, numbers first
- positioning: platform engineer who also writes the runbooks

## Lumen
- Started Lumen, the Example Corp status page, as a weekend prototype in 2022.
- Grew Lumen from one team to all nine product groups by 2024.

## Springfield Platform Guild
Robin runs a monthly meetup for platform engineers in Springfield. Talks are short and practical, and every one ends with a runbook.

## Atlas Lumen — what Atlas customers and Lumen operators do
**Atlas** keeps the order history for every Example Corp store.
**Lumen** shows the state of each Atlas service at a glance.
**Operators** read Lumen first when a page fires, Present or not.
**Customers** never see either system directly.
**Robin** owns both on-call rotations.

## experience

### Example Corp (Platform group / remote) — 2019 – Present
**Staff Platform Engineer** (team: Atlas platform)
- Cut paging volume by 40% by rebuilding alert rules around user-facing symptoms.
- Led the move of 30 services to Kubernetes with no customer-visible downtime.
- Wrote the incident review guide used by four teams.
- Introduced error budgets for six customer-facing services.
- Ran quarterly game days that found 12 failure modes before customers did.
**Promoted to Staff Platform Engineer, March 2021-onward:** took over the Atlas on-call rotation and its budget.
- Moved nightly batch jobs to an event queue, cutting end-to-end delay from hours to minutes.
- Built a self-serve metrics catalogue used by 60 analysts.
- Mentored three junior engineers through their first on-call rotations.
- Ran the weekly design review for the payments team.
**Atlas migration:** since 2022 the order store runs on the new cluster.
- Planned the Atlas cut-over in four weekend windows with a rollback for each.
- Rewrote the paging rules so a page always means **act now
- Shrank the Atlas backup window from six hours to forty minutes.
- Added per-tenant rate limits that stopped one store from slowing the rest.
**Lumen launch, Present:** the status page every operator opens first.
- Wrote the Lumen data model and its first three dashboards.
- Linked every Lumen alert to the runbook step that answers it.
**Cost work, Jan 2023:** a review of every cluster's spend.
- Cut the monthly cluster bill by 22% by right-sizing node pools.
- Retired 14 idle databases after checking each owner.
**Hiring:**
- Interviewed 40 platform candidates and wrote the take-home exercise.
- Rewrote the platform onboarding guide; new hires shipped in week one.
**Reliability reviews, since 2021:** a monthly reading of every incident.
- Chaired 30 monthly reliability reviews across five teams.
- Tracked review actions to closure; 90% closed within a quarter.
- Published a quarterly reliability note read by the leadership group.
**Tooling, Now:**
- Built a deploy checker that blocks a release with a failing health probe.
- Replaced three shell deploy scripts with one tested tool.
- Wrote the on-call handbook that new engineers read in their first week.
- Added synthetic checks for the twelve busiest store pages.
- Set up the shared incident channel and its pinned checklist.
- Moved secrets for 30 services into the managed secret store.

### Sample Labs — 2016 – 2019
**Backend Developer / Data Engineer / On-call Lead** —
- Built the billing export pipeline that processes 2 million rows a night.
- Reduced API p95 latency from 800 ms to 200 ms with `pgbouncer` and query plans.
**Billing rebuild, 2017-onward:** the export moved to a queue.
- Added retries and idempotency keys to the billing export, ending duplicate invoices.
- Split the reporting database from the main one, ending month-end slowdowns.
**On-call:**
- Led the four-person on-call rotation for the billing services.

### Example Freight Co Logistics — 2013 – 2016
**Operations Analyst** (Jan 2013 – Mar 2016) — data, route-planning
- Rebuilt the delivery-route spreadsheet as a small database used by 12 dispatchers.
- Cut weekly fuel-report preparation from two days to two hours.
- Trained the night shift on the new route lookup.
**Depot data, May 2014:** a clean-up of the depot records.
- Cleaned five years of shipment records ahead of a warehouse move.
- Wrote the first data dictionary for the freight team.
- Built a late-delivery report that the depot managers read each morning.
**Route planning:**
- Mapped depot visits by hour to set weekend staffing.
- Cut empty return trips by 15% with a simple matching sheet.
**Reporting, since 2015:**
- Automated the monthly depot report with Python and SQL.
- Moved the fuel log from paper to a shared form.
**Dispatch, Current:**
- Kept the weekend truck-swap sheet up to date for 18 depots.

## open source
**ledgerkit** — open-source CSV reconciliation tool; maintainer since 2018. It matches rows on a chosen key, reports added, removed and changed rows, and runs in the nightly checks of three teams. Outside contributors send fixes most months, and each release note lists who wrote what and why it changed.
It reconciles two CSV exports row by row and reports what differs, with a plain summary at the end.
**tidepool-cli** — command-line client for a public tide-data API. It supports offline mode, a cache per station, and a plain table output that other scripts can read without parsing. Outside contributors send fixes most months, and each release note lists who wrote what and why it changed.
It caches each day of readings so a second request costs nothing.
**alertlint** — a checker for alert rules, used by the Atlas team. It reads every alert rule in the repository, flags missing runbook links and cause-based pages, and fails the build on each. Outside contributors send fixes most months, and each release note lists who wrote what and why it changed.
It flags rules with no runbook link and rules that page for a cause rather than a symptom.
**runbook-kit** — templates for runbooks that answer one page each. Each template asks what the page means, how to check it, how to fix it and how to confirm the fix, in that order. Outside contributors send fixes most months, and each release note lists who wrote what and why it changed.
Each template starts from the page text and ends with how to check the fix.
**pgsnap** — a small tool that snapshots query plans for review. It stores each plan beside its query, compares plans across releases, and marks the ones whose cost went up by half or more. Outside contributors send fixes most months, and each release note lists who wrote what and why it changed.
Plans are stored next to the query so a review can compare them over time.
**queue-probe** — a health probe for event queues. It reports the age of the oldest message and the rate of new ones, so a stalled consumer pages before the queue fills. Outside contributors send fixes most months, and each release note lists who wrote what and why it changed.
The probe reports the age of the oldest message, not just the queue length.
**depot-map** — a map of depot visits by hour, from the freight years. It turns a visit log into an hour-by-hour map per depot, with the empty hours shaded so weekend staffing can follow them. Outside contributors send fixes most months, and each release note lists who wrote what and why it changed.
Hours with no visits are shown as gaps so staffing can follow them.
**metrics-catalogue** — the open half of the Example Corp metrics catalogue. Every metric lists its owner, unit, source table and the dashboards that read it, and stale metrics are flagged each month. Outside contributors send fixes most months, and each release note lists who wrote what and why it changed.
Every metric names its owner, its unit and the dashboard that uses it.
**ratelimit-demo** — a worked example of per-tenant rate limits. It runs three tenants against one service and shows the noisy one slowed while the other two keep their normal speed. Outside contributors send fixes most months, and each release note lists who wrote what and why it changed.
The example shows one noisy tenant slowed while the rest keep their speed.
**docs-lint** — checks that every runbook link resolves. It runs on every change to the runbook folder, follows each link, and lists the broken ones with the line they are on. Outside contributors send fixes most months, and each release note lists who wrote what and why it changed.
It runs on every change to the runbook folder and lists each broken link.

## product
- Wrote the Lumen roadmap for 2023 with three product managers.
- Ran 12 operator interviews to pick the first Lumen dashboards.
- Defined the Lumen service levels shown to store managers.
- Cut the Lumen page load from four seconds to one.
- Set the Atlas deprecation plan with the store systems team.
- Published the Lumen changelog every two weeks.
- Ran the Lumen beta with four store regions before the full launch.
- Wrote the Lumen help pages that store managers read first.
- Set the quarterly Lumen goals with the operators' leads.
- Tracked Lumen adoption by region and shared it each month.

## personal projects

## volunteer
**Springfield Food Bank, Volunteer Coordinator** — 2012 – 2014

## education
**Springfield State University** — BSc / Computer Science, minor Statistics, honours, 2009–2013

## skills (Atlas Lumen stack)
- Python, Go, SQL
- Kubernetes, Terraform, PostgreSQL
- Observability and alert design
- Incident review
- Event queues
- Capacity planning
- Prometheus, Grafana, OpenTelemetry
- Kafka, RabbitMQ, Redis
- Docker, Helm, Argo CD
- Bash, Linux, systemd
- AWS, GCP, Cloudflare
- Git, CI pipelines, code review

## Cobalt (Example Corp hackweek, in the Atlas years)
- Built Cobalt, a replay tool for Atlas traffic, in the 2023 hackweek.
- Cobalt found two cache bugs before the Atlas cut-over.
