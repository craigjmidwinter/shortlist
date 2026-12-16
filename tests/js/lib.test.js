/* Tests for web/lib.js. Run by tests/ui_logic_test.py with node; no packages. */
'use strict';
const assert = require('assert');
const path = require('path');
const L = require(path.join(__dirname, '..', '..', 'web', 'lib.js'));

const NOW = Date.parse('2026-12-11T12:00:00Z');
const tests = [];
function test(name, fn) { tests.push([name, fn]); }

function row(id, o) {
  return Object.assign({ posting_id: id, title: 'Engineer ' + id, company: 'Example Corp', location: 'Springfield', score: 5,
    matched: [], missing: [], nice_to_have: [], source: 'greenhouse', posted_at: '2026-12-09', added_at: '2026-12-10T08:00:00Z',
    work_mode: { mode: 'remote', local: false, label: 'remote' }, role_family: 'software', state: 'new' }, o || {});
}
const ROWS = [
  row('a', { title: 'Staff Platform Engineer', work_mode: { mode: 'remote', local: false } }),
  row('b', { title: 'Engineering Manager', company: 'Sample Labs', work_mode: { mode: 'hybrid', local: true }, source: 'lever', role_family: 'leadership', posted_at: '2026-11-20' }),
  row('c', { title: 'Principal Engineer', company: 'Demo Systems', work_mode: { mode: 'onsite', local: true }, salary_max: 180000, location: 'Shelbyville' }),
  row('d', { title: 'Data Analyst', company: 'Placeholder Inc', work_mode: { mode: 'unknown', local: false }, role_family: 'other', salary_max: 90000, posted_at: '', added_at: '' })
];
function ids(rows) { return rows.map(function (r) { return r.posting_id; }).join(''); }
function F(o) { return Object.assign(L.defaultFilters(), o); }

