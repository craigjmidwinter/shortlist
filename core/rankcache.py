"""The ranked list, kept between requests.

Ranking every posting takes seconds on a real list, and nothing about it changes when a posting is picked or
skipped. So the ranked rows are stored in the data folder (ranked.json) under a fingerprint of everything the
ranking reads: the postings, the profile with its preferences, the day (age is part of the score) and the ranking
code itself. A request answers from the stored rows at once; a new ranking is made only when the fingerprint
changes, one at a time, in the background for a long list.

The file is a cache and is never trusted: a missing, cut-off or foreign file, or one made by other code, is
ignored and rebuilt. It is written like the other files of the data folder (a private temporary file in the same
folder, then a rename) and never anywhere else. Pick state is not in it: the caller merges that on read.
"""
import hashlib, json, os, sys, tempfile, threading
from datetime import date, datetime, timezone
from pathlib import Path

from . import paths

SCHEMA = 1
NAME = 'ranked.json'
INLINE = 25   # a list this short is ranked while the request waits; a longer one in the background
_CODE = ('match.py', 'ranking.py', 'scoring.py', 'skips.py', 'workmode.py', 'rolefamily.py', 'jobmodel.py', 'stackfit.py', 'rankcache.py')

_lock = threading.Lock()
_jobs = {}      # data folder -> {'fingerprint', 'done', 'total', 'thread'}
_memo = {}      # data folder -> ((mtime_ns, size), parsed cache)
_code_version = None


def path():
    return paths.data_dir() / NAME


def code_version():
    """A digest of the ranking code, so a cache made by other code is never served."""
    global _code_version
    if _code_version is None:
        h = hashlib.sha256()
        here = Path(__file__).resolve().parent
        for name in _CODE:
            try:
                h.update(name.encode() + b'\0' + (here / name).read_bytes())
            except OSError:
                h.update(name.encode() + b'\0missing')
        _code_version = h.hexdigest()[:16]
    return _code_version


def fingerprint(profile, postings, today=None):
    """One digest of everything the ranking reads. `postings` is the stored list (dicts)."""
    h = hashlib.sha256()
    h.update(('%d|%s|%s|' % (SCHEMA, code_version(), (today or date.today()).isoformat())).encode())
    h.update(json.dumps(profile, sort_keys=True, ensure_ascii=True, default=str).encode())
    for p in postings:
        h.update(b'\n' + json.dumps(p, sort_keys=True, ensure_ascii=True, default=str).encode())
    return h.hexdigest()


def load():
    """The stored cache as {'fingerprint', 'ranked_at', 'rows'}, or None when there is none that can be used."""
    p = path()
    try:
        st = p.stat()
    except OSError:
        return None
    key, sig = str(p), (st.st_mtime_ns, st.st_size)
    hit = _memo.get(key)
    if hit and hit[0] == sig:
        return hit[1]
    try:
        data = json.loads(p.read_text('utf-8'))
    except (OSError, ValueError):
        return None
    ok = (isinstance(data, dict) and data.get('schema') == SCHEMA and data.get('code') == code_version()
          and isinstance(data.get('fingerprint'), str) and isinstance(data.get('ranked_at'), str)
          and isinstance(data.get('rows'), list) and all(isinstance(r, dict) and isinstance(r.get('posting_id'), str) for r in data['rows']))
    if not ok:
        return None
    out = {'fingerprint': data['fingerprint'], 'ranked_at': data['ranked_at'], 'rows': data['rows']}
    _memo[key] = (sig, out)
    return out


def save(fp, rows):
    """Write the cache atomically, private to the user like the rest of the data folder. Returns what load() gives."""
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    out = {'schema': SCHEMA, 'code': code_version(), 'fingerprint': fp,
           'ranked_at': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'), 'rows': rows}
    fd, tmp = tempfile.mkstemp(dir=str(p.parent), prefix='.ranked-', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(out, f, ensure_ascii=False, separators=(',', ':'))
        os.replace(tmp, p)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    _memo.pop(str(p), None)
    return {'fingerprint': fp, 'ranked_at': out['ranked_at'], 'rows': rows}


def counted(items, job):
    """Yield the items, counting each as the ranking takes it: that is the progress of the job."""
    for it in items:
        yield it
        job['done'] += 1


def get(fp, total, build):
    """The rows for this fingerprint. `build(progress)` makes them (it is the ranking; `progress` is a dict whose
    'done' it may advance). Returns (rows, ranked_at, stale, progress):

    - the cache matches: its rows, not stale, nothing is ranked;
    - it does not, and the list is short: ranked now, stored, not stale;
    - it does not, and the list is long: the old rows (or none) at once with stale true and the progress of the
      one background ranking, which is started here unless one is already running."""
    cached = load()
    if cached and cached['fingerprint'] == fp:
        return cached['rows'], cached['ranked_at'], False, None
    key = str(paths.data_dir())
    if total <= INLINE:
        job = {'fingerprint': fp, 'done': 0, 'total': total}
        fresh = save(fp, build(job))
        return fresh['rows'], fresh['ranked_at'], False, None
    with _lock:
        job = _jobs.get(key)
        if job is None or not job['thread'].is_alive():
            job = {'fingerprint': fp, 'done': 0, 'total': total}
            job['thread'] = threading.Thread(target=_run, args=(key, job, build), name='jobkit-rank', daemon=True)
            _jobs[key] = job
            job['thread'].start()
    return (cached['rows'] if cached else []), (cached['ranked_at'] if cached else ''), True, {'done': min(job['done'], job['total']), 'total': job['total']}


def _run(key, job, build):
    try:
        rows = build(job)
        if str(paths.data_dir()) == key:   # the data folder is still the one this ranking was made for
            save(job['fingerprint'], rows)
    except Exception as e:   # the next request sees no fresh cache and starts again; say so in one line
        why = ' '.join(str(e).split())[:200]
        sys.stderr.write('job-search-kit: background ranking failed (%s%s); the next list load tries again.\n'
                         % (type(e).__name__, ': ' + why if why else ''))
        sys.stderr.flush()


def wait(timeout=30):
    """For tests: block until the background ranking of this data folder, if any, has finished."""
    job = _jobs.get(str(paths.data_dir()))
    if job and job.get('thread'):
        job['thread'].join(timeout)
