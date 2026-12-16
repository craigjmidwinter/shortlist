# Tests

Run all: `python -m unittest discover -s tests -p "*_test.py"`. Standard library only. Every fixture person is
Robin Example; every company is invented.

Ported with the scoring and guard modules (lap 1):

- `ranking_score_test.py`: score terms, seniority gaps and floor, skip lists, comp floor and branch ranks.
- `fact_guard_test.py`: invented numbers, names and credentials, the deny list, the profile as the record.
- `strength_check_test.py`: outcome share, flagship bullets, undated entries, verbatim reuse.
- `core_modules_test.py`: import smoke for each ported module, plus work mode, stack fit, role family, dedupe,
  skips, job folders, first-pass drops and the upload name.

Left out until lap 2 (they need modules that are not ported yet), each with its reason:

- `codex_runner_test`: tests the agent-CLI runner, which has write access and is removed for v0.1.
- `next_tailor_test`, `pick_to_apply_test`: need `next`, which carries the removed form-answer stages.
- `interviews_test`, `snapshots_test`: need the interviews and snapshots modules (lap 2).
- `provider_execution_test`, `startups_test`, `render_fit_test`: need modules deferred to lap 2 or the old renderer.
- `intake_url_test`: with `intake_url` (WP5 second half); it will use an invented posting and no network.
- A source test that checked flagship markers against the old renderer's PDF text is dropped: the new renderer
  works from profile bullets (`flagship` is a field), not a markdown marker.

Fit check: `fit_test.py` (matrix rows, derived coverage, bad citation, caps, plausible-only questions, dismissal,
confirm-before-write, persistence) and `fit_api_test.py` (the three routes, token, flow). Offline, no provider.

Mail triage: `mailtriage_test.py` (default-off effect with open/scandir spies, each pattern class, flagged
instruction-shaped text, escaped and capped snippets, folder left untouched, planted markers absent from logs,
output and data files, proposals not saved, token, accept through the status route, and the source floor grep).
Fixtures are invented and written to a temp folder at test time.

Web UI (the redesign pass): `js/lib.test.js` holds the page's pure logic tests (filters and their counts, the one
action helper with its 15 s limit, the profile editor's moves and the re-read merge plan); it needs `node` and is run
by `ui_logic_test.py`, which skips when node is missing and also parses every `web/*.js`. `ui_static_test.py` checks
what the page loads, its roles, and that colours come only from the token block. `harness_test.py` covers finding a
CLI by `--help` and Test connection, using the stand-in scripts in `fake_cli/` (never a real CLI or a model).
`gates_test.py` also proves that `tools/screenshots.py` removes its temporary folder and opens no port.