test('no filter keeps every row in the given order', function () {
  assert.strictEqual(ids(L.applyFilters(ROWS, F(), { now: NOW })), 'abcd');
});
test('profile floors can be inspected without changing rank', function () {
  const rows = [row('a', { below_floor: true }), row('b')];
  assert.strictEqual(ids(L.applyFilters(rows, F())), 'b');
  assert.strictEqual(ids(L.applyFilters(rows, L.cleanFilters({ showBelow: true }))), 'ab');
});
test('stored review excludes legacy bank lines and keeps review notices', function () {
  const notice = { section: 'Not shown', text: '12 more lines not shown' };
  assert.deepStrictEqual(L.reviewLines([{ section: 'Bullet bank', text: 'Built reports.' }, notice]), [notice]);
});
test('merge adds missing bullets to an existing project once', function () {
  const p = { projects: [{ id: 'p1', name: 'Demo', bullets: [{ id: 'b1', text: 'Built charts.' }] }] };
  const d = { projects: [{ name: 'Demo', bullets: [{ text: 'Built charts.' }, { text: 'Wrote tests.' }] }] };
  const plan = L.mergePlan(p, d);
  assert.strictEqual(plan.length, 1);
  const out = L.applyMerge(p, plan, [plan[0].key]);
  assert.strictEqual(out.projects[0].bullets[1].text, 'Wrote tests.');
  assert.strictEqual(L.mergePlan(out, d).length, 0);
});
test('a staged bullet bank is a merge choice that carries only its token', function () {
  const p = { projects: [], roles: [] };
  const d = { bank_import: { token: 'tok-1', count: 3 } };
  const plan = L.mergePlan(p, d);
  assert.strictEqual(plan.length, 1);
  assert.strictEqual(plan[0].kind, 'bank');
  assert.match(plan[0].label, /3 lines/);
  assert.deepStrictEqual(L.applyMerge(p, plan, [plan[0].key]).bank_import, { token: 'tok-1', count: 3 });
  assert.strictEqual(L.applyMerge(p, plan, []).bank_import, undefined);
  assert.strictEqual(L.mergePlan(p, { bank_import: { token: 'x', count: 0 } }).length, 0);
});
test('filters narrow and never re-rank', function () {
  const shuffled = [ROWS[2], ROWS[0], ROWS[3], ROWS[1]];
  assert.strictEqual(ids(L.applyFilters(shuffled, F({ modes: ['remote', 'onsite'] }), { now: NOW })), 'ca');
});
test('work mode, near me and location', function () {
  assert.strictEqual(ids(L.applyFilters(ROWS, F({ modes: ['hybrid'] }))), 'b');
  assert.strictEqual(ids(L.applyFilters(ROWS, F({ nearMe: true }))), 'bc');
  assert.strictEqual(ids(L.applyFilters(ROWS, F({ location: 'shelby' }))), 'c');
});
test('salary floor: no salary stated stays unless hidden', function () {
  assert.strictEqual(L.salaryOf(ROWS[0]), null);
  assert.strictEqual(L.salaryOf(ROWS[2]), 180000);
  assert.strictEqual(ids(L.applyFilters(ROWS, F({ salaryFloor: 150000 }))), 'abc');
  assert.strictEqual(ids(L.applyFilters(ROWS, F({ salaryFloor: 150000, hideNoSalary: true }))), 'c');
  assert.strictEqual(ids(L.applyFilters(ROWS, F({ hideNoSalary: true }))), 'cd');
});
test('posted within N days: an unknown date is kept', function () {
  assert.strictEqual(L.ageDays(ROWS[0], NOW), 2);
  assert.strictEqual(L.ageDays(ROWS[3], NOW), null);
  assert.strictEqual(ids(L.applyFilters(ROWS, F({ maxAgeDays: 7 }), { now: NOW })), 'acd');
});
test('role family, source, company only and hide', function () {
  assert.strictEqual(ids(L.applyFilters(ROWS, F({ families: ['leadership', 'other'] }))), 'bd');
  assert.strictEqual(ids(L.applyFilters(ROWS, F({ sources: ['lever'] }))), 'b');
  assert.strictEqual(ids(L.applyFilters(ROWS, F({ companiesOnly: ['sample', 'demo'] }))), 'bc');
  assert.strictEqual(ids(L.applyFilters(ROWS, F({ companiesHide: ['Example Corp'] }))), 'bcd');
});
test('search needs every word; keywords need any one', function () {
  assert.strictEqual(ids(L.applyFilters(ROWS, F({ q: 'engineer demo' }))), 'c');
  assert.strictEqual(ids(L.applyFilters(ROWS, F({ keywords: ['engineering manager', 'staff platform'] }))), 'ab');
});
test('live counts follow the other filters', function () {
  const c = L.facetCounts(ROWS, F({ modes: ['remote'], sources: ['greenhouse'] }), { now: NOW });
  assert.deepStrictEqual([c.total, c.shown], [4, 1]);
  assert.deepStrictEqual(c.modes, { remote: 1, hybrid: 0, onsite: 1, unknown: 1 });
  assert.deepStrictEqual(c.sources, { greenhouse: 1 });
  assert.strictEqual(c.nearMe, 0);
  assert.strictEqual(L.activeCount(F({ modes: ['remote'], sources: ['greenhouse'], q: 'x', showSkipped: true })), 2);
});
test('a saved filter set is cleaned', function () {
  const f = L.cleanFilters({ modes: ['remote', 'moon'], salaryFloor: '10', maxAgeDays: 14, junk: 1, keywords: ['a', 3, ' '] });
  assert.deepStrictEqual(f.modes, ['remote']);
  assert.strictEqual(f.salaryFloor, null);
  assert.strictEqual(f.maxAgeDays, 14);
  assert.deepStrictEqual(f.keywords, ['a']);
  assert.ok(!('junk' in f));
  assert.deepStrictEqual(L.cleanFilters(null), L.defaultFilters());
});
test('new since the last visit keeps order; no last visit means no band', function () {
  const rows = [row('a', { added_at: '2026-12-11T09:00:00Z' }), row('b', { added_at: '2026-12-01T09:00:00Z' }), row('c', { added_at: '2026-12-11T10:00:00Z' })];
  const s = L.splitNew(rows, '2026-12-10T00:00:00Z');
  assert.deepStrictEqual([ids(s.fresh), ids(s.earlier)], ['ac', 'b']);
  assert.strictEqual(ids(L.splitNew(rows, null).fresh), '');
});
test('sort: fit keeps the ranked order, newest sorts by age', function () {
  assert.strictEqual(ids(L.sortRows(ROWS, 'fit', NOW)), 'abcd');
  assert.strictEqual(ids(L.sortRows(ROWS, 'newest', NOW)), 'acbd');
});
test('age and ago labels', function () {
  assert.deepStrictEqual([L.ageLabel(0), L.ageLabel(6), L.ageLabel(null)], ['today', '6d', '']);
  assert.strictEqual(L.agoLabel('2026-12-11T11:57:00Z', NOW), '3 min ago');
  assert.strictEqual(L.agoLabel('2026-12-11T11:59:30Z', NOW), 'just now');
  assert.strictEqual(L.agoLabel('2026-12-09T11:00:00Z', NOW), '2 days ago');
  assert.strictEqual(L.agoLabel('nonsense', NOW), '');
});

