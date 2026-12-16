"""Score a draft profile against the truth written in tests/fixtures/rehearsal/truth.json."""
import json
from pathlib import Path

FIX = Path(__file__).resolve().parent / 'fixtures' / 'rehearsal'
TRUTH = json.loads((FIX / 'truth.json').read_text(encoding='utf-8'))


def _l(s):
    return ' '.join((s or '').lower().split())


def lost_words(text, draft, unplaced):
    """Words (3+ letters) of the source text that appear nowhere in the draft or the unplaced list."""
    import re
    have = json.dumps([draft, unplaced], ensure_ascii=False).lower()
    return sorted({w for w in re.findall(r'[a-z]{3,}', text.lower()) if w not in have})


def score(draft, truth):
    """List of failure strings; empty means the draft matches what was written."""
    f = []
    c = draft['contact']
    for k in ('name', 'email', 'phone', 'location'):
        if k in truth and _l(c[k]) != _l(truth[k]):
            f.append('%s: got %r want %r' % (k, c[k], truth[k]))
    want, got = truth['roles'], draft['roles']
    if len(got) != len(want):
        f.append('roles count: got %d want %d' % (len(got), len(want)))
    for w, g in zip(want, got):
        for k in ('title', 'company', 'start', 'end'):
            if _l(g[k]) != _l(w[k]):
                f.append('role %s: %s got %r want %r' % (w['company'], k, g[k], w[k]))
        if len(g['bullets']) != w['bullets']:
            f.append('role %s: bullets got %d want %d' % (w['company'], len(g['bullets']), w['bullets']))
    if 'skills' in truth:
        names = [_l(s['name']) for s in draft['skills']]
        for s in truth['skills']:
            if _l(s) not in names:
                f.append('skill missing: %r' % s)
        extra = [n for n in names if n not in {_l(s) for s in truth['skills']}]
        if extra:
            f.append('skill extra: %r' % extra)
    if 'education' in truth:
        schools = [_l(e['school']) for e in draft['education']]
        if schools != [_l(s) for s in truth['education']]:
            f.append('education schools: got %r want %r' % (schools, truth['education']))
    if 'summary_starts' in truth:
        s = draft['summary']
        if not (s.startswith(truth['summary_starts']) and s.endswith(truth['summary_ends'])):
            f.append('summary: got %r' % s[:80])
    return f
