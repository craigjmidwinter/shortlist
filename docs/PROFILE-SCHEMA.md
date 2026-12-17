# Profile schema, version 1

Your profile is one JSON file, `profile.json`, in the data folder (`SHORTLIST_DATA`, or the per-user folder named
in the README). Everything the app writes about you comes from it, and every draft cites items in it by `id`.

Code: `core/profile.py`. Example: `fixtures/robin-profile.json` (invented).

## Rules

- `schema_version` is the whole number `1`. Any other value is rejected with a message naming both versions.
- Every list item has an `id`: 1 to 64 characters, lower-case letters, digits, `-` or `_`, starting with a letter or
  digit. Ids are unique across the whole file and should not change once drafts cite them.
- Unknown fields are rejected, so a typo is caught instead of silently ignored.
- `headlines`, `competencies`, `projects`, `deny`, `roles[].previous_titles`, `roles[].url`, `education[].location`
  and `education[].status` are optional: a profile
  written before they existed is still valid, and a missing one reads as empty.
- The line under your name on a resume is one of your `headlines`. With none, it is your most recent role's title,
  but only when that reads as a job title and is not the name of any employer in the profile; otherwise there is no
  such line.
- Text fields may be empty; they may not be a number or a list.
- The file is written with 2-space indent, key order kept, UTF-8 and a final newline. Import then export gives the
  same bytes.

## Fields

| Field | Type | Notes |
| --- | --- | --- |
| `schema_version` | number | `1` |
| `contact` | object | `name`, `email`, `phone`, `location` (text), `links` (list of text) |
| `summary` | text | |
| `roles[]` | object | `id`, `company`, `title`, `start`, `end` (empty means current), `location`, `bullets[]` |
| `roles[].bullets[]` | object | `id`, `text`, `flagship` (true or false); optional `answer` and `added` on a bullet you confirmed from an answer |
| `skills[]` | object | `id`, `name`, `category` |
| `education[]` | object | `id`, `school`, `degree`, `start`, `end` |
| `stories[]` | object | `id`, `title`, `text`, `tags` (list of text) |
| `answers[]` | object | `id`, `question`, `text`; optional `role` (a role id, or empty), `requirement`, `source`, `added`, `state` (`complete`, or `partial` when you chose "That's all I have" or the one follow-up left something unnamed). optional `project` (a project id, for an answer Common gaps or Build your knowledge base tied to a project), `gap` (the Build your knowledge base question it answers, such as `role-no-outcome:role-2`, or `other`), `coach_session`, `coach_question`, `coach_from` (for an answer saved from interview practice, `source` `"coach"`: the prep session, its question and `practice` or `debrief`; it is the person's own words, evidence like a typed answer), `links` (a list: the other posting requirements, lowercased, you said this answer covers with "Use that answer"; it counts as their evidence too, one answer, never a copy). A fit question saves your answer here with `source` `"you"`: the text is exactly what you typed (with your follow-up, if one was asked). An answer is evidence: it counts toward the fit at once and never prints by itself. It reaches a resume only as a bullet you confirm ("Make this a bullet"), which joins the role or project as an ordinary bullet with `answer` (the answer's id) and `added` (the day) |
| `headlines[]` | object | optional. `id`, `text`: short positioning lines you write, such as "Staff platform engineer". One is shown under your name; tailoring picks the one that fits the posting and cites it. Never an employer's name |
| `competencies[]` | object | optional. `id`, `text`: a short list of strength areas, shown as one line after the summary |
| `projects[]` | object | optional. `id`, `name`, `url`, `bullets[]` (`id`, `text`; optional `source`, `answer`, `added`); optional `start`, `end` (printed after the name) and `answer` (the answer a project was made from with "Make this a project"): shown as a Projects section. A line with `source` `"you"` and no `answer` is an answer Common gaps saved before answers became evidence: it counts toward the fit and does not print until you make it a bullet |
| `education[].location`, `education[].status` | text | optional. Where the school is, and a status such as "incomplete", printed after the program |
| `deny[]` | list of text | optional. Phrases you say are not true of you. A line that contains one is never imported, tailored in or printed, and each one stripped is reported |
| `roles[].previous_titles` | list of text | optional. Earlier titles at the same employer, shown in brackets after the title ("prev. …") |
| `roles[].url` | text | optional. A web address shown in place of the dates when a role has none, for a side project |
| `preferences` | object | see below |

### preferences

| Field | Type | Notes |
| --- | --- | --- |
| `home_location` | object | `city`, `region`, `country`, `city_pattern` (a regular expression that recognises your area in a posting) |
| `locations` | list of text | places you will consider |
| `seniority_floor` | text | lowest level to show, for example `senior` |
| `comp_floor` | number or null | lowest pay to show; `null` for none |
| `comp_currency` | text | |
| `role_family` | text | the kind of work you search for |
| `languages` | list of text | languages and tools you work in |
| `branch_ranks` | object | name to number; lower ranks first |
| `branch_weights` | object | name to number |
| `skip_lists` | object | `companies`, `titles`, `keywords` (lists of text) to hide |
| `scoring_axes[]` | object | `id`, `label`, `weight` (number) |

## Validation

`validate(data)` returns a list of `{"path", "message"}` items, empty when the profile is valid. Paths look like
`roles[0].bullets[1].id`. It never raises on bad input.

## Skipping onboarding

`empty_profile()` returns a valid profile with every list empty and every text field blank.

## API

- `GET /api/profile` returns the profile, or 404 `{"error": ...}` when none is saved. The `X-Profile-Revision`
  response header names the saved profile's revision (a hash of the file).
- `PUT /api/profile` takes the whole profile as the body, and the revision it was loaded at in the
  `X-Profile-Revision` request header (empty when there was no profile). Valid data is written; invalid data gives
  422 with `{"error": ..., "errors": [...]}` and nothing is written. Without the header it gives 428, and with an older
  revision 409 (`"stale": true`, the current `"revision"`); nothing is written in either case. A save returns the new
  `"revision"`.