function fakeTimers() {
  const t = { fn: null, cleared: false };
  return { t: t, set: function (fn) { t.fn = fn; return 1; }, clear: function () { t.cleared = true; } };
}
test('action: busy then ok', async function () {
  const seen = [], tm = fakeTimers();
  const r = await L.runAction({ run: function () { return Promise.resolve({ ok: true, body: { ok: true, id: 'a', state: 'picked' } }); },
    onState: function (s, v) { seen.push(s); }, timers: tm });
  assert.deepStrictEqual(seen, ['busy', 'ok']);
  assert.strictEqual(r.value.state, 'picked');
  assert.ok(tm.t.cleared);
});
test('action: a refusal gives the reason, and ok:false in a 200 reply is an error', async function () {
  let r = await L.runAction({ run: function () { return Promise.resolve({ ok: false, body: { error: 'No posting with that id.' } }); }, timers: fakeTimers() });
  assert.deepStrictEqual([r.ok, r.value], [false, 'No posting with that id.']);
  r = await L.runAction({ run: function () { return Promise.resolve({ ok: true, body: { ok: false, message: 'Paste the text instead.' } }); }, timers: fakeTimers() });
  assert.deepStrictEqual([r.ok, r.value], [false, 'Paste the text instead.']);
  r = await L.runAction({ run: function () { throw new Error('x'); }, timers: fakeTimers() });
  assert.strictEqual(r.ok, false);
});
test('action: 15 second timeout ends as an error and the late answer is ignored', async function () {
  const seen = [], tm = fakeTimers();
  let late, cancelled = false;
  const p = L.runAction({ run: function () { return new Promise(function (res) { late = res; }); }, onState: function (s, v) { seen.push([s, v]); },
    timers: tm, onTimeout: function () { cancelled = true; } });
  tm.t.fn();
  const r = await p;
  late({ ok: true, body: {} });
  await Promise.resolve();
  assert.strictEqual(r.ok, false);
  assert.ok(/15 seconds/.test(r.value));
  assert.ok(cancelled);
  assert.deepStrictEqual(seen.map(function (x) { return x[0]; }), ['busy', 'error']);
});

test('action: the default timers work when called as methods (a browser refuses a bare setTimeout on another object)', async function () {
  const realSet = global.setTimeout, realClear = global.clearTimeout;
  global.setTimeout = function (fn, ms) { if (this !== undefined && this !== global) throw new TypeError('Illegal invocation'); return realSet(fn, ms); };
  global.clearTimeout = function (t) { if (this !== undefined && this !== global) throw new TypeError('Illegal invocation'); return realClear(t); };
  try {
    const r = await L.runAction({ run: function () { return Promise.resolve({ ok: true, body: {} }); } });
    assert.strictEqual(r.ok, true);
  } finally { global.setTimeout = realSet; global.clearTimeout = realClear; }
});
test('sources reply: the list of today', function () {
  const r = L.readSources([{ source: 'greenhouse', boards: ['examplecorp'], enabled: true }, { source: 'lever', boards: [], enabled: false }]);
  assert.strictEqual(r.keywords, null);
  assert.deepStrictEqual(r.sources.map(function (s) { return [s.source, s.is_board, s.enabled]; }), [['greenhouse', true, true], ['lever', true, false]]);
});
test('sources reply: an object with keyword sources and a keyword block', function () {
  const r = L.readSources({ sources: [{ source: 'remotive', enabled: true, last_fetch: '2026-12-11T10:00:00Z', added: 41 }, { source: 'adzuna', enabled: false, needs_key: true },
    { source: 'ashby', boards: [], enabled: false }], keywords: { keywords: ['staff engineer'], location: 'Springfield', remote: true, max_age_days: 14 } });
  assert.deepStrictEqual(r.keywords, { keywords: ['staff engineer'], location: 'Springfield', remote: true, max_age_days: 14 });
  assert.deepStrictEqual(r.sources.map(function (s) { return s.is_board; }), [false, false, true]);
  assert.strictEqual(r.sources[0].added, 41);
  assert.strictEqual(L.readSources('junk').sources.length, 0);
});
test('board list import reads names from links and keeps what it cannot read', function () {
  const r = L.parseBoardList('https://boards.greenhouse.example/examplecorp\njobs.lever.example/samplelabs/abc-123, https://jobs.ashbyhq.example/demo.systems\nhttps://example.com/careers plainword\nhttps://boards.greenhouse.example/embed/job_board?for=placeholder');
  assert.deepStrictEqual(r.greenhouse, ['examplecorp', 'placeholder']);
  assert.deepStrictEqual(r.lever, ['samplelabs']);
  assert.deepStrictEqual(r.ashby, ['demo.systems']);
  assert.deepStrictEqual(r.unknown, ['https://example.com/careers', 'plainword']);
});

