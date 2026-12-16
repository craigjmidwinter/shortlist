"""Skips: postings the user dismissed in triage, kept whole so a later pass can classify them.

The skip file is jobs/_skipped.json under the data folder (core/paths.py). The profile's skip_lists
(companies, titles, keywords) hide postings by rule; this file records individual decisions. Delete a row
from the file to un-skip.
"""
import json
import os
import re
import tempfile
from datetime import datetime
from pathlib import Path

from . import paths
from .ranking import text

SCHEMA = 1
COMMON_REASONS = ['wrong level', 'pay too low', 'wrong kind of work', 'company', 'applied there before']
MAX_REASON = 200


def path():
    return paths.skipped_path()


def norm(s):
    return re.sub('[^a-z0-9]+', ' ', text(s).lower()).strip()


def key(company, title):
    return f'{norm(company)}|{norm(title)}'


def key_of(cand):
    return key(cand.get('company'), cand.get('title'))


def load():
    try:
        data = json.loads(path().read_text('utf-8'))
    except (OSError, ValueError):
        return {'schema': SCHEMA, 'skips': []}
    if not isinstance(data, dict) or not isinstance(data.get('skips'), list):
        return {'schema': SCHEMA, 'skips': []}
    return data


_CACHE = {'path': None, 'sig': None, 'keys': frozenset()}


def keys():
    p = path()
    try:
        st = p.stat()
        sig = (st.st_mtime_ns, st.st_size)
    except OSError:
        sig = None
    if _CACHE['path'] != str(p) or _CACHE['sig'] != sig:
        _CACHE['keys'] = frozenset((text(s.get('key')) or key(s.get('company'), s.get('title'))
                                    for s in load().get('skips', []) if isinstance(s, dict)))
        _CACHE['path'], _CACHE['sig'] = str(p), sig
    return _CACHE['keys']


def is_skipped(cand):
    return key_of(cand) in keys()


def count():
    return len(keys())


def profile_skipped(cand, prefs=None):
    """True when the profile's skip_lists hide this posting (company, title word or keyword)."""
    from . import ranking
    lists = ranking.preferences(prefs)['skip_lists']
    company, title = norm(cand.get('company')), norm(cand.get('title'))
    blob = norm(f'{text(cand.get("title"))} {text(cand.get("description"))}')
    if any(norm(x) and norm(x) == company for x in lists.get('companies', [])):
        return True
    if any(norm(x) and re.search(r'\b' + re.escape(norm(x)) + r'\b', title) for x in lists.get('titles', [])):
        return True
    return any(norm(x) and re.search(r'\b' + re.escape(norm(x)) + r'\b', blob) for x in lists.get('keywords', []))


def record(cand, reason='', rank=None, ranked_of=None, source='app'):
    k = key_of(cand)
    reason = (reason or '').strip()[:MAX_REASON]
    rec = {'key': k, 'company': text(cand.get('company')), 'title': text(cand.get('title')), 'reason': reason,
           'at': datetime.now().isoformat(timespec='seconds'), 'rank': rank, 'rankedOf': ranked_of,
           'source': source, 'candidate': cand}
    data = load()
    data['schema'] = SCHEMA
    data['note'] = 'Postings skipped in triage, kept whole so a later pass can classify them. Delete a row to un-skip.'
    kept = [s for s in data['skips'] if isinstance(s, dict) and s.get('key') != k]
    kept.append(rec)
    data['skips'] = kept
    _write(data)
    return (rec, len(kept))


def _write(data):
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(p.parent), prefix='._skipped-', suffix='.json')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as fh:
            json.dump(data, fh, ensure_ascii=False, indent=1)
            fh.write('\n')
        os.replace(tmp, p)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
