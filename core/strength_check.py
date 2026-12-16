"""Strength check: how strong is a drafted resume.md? Counts the share of bullets that state a result,
checks marked flagship bullets sit on page one, finds undated entries, flags bullets reused across the
user's other resumes and bullets longer than two lines.

Job folders live under the data folder (core/paths.py).
"""
import json
import re
import sys
from pathlib import Path

from . import paths

FLAGSHIP = '<!-- flagship -->'
OUTCOME_TARGET = 0.4
REUSE_SHARE = 0.3
REUSE_MIN_CORPUS = 10
LINE_CHARS = 235
METRIC = re.compile('\\d\\s*%|\\$\\s?\\d|\\b\\d+(?:\\.\\d+)?\\s?x\\b|\\bfrom\\s+[\\d~]+[^.;]{0,40}\\bto\\s+[\\d~]+|\\b(?:fell|dropped|cut|reduced|grew|grown|doubled|tripled)\\b[^.;]{0,70}\\b(?:to|by|from)\\s+(?:about\\s+|over\\s+)?[\\d~]|\\b\\d[\\d,]*\\+?\\s+(?:github\\s+)?(?:stars|forks|downloads|installer downloads|subscribers|customers|users|installs|releases)\\b|\\bspun\\s+(?:off|out)\\b', re.I)
YEAR = re.compile('\\b(?:19|20)\\d{2}\\b|\\bpresent\\b', re.I)

def body_lines(path):
    text = re.sub('^---\\n.*?\\n---\\n', '', Path(path).read_text('utf-8', errors='replace'), flags=re.S)
    return re.split('\\n##\\s+Gaps\\b', text)[0].splitlines()

def norm(s):
    s = s.replace(FLAGSHIP, '')
    return re.sub('[^a-z0-9 ]+', '', re.sub('\\s+', ' ', s.lower())).strip()

def analyse(path):
    lines = body_lines(path)
    bullets, undated, flagships = ([], [], [])
    seen_chars = 0
    for raw in lines:
        s = raw.strip()
        if s.startswith('### '):
            right = s.split('|', 1)[1] if '|' in s else ''
            if not YEAR.search(right):
                undated.append(s[4:].split('|')[0].strip())
        if s.startswith('- '):
            flag = FLAGSHIP in s
            text = s[2:].replace(FLAGSHIP, '').strip()
            b = {'text': text, 'offset': seen_chars, 'flagship': flag}
            bullets.append(b)
            if flag:
                flagships.append(b)
        if s and (not s.startswith('#')) and ('@' not in s):
            seen_chars += len(re.sub('[*_`]+', '', s.replace(FLAGSHIP, ''))) + 1
    return {'bullets': bullets, 'undated': undated, 'flagships': flagships}

def flagships_lost(before, after):

    def flags(text):
        out = []
        for raw in text.splitlines():
            s = raw.strip()
            if s.startswith('- ') and FLAGSHIP in s:
                out.append(norm(s[2:]))
        return out
    now = {norm(l[2:]) for l in (x.strip() for x in after.splitlines()) if l.startswith('- ')}
    return [f for f in flags(before) if f not in now]

def page_one_chars(path):
    pj = Path(path).parent / 'upload' / 'pagination.json'
    if not pj.exists():
        return None
    try:
        return json.loads(pj.read_text('utf-8'))['page_char_counts'][0]
    except (ValueError, KeyError, IndexError):
        return None

def corpus_bullets(exclude=None):
    counts, n = ({}, 0)
    for p in sorted(paths.jobs_dir().glob('*/resume.md')):
        if exclude and p.resolve() == Path(exclude).resolve():
            continue
        n += 1
        mine = {norm(b['text']) for b in analyse(p)['bullets']}
        for k in mine:
            counts[k] = counts.get(k, 0) + 1
    return (counts, n)

def resolve(arg):
    p = Path(arg)
    return p / 'resume.md' if p.is_dir() else p

def report(path, say=print, corpus=None):
    path = resolve(path)
    a = analyse(path)
    b = a['bullets']
    name = path.parent.name if path.name == 'resume.md' else path.name
    say(f'strength check: {name}')
    if not b:
        say('  no bullets found')
        return {'bullets': 0}
    with_metric = [x for x in b if METRIC.search(x['text'])]
    share = len(with_metric) / len(b)
    flag = 'ok' if share >= OUTCOME_TARGET else f'below the {OUTCOME_TARGET:.0%} target'
    say(f'  outcome share: {len(with_metric)}/{len(b)} bullets = {share:.0%}  ({flag})')
    p1 = page_one_chars(path)
    if not a['flagships']:
        say('  flagships: none marked (a bullet followed by <!-- flagship --> is held to page one and kept by trim)')
    for f in a['flagships']:
        if p1 is None:
            say(f'  flagship (page not known, no upload/pagination.json): {f['text'][:70]}...')
        elif f['offset'] < p1:
            say(f'  flagship on page one: {f['text'][:70]}...')
        else:
            say(f'  FLAGSHIP BELOW PAGE ONE (starts at char {f['offset']}, page one holds {p1}): {f['text'][:70]}...')
    counts, n = corpus if corpus else corpus_bullets(exclude=path)
    if n >= REUSE_MIN_CORPUS:
        reused = [(counts.get(norm(x['text']), 0) / n, x['text']) for x in b]
        reused = [(r, t) for r, t in reused if r > REUSE_SHARE]
        say(f'  verbatim reuse: {len(reused)} bullet(s) shared with more than {REUSE_SHARE:.0%} of {n} other resumes')
        for r, t in sorted(reused, reverse=True)[:5]:
            say(f'    · {r:.0%}: {t[:80]}...')
    else:
        say(f'  verbatim reuse: skipped (only {n} other resumes to compare with)')
    long_ = [x for x in b if len(x['text']) > LINE_CHARS]
    say(f'  bullets over two lines: {len(long_)}' + (f'  (longest {max((len(x['text']) for x in long_))} chars)' if long_ else ''))
    for x in long_[:3]:
        say(f'    · {x['text'][:80]}...')
    say(f'  undated entries: {len(a['undated'])}' + (': ' + ', '.join(a['undated']) if a['undated'] else ''))
    return {'bullets': len(b), 'with_metric': len(with_metric), 'share': share, 'undated': len(a['undated']), 'over_two_lines': len(long_)}