const PROFILE = {
  schema_version: 1, contact: { name: 'Robin Example', email: 'robin@example.com', phone: '+1 555 0100', location: 'Springfield', links: [] },
  summary: 'Engineer.', roles: [
    { id: 'role-1', company: 'Example Corp', title: 'Senior Engineer', start: '2021-03', end: '', location: 'Springfield', bullets: [{ id: 'role-1-b1', text: 'Cut build time.', flagship: true }, { id: 'role-1-b2', text: 'Led a team of four.', flagship: false }] },
    { id: 'role-2', company: 'Sample Labs', title: 'Engineer', start: '2017-06', end: '2021-02', location: '', bullets: [{ id: 'role-2-b1', text: 'Built a reporting tool.', flagship: false }] }],
  skills: [{ id: 'skill-python', name: 'Python', category: 'Languages' }], education: [{ id: 'edu-1', school: 'Springfield State University', degree: 'BSc', start: '2013', end: '2017' }],
  stories: [], answers: [], preferences: { scoring_axes: [] }
};
test('move a bullet to another role keeps its id and leaves the original untouched', function () {
  const p = L.moveBullet(PROFILE, 'role-1-b2', 'role-2', 0);
  assert.deepStrictEqual(p.roles[1].bullets.map(function (b) { return b.id; }), ['role-1-b2', 'role-2-b1']);
  assert.strictEqual(p.roles[0].bullets.length, 1);
  assert.strictEqual(PROFILE.roles[0].bullets.length, 2);
  assert.deepStrictEqual(L.moveBullet(PROFILE, 'nope', 'role-2', 0), PROFILE);
  const q = L.moveBullet(PROFILE, 'role-1-b1', 'role-1', 5);
  assert.deepStrictEqual(q.roles[0].bullets.map(function (b) { return b.id; }), ['role-1-b2', 'role-1-b1']);
});
test('reorder and new ids', function () {
  assert.deepStrictEqual(L.moveItem(['a', 'b', 'c'], 2, 0), ['c', 'a', 'b']);
  assert.deepStrictEqual(L.moveItem(['a', 'b', 'c'], 0, 9), ['b', 'c', 'a']);
  assert.strictEqual(L.newId(PROFILE, 'role'), 'role-3');
  const taken = {};
  assert.deepStrictEqual([L.newId(PROFILE, 'role-1-b', taken), L.newId(PROFILE, 'role-1-b', taken)], ['role-1-b3', 'role-1-b4']);
});
test('which drafts cite an item', function () {
  const c = L.citedBy([{ posting_id: 'p1', summary: { cites: ['role-1'] }, roles: [{ role_id: 'role-1', bullets: [{ cites: ['role-1-b1'] }] }], cover: [{ cites: ['skill-python', 'role-1-b1'] }], skills: ['skill-python'], education: [] },
    { posting_id: 'p2', summary: {}, roles: [], cover: [{ cites: ['role-1-b1'] }] }, null]);
  assert.deepStrictEqual(c['role-1-b1'], ['p1', 'p2']);
  assert.deepStrictEqual(c['skill-python'], ['p1']);
  assert.strictEqual(c['role-2'], undefined);
});
test('a re-read resume also offers new headlines and projects, and a deny list matches whole words', function () {
  const p = { contact: {}, summary: '', roles: [], skills: [], education: [], headlines: [{ id: 'headline-1', text: 'Platform lead' }] };
  const draft = { contact: {}, roles: [], skills: [], education: [{ school: 'Springfield Technical College', degree: 'Diploma', start: '2010', end: '2012', status: 'incomplete' }],
    headlines: [{ text: 'platform lead' }, { text: 'Staff engineer for tools' }], projects: [{ name: 'Buildcache', url: 'buildcache.example.com', bullets: [{ text: 'Wrote a cache server.' }] }] };
  const plan = L.mergePlan(p, draft);
  assert.deepStrictEqual(plan.map(function (x) { return x.kind; }), ['education', 'headline', 'project']);
  const out = L.applyMerge(p, plan, plan.map(function (x) { return x.key; }));
  assert.deepStrictEqual(out.headlines.map(function (h) { return h.id + ':' + h.text; }), ['headline-1:Platform lead', 'headline-2:Staff engineer for tools']);
  assert.deepStrictEqual(out.projects, [{ id: 'project-1', name: 'Buildcache', url: 'buildcache.example.com', bullets: [{ id: 'project-1-b1', text: 'Wrote a cache server.' }] }]);
  assert.strictEqual(out.education[0].status, 'incomplete');
  assert.strictEqual(p.projects, undefined);
  assert.strictEqual(L.denyMatch('Led a  team of FORTY engineers.', ['led a team of forty']), 'led a team of forty');
  assert.strictEqual(L.denyMatch('Ran Kubernetes.', ['kubernetes']), 'kubernetes');
  assert.strictEqual(L.denyMatch('Led a team of fortyfive.', ['led a team of forty']), '');
  assert.deepStrictEqual(L.denied({ deny: ['kubernetes'], summary: 'x', roles: [{ bullets: [{ id: 'b1', text: 'Ran Kubernetes clusters.' }] }], skills: [{ id: 's1', name: 'Kubernetes' }] }).map(function (x) { return x.id; }), ['b1', 's1']);
});
test('profile problems for the banner', function () {
  assert.deepStrictEqual(L.profileProblems(PROFILE), []);
  const bad = L.clone(PROFILE);
  bad.contact.email = ''; bad.roles[1].start = ''; bad.roles[1].bullets = []; bad.skills = [];
  assert.deepStrictEqual(L.profileProblems(bad), ['Your email is missing.', 'Engineer at Sample Labs has no start date.', 'Engineer at Sample Labs has no bullets, so it will not appear on a resume.', 'No skills are listed.']);
});
test('re-reading a resume is a reviewed merge, never an overwrite', function () {
  const draft = { contact: { name: 'Robin Example', email: 'robin@example.com', phone: '+1 555 0199', location: '' }, summary: 'Engineer.',
    roles: [{ id: 'role-1', company: 'example corp', title: 'Senior Engineer', start: 'Mar 2021', end: 'January 2026', location: '', bullets: [{ id: 'x', text: 'Cut build time.' }, { id: 'y', text: 'Wrote the on-call guide.' }] },
            { id: 'role-2', company: 'Demo Systems', title: 'Staff Engineer', start: '2026-02', end: '', location: '', bullets: [{ id: 'z', text: 'Started the platform team.' }] }],
    skills: [{ id: 's1', name: 'python', category: '' }, { id: 's2', name: 'Terraform', category: '' }], education: [{ id: 'e', school: 'Springfield State University', degree: 'BSc', start: '', end: '' }] };
  const plan = L.mergePlan(PROFILE, draft);
  assert.deepStrictEqual(plan.map(function (x) { return x.kind; }), ['contact', 'role-field', 'bullet', 'role', 'skill']);
  const none = L.applyMerge(PROFILE, plan, []);
  assert.deepStrictEqual(none, PROFILE);
  const some = L.applyMerge(PROFILE, plan, plan.filter(function (x) { return x.kind !== 'contact'; }).map(function (x) { return x.key; }));
  assert.strictEqual(some.contact.phone, '+1 555 0100');
  assert.strictEqual(some.roles[0].end, '2026-01');
  assert.deepStrictEqual(some.roles[0].bullets.map(function (b) { return b.id; }), ['role-1-b1', 'role-1-b2', 'role-1-b3']);
  assert.deepStrictEqual([some.roles[2].id, some.roles[2].bullets[0].id], ['role-3', 'role-3-b1']);
  assert.deepStrictEqual(some.skills.map(function (s) { return s.name; }), ['Python', 'Terraform']);
  const all = Object.keys(L.allIds(some));
  assert.strictEqual(all.length, new Set(all).size);
});
test('a re-read knowledge base offers its notes, deny phrases and claims.json as ticked changes, never a silent overwrite', function () {
  const p = { contact: {}, summary: 'Engineer.', roles: [], skills: [], education: [], stories: [], deny: ['people manager'] };
  const draft = { contact: {}, summary: 'Platform engineer.', roles: [], skills: [], education: [],
    stories: [{ id: 'story-1', title: 'Summary (site-resume.md)', text: 'I build calm platforms.', tags: ['summary'] }],
    deny: ['People manager', 'a phrase'], ledger: { claims: [{ id: 'c1', fact: 'Cut paging by 40%', status: 'verified' }], deny: [{ id: 'd1', pattern: '\\b50 engineers\\b' }] } };
  const plan = L.mergePlan(p, draft);
  assert.deepStrictEqual(plan.map(function (x) { return x.kind; }), ['summary', 'story', 'deny', 'ledger', 'ledger']);
  assert.deepStrictEqual(L.applyMerge(p, plan, []), p);
  const out = L.applyMerge(p, plan, plan.filter(function (x) { return x.kind !== 'summary'; }).map(function (x) { return x.key; }));
  assert.strictEqual(out.summary, 'Engineer.');
  assert.deepStrictEqual(out.deny, ['people manager', 'a phrase']);
  assert.deepStrictEqual(out.stories.map(function (x) { return x.id; }), ['story-1']);
  assert.strictEqual(out.ledger.claims.length, 1);
  assert.strictEqual(out.ledger.deny[0].id, 'd1');
});
test('an unplaced line goes only to a role that was chosen', function () {
  const p = { roles: [{ id: 'role-1', title: 'A', bullets: [{ id: 'role-1-b1', text: 'x' }] }, { id: 'role-2', title: 'B', bullets: [] }], skills: [] };
  assert.strictEqual(L.placeBullet(p, '', 'Volunteer treasurer'), null);
  assert.strictEqual(L.placeBullet(p, 'role-9', 'Volunteer treasurer'), null);
  assert.strictEqual(L.placeBullet(p, 'role-2', '  '), null);
  const out = L.placeBullet(p, 'role-2', ' Volunteer treasurer ');
  assert.deepStrictEqual(out.roles[1].bullets, [{ id: 'role-2-b1', text: 'Volunteer treasurer', flagship: false }]);
  assert.strictEqual(out.roles[0].bullets.length, 1);
  assert.strictEqual(p.roles[1].bullets.length, 0);
});
test('a posting link is a link only when it is http or https', function () {
  assert.strictEqual(L.webLink('https://jobs.example.com/a/1'), 'https://jobs.example.com/a/1');
  assert.strictEqual(L.webLink(' HTTP://jobs.example.com/a '), 'HTTP://jobs.example.com/a');
  ['javascript:alert(1)', ' JavaScript:alert(1)', 'java\tscript:alert(1)', 'data:text/html,x', 'vbscript:x', 'file:///etc/hosts', 'blob:x', '//jobs.example.com/a',
   '/pick/1', 'jobs.example.com/a', 'https:/x', 'https://', 'https://a\nb', '', null, undefined].forEach(function (u) {
    assert.strictEqual(L.webLink(u), '', String(u));
  });
});
test('role family: ambiguous is shown as unclear', function () {
  assert.strictEqual(L.familyLabel('ambiguous'), 'unclear');
  assert.strictEqual(L.familyLabel('software'), 'software');
});
test('postings per source and picks per week', function () {
  const s = L.perSource([{ source: 'lever', added_at: '2026-12-01T00:00:00Z' }, { source: 'greenhouse', added_at: '2026-12-02T00:00:00Z' }, { source: 'lever', added_at: '2026-12-09T00:00:00Z' }]);
  assert.deepStrictEqual(s, [{ source: 'lever', count: 2, last_added: '2026-12-09T00:00:00Z' }, { source: 'greenhouse', count: 1, last_added: '2026-12-02T00:00:00Z' }]);
  const w = L.picksPerWeek([{ history: [{ on: '2026-12-07', status: 'picked' }, { on: '2026-12-09', status: 'applied' }] }, { history: [{ on: '2026-12-06', status: 'picked' }] },
    { history: [{ on: '2026-12-10', status: 'picked' }] }, { history: [{ on: '2026-01-01', status: 'picked' }] }, { history: [] }], new Date(2026, 11, 11, 12).getTime(), 3);
  assert.deepStrictEqual(w, [{ start: '2026-11-23', count: 0 }, { start: '2026-11-30', count: 1 }, { start: '2026-12-07', count: 2 }]);
});

(async function () {
  let bad = 0;
  for (const t of tests) {
    try { await t[1](); console.log('ok   ' + t[0]); }
    catch (e) { bad++; console.log('FAIL ' + t[0] + '\n     ' + (e && e.message).split('\n').join('\n     ')); }
  }
  console.log(tests.length - bad + ' of ' + tests.length + ' passed');
  process.exit(bad ? 1 : 0);
})();
